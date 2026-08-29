"""Typed data contracts — the only shapes that cross a boundary.

Sport-agnostic by design: the sport/league/market_type are *fields*, never
branches in control flow (no-overfitting rule). NFL, NBA, soccer, tennis all
flow through these same models.

Idempotency keys are content hashes so any write is a safe upsert and any node
re-run / resume is a no-op rather than a duplicate (architecture rule #1).
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


def _hash(*parts: Any) -> str:
    payload = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class EventStatus(str, Enum):
    SCHEDULED = "scheduled"
    LIVE = "live"
    FINAL = "final"


class TicketStatus(str, Enum):
    PENDING = "pending"   # priced, approved, not yet executed
    PLACED = "placed"     # executed (paper or live)
    WON = "won"
    LOST = "lost"
    PUSH = "push"
    VOID = "void"


class ModelStatus(str, Enum):
    CHAMPION = "champion"
    CHALLENGER = "challenger"
    RETIRED = "retired"


class Event(BaseModel):
    event_id: str
    sport: str
    league: str
    home: str
    away: str
    start_time: float                # epoch seconds
    status: EventStatus = EventStatus.SCHEDULED
    result: Optional[dict[str, Any]] = None   # filled at FINAL (e.g. {"home":24,"away":17})


class MarketLine(BaseModel):
    """One priced selection at one instant. `snapshot_hash` is the idempotency key."""
    line_id: str                     # stable id of the (event, market_type, selection)
    event_id: str
    market_type: str                 # e.g. "moneyline", "spread", "total", "player_points"
    selection: str                   # e.g. "home", "away", "over", "<player>:over:27.5"
    american_odds: int
    point: Optional[float] = None    # spread/total line value
    book: str = "draftkings"
    ts: float = 0.0                   # epoch seconds of this snapshot
    snapshot_hash: str = ""

    def finalize(self) -> "MarketLine":
        self.snapshot_hash = _hash(self.line_id, self.american_odds, self.point, self.ts)
        return self

    @property
    def decimal_odds(self) -> float:
        a = self.american_odds
        return 1.0 + (a / 100.0 if a > 0 else 100.0 / abs(a))


class Prediction(BaseModel):
    model_version: str
    event_id: str
    line_id: str
    selection: str
    prob: float                      # model's calibrated estimate of P(selection wins)
    base_prob: float = 0.0           # model's pre-calibration estimate (recalibration input)
    fair_prob: float = 0.0           # de-vigged BOOK prob (edge reference)
    features_hash: str = ""
    ts: float = 0.0
    cycle: int = 0


class EdgeQuote(BaseModel):
    line_id: str
    event_id: str
    selection: str
    decimal_odds: float
    model_prob: float
    fair_prob: float                 # de-vigged book probability
    edge: float                      # model_prob - fair_prob
    ev: float                        # expected value per unit stake
    kelly_fraction: float
    stake: float = 0.0               # filled by risk_gate


class BetLeg(BaseModel):
    line_id: str
    event_id: str
    selection: str
    decimal_odds: float
    model_prob: float


class BetTicket(BaseModel):
    ticket_id: str
    bankroll_id: str
    legs: list[BetLeg]
    stake: float
    combined_odds: float
    status: TicketStatus = TicketStatus.PENDING
    placed_at: float = 0.0
    taken_odds: float = 0.0          # odds at placement
    closing_odds: float = 0.0        # market's closing odds (for CLV)
    clv: float = 0.0                 # closing-line value
    pnl: float = 0.0
    idempotency_key: str = ""
    model_version: str = ""

    def finalize(self) -> "BetTicket":
        # one ticket per (bankroll, leg-set, model) intent — re-pricing is a no-op upsert
        leg_key = tuple(sorted((l.line_id, l.selection) for l in self.legs))
        self.idempotency_key = _hash(self.bankroll_id, leg_key, self.model_version)
        if not self.ticket_id:
            self.ticket_id = self.idempotency_key
        return self


class Settlement(BaseModel):
    ticket_id: str
    outcome: TicketStatus
    pnl: float
    graded_at: float


class CycleMetrics(BaseModel):
    cycle: int
    bankroll_id: str
    n: int = 0
    brier: float = 0.0
    log_loss: float = 0.0
    roi: float = 0.0
    yield_: float = Field(0.0, alias="yield")
    clv_mean: float = 0.0
    hit_rate: float = 0.0
    max_drawdown: float = 0.0
    calibration_bins: list[dict[str, float]] = Field(default_factory=list)
    ts: float = 0.0

    model_config = {"populate_by_name": True}


class ModelRecord(BaseModel):
    version: str
    kind: str                        # e.g. "devig_platt"
    params: dict[str, Any]
    status: ModelStatus = ModelStatus.CHALLENGER
    trained_at: float = 0.0
    train_window: int = 0
    holdout_metrics: dict[str, float] = Field(default_factory=dict)
