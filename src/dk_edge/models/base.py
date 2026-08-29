"""ProbabilityModel ABC — the swap-point for any forecaster (rule #3).

A model turns a *market context* (the set of lines for one market + any context
features) into a calibrated probability per selection. Swap the baseline for a
gradient-boosted / neural model with zero changes to the graph nodes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..contracts import MarketLine


class ProbabilityModel(ABC):
    version: str
    kind: str

    @abstractmethod
    def predict_market(
        self, lines: list[MarketLine], features: dict[str, Any] | None = None
    ) -> dict[str, float]:
        """Map a market's lines (+ optional context features) → {selection: prob}.
        Probabilities for mutually-exclusive selections should sum to ~1."""

    def predict_one(self, fair_prob: float) -> float:
        """Map a single raw de-vigged prob → calibrated prob. Used by the
        promotion gate to score champion vs challenger on identical inputs."""
        raise NotImplementedError

    @abstractmethod
    def params(self) -> dict[str, Any]:
        ...

    @classmethod
    @abstractmethod
    def from_params(cls, version: str, params: dict[str, Any]) -> "ProbabilityModel":
        ...
