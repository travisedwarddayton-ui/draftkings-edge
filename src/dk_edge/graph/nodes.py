"""Build-Measure-Learn nodes. Each is `node(state, *, cfg, deps) -> partial`.

Deliverables (predictions, tickets, metrics, model records) are written to the
stores *inside* nodes (rule #4: outputs are graph nodes, not side scripts).
Every write is an idempotent upsert (rule #1). Fan-out steps batch (rule #2).
"""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby
from typing import Any

from ..config import Config
from ..contracts import (BetLeg, BetTicket, CycleMetrics, EventStatus,
                         ModelRecord, Settlement, TicketStatus)
from ..interfaces import Resources
from ..learn.calibrate import apply_platt, fit_platt
from ..learn.registry import should_promote
from ..logging_setup import get_logger
from ..measure import metrics as M
from ..models.baseline import DevigPlattModel
from ..models.edge import (american_to_decimal, devig_proportional,
                          expected_value, kelly_fraction)

log = get_logger("dk_edge.nodes")


def _logline(state, msg):
    return [*state.get("log", []), f"c{state.get('cycle', 0)}: {msg}"]


def _by_market(lines: list[dict]) -> dict[tuple[str, str], list[dict]]:
    key = lambda l: (l["event_id"], l["market_type"])
    return {k: list(v) for k, v in groupby(sorted(lines, key=key), key=key)}


# ── tick: advance the loop clock ────────────────────────────────────────────
def tick(state, *, cfg: Config, deps: Resources):
    cycle = state.get("cycle", 0) + 1
    now = state["now"] if cycle == 1 else state["now"] + state.get("sim_step", 7200.0)
    log.info("── cycle %d  now=%.0f ──", cycle, now)
    return {"cycle": cycle, "now": now, "log": _logline({**state, "cycle": cycle}, "tick")}


# ════════════════════════════ BUILD ════════════════════════════
def ingest(state, *, cfg: Config, deps: Resources):
    now = state["now"]
    events = deps.odds.fetch_slate(now)
    open_events = [e for e in events if e.status == EventStatus.SCHEDULED]
    lines = deps.odds.fetch_lines([e.event_id for e in open_events], now)

    deps.docs.bulk_upsert("events", "event_id", [e.model_dump(mode="json") for e in events])
    for ln in lines:
        deps.docs.append_ts("odds_ts", ln.model_dump(mode="json"))  # realtime time-series

    log.info("ingest: %d events (%d open), %d lines", len(events), len(open_events), len(lines))
    return {"events": [e.model_dump(mode="json") for e in events],
            "lines": [l.model_dump(mode="json") for l in lines],
            "log": _logline(state, f"ingest {len(lines)} lines")}


def build_graph(state, *, cfg: Config, deps: Resources):
    events = {e["event_id"]: e for e in state.get("events", [])}
    by_event: dict[str, list[dict]] = defaultdict(list)
    for ln in state.get("lines", []):
        by_event[ln["event_id"]].append(ln)
    for eid, lns in by_event.items():
        ev = events.get(eid)
        if ev:
            deps.graph.upsert_event_graph(ev, lns)
    return {"log": _logline(state, f"graph upsert {len(by_event)} events")}


