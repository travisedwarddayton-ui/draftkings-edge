"""Baseline model = base estimate + learnable Platt recalibration.

Two cleanly separated parts:
  * `base_estimate(lines, features)` → the model's raw fair probability per
    selection. With no context it is just the de-vigged book line (⇒ zero edge,
    honest). With a ContextSource it deviates from the line — that deviation is
    where edge comes from, and `fair_prob` (the book's de-vig) stays the
    reference the edge is measured against.
  * `predict_one(base)` → `sigmoid(a*logit(base)+b)`: the Platt recalibration the
    LEARN phase fits on settled outcomes. Default (a=1,b=0) = identity.

Swap this whole class for a trained model behind the same ABC; keep the Platt
layer + promotion gate.
"""

from __future__ import annotations

from typing import Any

from ..contracts import MarketLine
from .base import ProbabilityModel
from .edge import devig_proportional, logit, sigmoid


class DevigPlattModel(ProbabilityModel):
    kind = "devig_platt"

    def __init__(self, version: str, a: float = 1.0, b: float = 0.0,
                 feature_weights: dict[str, float] | None = None):
        self.version = version
        self.a = a
        self.b = b
        self.feature_weights = feature_weights or {}

    def base_estimate(self, lines: list[MarketLine],
                      features: dict[str, Any] | None = None) -> dict[str, float]:
        """Raw fair prob per selection (pre-calibration)."""
        if not lines:
            return {}
        # context may supply a per-selection model estimate ("sel_fair"); else de-vig
        if features and "sel_fair" in features:
            est = {l.selection: float(features["sel_fair"].get(l.selection, 0.0)) for l in lines}
        else:
            fair = devig_proportional([1.0 / l.decimal_odds for l in lines])
            est = {l.selection: p for l, p in zip(lines, fair)}
        total = sum(est.values())
        return {k: v / total for k, v in est.items()} if total > 0 else est

    def predict_one(self, base_prob: float) -> float:
        return sigmoid(self.a * logit(base_prob) + self.b)

    def predict_market(self, lines, features=None) -> dict[str, float]:
        base = self.base_estimate(lines, features)
        cal = {sel: self.predict_one(p) for sel, p in base.items()}
        total = sum(cal.values())
        return {k: v / total for k, v in cal.items()} if total > 0 else cal

    def params(self) -> dict[str, Any]:
        return {"a": self.a, "b": self.b, "feature_weights": self.feature_weights}

    @classmethod
    def from_params(cls, version: str, params: dict[str, Any]) -> "DevigPlattModel":
        return cls(version=version, a=params.get("a", 1.0), b=params.get("b", 0.0),
                   feature_weights=params.get("feature_weights", {}))
