"""Data-source ABCs. The real DraftKings + context feeds plug in here (⟦DE⟧).
Nodes only ever see these interfaces, never a concrete feed (rule #3)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..contracts import Event, MarketLine


class OddsSource(ABC):
    """Source of events + current market lines (DraftKings in prod)."""

    @abstractmethod
    def fetch_slate(self, now: float) -> list[Event]:
        """Events currently open for betting."""

    @abstractmethod
    def fetch_lines(self, event_ids: list[str], now: float) -> list[MarketLine]:
        """Current market lines for the given events (one snapshot)."""

    @abstractmethod
    def fetch_results(self, event_ids: list[str], now: float) -> dict[str, dict[str, Any]]:
        """Final results for events that have completed (event_id → result dict)."""


class ContextSource(ABC):
    """Source of model features (injuries, lineups, weather, pace, rest …).
    Returns a generic feature dict per event — sport-agnostic (no overfitting)."""

    @abstractmethod
    def features(self, event: Event, now: float) -> dict[str, float]:
        ...


class NullContextSource(ContextSource):
    """No features — model runs as pure de-vig + recalibration. Safe default
    (never fabricates context features)."""

    def features(self, event, now):
        return {}