def predict(state, *, cfg: Config, deps: Resources):
    model = deps.registry.champion()
    events = {e["event_id"]: e for e in state.get("events", [])}
    markets = _by_market(state.get("lines", []))

    preds: list[dict] = []
    items = list(markets.items())
    for i in range(0, len(items), cfg.batch_size):           # fan-out in batches (rule #2)
        for (eid, mtype), lns in items[i:i + cfg.batch_size]:
            from ..contracts import MarketLine
            ml = [MarketLine(**l) for l in lns]
            feats = deps.context.features(_event_obj(events.get(eid)), state["now"]) if eid in events else {}
            base = model.base_estimate(ml, feats)                 # model's raw fair estimate
            probs = model.predict_market(ml, feats)               # + Platt calibration
            book_fair = dict(zip([l["selection"] for l in lns],   # de-vigged BOOK line (edge ref)
                            devig_proportional([1.0 / american_to_decimal(l["american_odds"]) for l in lns])))
            for l in lns:
                preds.append({
                    "model_version": model.version, "event_id": eid, "line_id": l["line_id"],
                    "selection": l["selection"], "market_type": mtype,
                    "prob": probs.get(l["selection"], 0.0),
                    "base_prob": base.get(l["selection"], 0.0),
                    "fair_prob": book_fair.get(l["selection"], 0.0),
                    "decimal_odds": american_to_decimal(l["american_odds"]),
                    "ts": state["now"], "cycle": state["cycle"],
                })
    # idempotent: one prediction per (line_id, cycle)
    for p in preds:
        deps.docs.upsert("predictions", {"line_id": p["line_id"], "cycle": p["cycle"]}, p)
    log.info("predict: %d predictions via %s", len(preds), model.version)
    return {"predictions": preds, "log": _logline(state, f"predict {len(preds)}")}


def price_edges(state, *, cfg: Config, deps: Resources):
    cands = []
    for p in state.get("predictions", []):
        edge = p["prob"] - p["fair_prob"]
        ev = expected_value(p["prob"], p["decimal_odds"])
        if edge >= cfg.min_edge and ev > 0:
            cands.append({
                "line_id": p["line_id"], "event_id": p["event_id"], "selection": p["selection"],
                "decimal_odds": p["decimal_odds"], "model_prob": p["prob"], "fair_prob": p["fair_prob"],
                "edge": edge, "ev": ev, "kelly_fraction": kelly_fraction(p["prob"], p["decimal_odds"]),
            })
    cands.sort(key=lambda c: c["edge"], reverse=True)
    log.info("price_edges: %d candidate edges ≥ %.3f", len(cands), cfg.min_edge)
    return {"candidate_edges": cands, "log": _logline(state, f"{len(cands)} candidates")}


def risk_gate(state, *, cfg: Config, deps: Resources):
    """GATE: Kelly staking + per-event exposure cap + correlation guard + stop-loss."""
    bankroll = state.get("bankroll", cfg.bankroll)
    cands = state.get("candidate_edges", [])

    # daily stop-loss: halt new bets if the cycle's measured pnl breached the limit
    if state.get("metrics", {}).get("cycle_pnl", 0.0) < -cfg.daily_stop_loss_pct * bankroll:
        log.warning("risk_gate: stop-loss tripped — no bets this cycle")
        return {"approved_tickets": [], "halt": True, "log": _logline(state, "stop-loss halt")}

    corr = deps.graph.correlated_selections([c["line_id"] for c in cands])
    accepted: list[dict] = []
    taken_lines: set[str] = set()
    event_exposure: dict[str, float] = defaultdict(float)

    for c in cands:
        # correlation guard: skip if correlated with an already-taken selection
        if any(o in taken_lines for o in corr.get(c["line_id"], [])):
            continue
        frac = min(c["kelly_fraction"] * cfg.kelly_fraction, cfg.max_stake_pct)
        stake = round(bankroll * frac, 2)
        if stake <= 0:
            continue
        # per-event exposure cap
        if event_exposure[c["event_id"]] + stake > cfg.max_event_exposure_pct * bankroll:
            continue
        event_exposure[c["event_id"]] += stake
        taken_lines.add(c["line_id"])

        ticket = BetTicket(
            ticket_id="", bankroll_id=state["bankroll_id"],
            legs=[BetLeg(line_id=c["line_id"], event_id=c["event_id"], selection=c["selection"],
                        decimal_odds=c["decimal_odds"], model_prob=c["model_prob"])],
            stake=stake, combined_odds=c["decimal_odds"],
            model_version=state.get("predictions", [{}])[0].get("model_version", ""),
        ).finalize()
        accepted.append(ticket.model_dump(mode="json"))

    for t in accepted:                                         # idempotent ledger write
        deps.docs.upsert("tickets", {"idempotency_key": t["idempotency_key"]}, t)
    log.info("risk_gate: approved %d / %d candidates", len(accepted), len(cands))
    return {"approved_tickets": accepted, "log": _logline(state, f"approved {len(accepted)}")}


