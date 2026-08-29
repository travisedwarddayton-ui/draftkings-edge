"""Synthetic *replay* odds source — ships today so the full loop runs without a
live feed. CLEARLY SYNTHETIC: it does not represent real DraftKings prices.

Design goals that make the Build-Measure-Learn loop demonstrable:
  * Two-way markets with an opening price that drifts toward a hidden "true"
    probability by start_time (so closing-line value is measurable).
  * A small, *learnable* mispricing (mild favorite bias) baked into the opening
    line, so Platt recalibration in the LEARN phase genuinely lowers log-loss
    and the champion/challenger gate has real signal to act on.
  * Deterministic outcomes seeded by event_id ⇒ settling is idempotent
    (re-running grades the same way — rule #1).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from typing import Any

from ..contracts import Event, EventStatus, MarketLine
from .base import ContextSource, OddsSource

_TEAMS = ["Aces", "Bolts", "Cobras", "Dukes", "Eagles", "Foxes", "Gators",
          "Hawks", "Ions", "Jets", "Kings", "Lions"]


def _seeded(event_id: str) -> random.Random:
    h = int(hashlib.sha256(event_id.encode()).hexdigest(), 16) % (2**32)
    return random.Random(h)


def _prob_to_american(p: float) -> int:
    p = min(max(p, 0.02), 0.98)
    dec = 1.0 / p
    return round((dec - 1.0) * 100) if dec >= 2.0 else -round(100.0 / (dec - 1.0))


def generate_replay_slate(n_events: int = 40, base_time: float = 1_750_000_000.0,
                          seed: int = 7) -> list[dict[str, Any]]:
    """Build a synthetic slate. Each event: a moneyline market with a hidden
    true_prob for the home side; opening line carries a mild favorite bias."""
    rng = random.Random(seed)
    slate = []
    for i in range(n_events):
        home, away = rng.sample(_TEAMS, 2)
        true_home = rng.uniform(0.30, 0.70)
        # mild, learnable bias: the book shades favorites a touch too short
        bias = 0.03 if true_home > 0.5 else -0.03
        open_home = min(max(true_home + bias, 0.05), 0.95)
        start = base_time + i * 1800
        slate.append({
            "event_id": f"E{i:04d}",
            "sport": "basketball", "league": "SYNTH-L",
            "home": home, "away": away, "start_time": start,
            "true_home_prob": true_home,
            "open_home_prob": open_home,
        })
    return slate


class MockOddsSource(OddsSource):
    def __init__(self, replay_path: str | None = None, n_events: int = 40):
        if replay_path and os.path.exists(replay_path):
            with open(replay_path) as f:
                self._slate = json.load(f)
        else:
            self._slate = generate_replay_slate(n_events)
        self._by_id = {e["event_id"]: e for e in self._slate}

    # ── helpers ────────────────────────────────────────────────────────────
    def _home_prob_at(self, ev: dict[str, Any], now: float) -> float:
        """Interpolate opening→true as we approach start_time (line sharpening)."""
        span = max(ev["start_time"] - (ev["start_time"] - 4 * 3600), 1)
        frac = (now - (ev["start_time"] - 4 * 3600)) / span
        frac = min(max(frac, 0.0), 1.0)
        return ev["open_home_prob"] + frac * (ev["true_home_prob"] - ev["open_home_prob"])

    # ── OddsSource ─────────────────────────────────────────────────────────
    def fetch_slate(self, now: float) -> list[Event]:
        out = []
        for e in self._slate:
            status = EventStatus.FINAL if now >= e["start_time"] else EventStatus.SCHEDULED
            out.append(Event(event_id=e["event_id"], sport=e["sport"], league=e["league"],
                             home=e["home"], away=e["away"], start_time=e["start_time"],
                             status=status))
        return out

    def fetch_lines(self, event_ids, now):
        lines = []
        for eid in event_ids:
            ev = self._by_id.get(eid)
            if not ev:
                continue
            ph = self._home_prob_at(ev, now)
            for sel, p in (("home", ph), ("away", 1.0 - ph)):
                # add the book's vig (~4.5% overround) symmetrically
                priced = min(p * 1.045, 0.98)
                lines.append(MarketLine(
                    line_id=f"{eid}:moneyline:{sel}", event_id=eid,
                    market_type="moneyline", selection=sel,
                    american_odds=_prob_to_american(priced), ts=now,
                ).finalize())
        return lines

    def fetch_results(self, event_ids, now):
        out: dict[str, dict[str, Any]] = {}
        for eid in event_ids:
            ev = self._by_id.get(eid)
            if not ev or now < ev["start_time"]:
                continue
            rng = _seeded(eid)
            home_wins = rng.random() < ev["true_home_prob"]
            winner = "home" if home_wins else "away"
            out[eid] = {
                "winner": winner,
                "won_line_ids": [f"{eid}:moneyline:{winner}"],
                "lost_line_ids": [f"{eid}:moneyline:{'away' if home_wins else 'home'}"],
            }
        return out


class MockContextSource(ContextSource):
    """SYNTHETIC pipeline-demonstration oracle — NOT real model features.

    Emits a noisy per-selection probability estimate (`sel_fair`) so the
    de-vig+Platt baseline deviates from the book's opening line and the full
    value-betting → CLV → settle → recalibrate → promote path runs end-to-end.
    The noise makes it imperfect (so Platt has miscalibration to correct and the
    promotion gate has real signal). In production this is replaced by a licensed
    stats feed + trained model; nothing here represents a real edge.
    """

    def __init__(self, odds: "MockOddsSource", noise: float = 0.04, overconf: float = 1.4):
        self._by_id = odds._by_id
        self._noise = noise
        self._overconf = overconf  # >1 ⇒ systematically overconfident, so the
                                   # LEARN phase's Platt recalibration genuinely helps

    def features(self, event, now):
        from ..models.edge import logit, sigmoid
        ev = self._by_id.get(event.event_id)
        if not ev:
            return {}
        rng = _seeded("ctx:" + event.event_id)
        # overconfident, noisy estimate of the true home prob
        home = sigmoid(self._overconf * logit(ev["true_home_prob"]))
        home = min(max(home + rng.uniform(-self._noise, self._noise), 0.03), 0.97)
        return {"sel_fair": {"home": home, "away": 1.0 - home}}