def place_bets(state, *, cfg: Config, deps: Resources):
    placed = 0
    for t in state.get("approved_tickets", []):
        existing = deps.docs.find_one("tickets", {"idempotency_key": t["idempotency_key"]})
        if existing and existing.get("status") != TicketStatus.PENDING.value:
            continue  # already placed/graded — idempotent
        if cfg.is_live:
            # ⟦DE⟧ real execution adapter goes here; fail closed until wired.
            log.error("LIVE mode but no execution adapter wired — refusing to place real bets")
            continue
        upd = {**t, "status": TicketStatus.PLACED.value,
               "placed_at": state["now"], "taken_odds": t["combined_odds"]}
        deps.docs.upsert("tickets", {"idempotency_key": t["idempotency_key"]}, upd)
        placed += 1
    log.info("place_bets: placed %d (%s mode)", placed, cfg.mode)
    return {"log": _logline(state, f"placed {placed} [{cfg.mode}]")}


# ════════════════════════════ MEASURE ════════════════════════════
def capture_clv(state, *, cfg: Config, deps: Resources):
    """Attach closing line (last odds snapshot before start_time) → CLV."""
    open_tickets = [t for t in deps.docs.find("tickets", {"bankroll_id": state["bankroll_id"],
                                                          "status": TicketStatus.PLACED.value})
                    if t.get("closing_odds", 0) == 0]
    updated = 0
    events = {e["event_id"]: e for e in deps.docs.find("events", {})}
    for t in open_tickets:
        leg = t["legs"][0]
        ev = events.get(leg["event_id"])
        if not ev or ev["start_time"] > state["now"]:
            continue  # wait until the market has actually closed (line is final)
        snaps = deps.docs.find("odds_ts", {"line_id": leg["line_id"]}, sort=[("ts", 1)])
        pre_close = [s for s in snaps if s["ts"] <= ev["start_time"]]
        if not pre_close:
            continue
        closing = american_to_decimal(pre_close[-1]["american_odds"])
        clv = M.clv(t["taken_odds"], closing)
        deps.docs.upsert("tickets", {"idempotency_key": t["idempotency_key"]},
                         {**t, "closing_odds": closing, "clv": clv})
        updated += 1
    return {"log": _logline(state, f"clv on {updated} tickets")}


def settle(state, *, cfg: Config, deps: Resources):
    now = state["now"]
    finals = [e for e in deps.docs.find("events", {}) if e["start_time"] <= now]
    results = deps.odds.fetch_results([e["event_id"] for e in finals], now)
    won = {lid for r in results.values() for lid in r["won_line_ids"]}
    lost = {lid for r in results.values() for lid in r["lost_line_ids"]}

    open_tickets = deps.docs.find("tickets", {"bankroll_id": state["bankroll_id"],
                                              "status": TicketStatus.PLACED.value})
    graded = 0
    for t in open_tickets:
        legs = t["legs"]
        if not all(l["line_id"] in won or l["line_id"] in lost for l in legs):
            continue  # not all legs resolved yet
        win = all(l["line_id"] in won for l in legs)
        outcome = TicketStatus.WON if win else TicketStatus.LOST
        pnl = round(t["stake"] * (t["combined_odds"] - 1.0), 2) if win else -t["stake"]
        deps.docs.upsert("tickets", {"idempotency_key": t["idempotency_key"]},
                         {**t, "status": outcome.value, "pnl": pnl})
        deps.docs.upsert("settlements", {"ticket_id": t["ticket_id"]},
                         Settlement(ticket_id=t["ticket_id"], outcome=outcome, pnl=pnl,
                                    graded_at=now).model_dump(mode="json"))
        graded += 1
    log.info("settle: graded %d tickets", graded)
    return {"log": _logline(state, f"settled {graded}")}


def measure(state, *, cfg: Config, deps: Resources):
    # calibration over ALL predictions on finished events (not just bet ones)
    pairs = _calibration_pairs(state, deps)                    # [(prob, outcome)]
    probs = [p for p, _ in pairs]
    outs = [o for _, o in pairs]

    settled = [t for t in deps.docs.find("tickets", {"bankroll_id": state["bankroll_id"]})
               if t["status"] in (TicketStatus.WON.value, TicketStatus.LOST.value)]
    staked = sum(t["stake"] for t in settled)
    pnl = sum(t["pnl"] for t in settled)
    cycle_pnl = sum(t["pnl"] for t in settled if t.get("placed_at", 0) >= state["now"] - state.get("sim_step", 7200.0))
    roi, yld = M.roi_and_yield(staked, pnl, len(settled))
    clvs = [t["clv"] for t in settled if t.get("closing_odds")]

    cm = CycleMetrics(
        cycle=state["cycle"], bankroll_id=state["bankroll_id"], n=len(settled),
        brier=round(M.brier_score(probs, outs), 5), log_loss=round(M.log_loss(probs, outs), 5),
        roi=round(roi, 4), clv_mean=round(sum(clvs) / len(clvs), 5) if clvs else 0.0,
        hit_rate=round(sum(1 for t in settled if t["status"] == TicketStatus.WON.value) / len(settled), 4) if settled else 0.0,
        max_drawdown=round(M.max_drawdown([t["pnl"] for t in sorted(settled, key=lambda x: x.get("placed_at", 0))]), 2),
        calibration_bins=M.reliability_bins(probs, outs), ts=state["now"],
    )
    cm_doc = cm.model_dump(by_alias=True)
    cm_doc["yield"] = round(yld, 4)
    cm_doc["cycle_pnl"] = round(cycle_pnl, 2)
    deps.docs.upsert("metrics", {"cycle": cm.cycle, "bankroll_id": cm.bankroll_id}, cm_doc)
    log.info("measure: n=%d brier=%.4f logloss=%.4f roi=%.3f clv=%.4f",
             cm.n, cm.brier, cm.log_loss, cm.roi, cm.clv_mean)
    return {"metrics": cm_doc, "log": _logline(state, f"measured n={cm.n} logloss={cm.log_loss}")}


# ════════════════════════════ LEARN ════════════════════════════
def diagnose(state, *, cfg: Config, deps: Resources):
    """Bucket predictions by odds band; surface the worst-calibrated slice."""
    pairs_band: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for prob, out, dec in _calibration_pairs(state, deps, with_odds=True):
        band = "fav" if dec < 2.0 else "dog"
        pairs_band[band].append((prob, out))
    diag = {b: round(M.brier_score([p for p, _ in v], [o for _, o in v]), 5)
            for b, v in pairs_band.items() if v}
    worst = max(diag, key=diag.get) if diag else None
    log.info("diagnose: brier-by-band=%s worst=%s", diag, worst)
    return {"diagnosis": {"brier_by_band": diag, "worst_band": worst},
            "log": _logline(state, f"diagnose {diag}")}


def calibrate(state, *, cfg: Config, deps: Resources):
    """Fit Platt recalibration on settled (fair_prob → outcome); build challenger."""
    pairs = _calibration_pairs(state, deps, use_base=True)     # [(base_prob, outcome)] latest per line
    if len(pairs) < 30 + cfg.holdout_n:
        log.info("calibrate: not enough settled data (%d) — keep champion", len(pairs))
        return {"challenger": None, "log": _logline(state, "calibrate skipped")}

    train, holdout = pairs[:-cfg.holdout_n], pairs[-cfg.holdout_n:]
    a, b = fit_platt([p for p, _ in train], [o for _, o in train])

    champ = deps.registry.champion()
    h_fair = [p for p, _ in holdout]
    h_out = [o for _, o in holdout]
    champ_probs = [champ.predict_one(f) for f in h_fair]
    chal_probs = [apply_platt(f, a, b) for f in h_fair]
    champ_h = {"log_loss": M.log_loss(champ_probs, h_out), "clv_mean": state["metrics"].get("clv_mean", 0.0)}
    chal_h = {"log_loss": M.log_loss(chal_probs, h_out), "clv_mean": state["metrics"].get("clv_mean", 0.0)}

    rec = ModelRecord(version=f"chal-c{state['cycle']}", kind=DevigPlattModel.kind,
                      params={"a": a, "b": b, "feature_weights": {}},
                      trained_at=state["now"], train_window=len(train),
                      holdout_metrics=chal_h)
    deps.registry.save_challenger(rec)
    log.info("calibrate: challenger a=%.3f b=%.3f champ_ll=%.4f chal_ll=%.4f",
             a, b, champ_h["log_loss"], chal_h["log_loss"])
    return {"challenger": {"record": rec.model_dump(mode="json"),
                           "champ_holdout": champ_h, "chal_holdout": chal_h},
            "log": _logline(state, f"challenger ll={chal_h['log_loss']:.4f}")}


def promote_gate(state, *, cfg: Config, deps: Resources):
    """GATE: promote challenger iff it beats champion out-of-sample (log-loss + CLV)."""
    ch = state.get("challenger")
    if not ch:
        return {"promotion": {"promoted": False, "reason": "no challenger"},
                "log": _logline(state, "no promotion")}
    ok, reason = should_promote(ch["champ_holdout"], ch["chal_holdout"],
                                cfg.promote_logloss_margin, cfg.promote_clv_tolerance)
    if ok:
        deps.registry.promote(ModelRecord(**ch["record"]))
    log.info("promote_gate: promoted=%s — %s", ok, reason)
    return {"promotion": {"promoted": ok, "reason": reason},
            "log": _logline(state, f"promote={ok} ({reason})")}


# ── routing ──────────────────────────────────────────────────────────────
def should_continue(state) -> str:
    if state.get("halt"):
        return "stop"
    return "stop" if state.get("cycle", 0) >= state.get("max_cycles", 1) else "continue"


# ── helpers ────────────────────────────────────────────────────────────────
def _event_obj(ev: dict | None):
    from ..contracts import Event
    return Event(**ev) if ev else None


def _calibration_pairs(state, deps: Resources, use_base: bool = False,
                       with_odds: bool = False):
    """Latest prediction per resolved line joined to its realized outcome.

    Returns [(prob_or_base, outcome[, decimal_odds])] sorted by ts so the most
    recent N can be held out for the promotion gate (never trained on).
    `use_base` selects the model's pre-calibration estimate (the Platt input);
    otherwise the calibrated prob (for scoring realized calibration)."""
    now = state["now"]
    finals = [e for e in deps.docs.find("events", {}) if e["start_time"] <= now]
    results = deps.odds.fetch_results([e["event_id"] for e in finals], now)
    won = {lid for r in results.values() for lid in r["won_line_ids"]}
    lost = {lid for r in results.values() for lid in r["lost_line_ids"]}

    latest: dict[str, dict] = {}
    for p in deps.docs.find("predictions", {}):
        if p["line_id"] in won or p["line_id"] in lost:
            cur = latest.get(p["line_id"])
            if cur is None or p["ts"] >= cur["ts"]:
                latest[p["line_id"]] = p

    rows = sorted(latest.values(), key=lambda p: p["ts"])
    out = []
    for p in rows:
        y = 1 if p["line_id"] in won else 0
        val = p.get("base_prob", p["fair_prob"]) if use_base else p["prob"]
        out.append((val, y, p["decimal_odds"]) if with_odds else (val, y))
    return out
