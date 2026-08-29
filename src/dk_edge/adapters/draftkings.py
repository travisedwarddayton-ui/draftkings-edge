"""⟦DE⟧ DraftKings live odds adapter — STUB.

DraftKings does not publish a public, documented odds API. Wiring this means
sourcing prices from EITHER (a) a licensed sports-data/odds provider whose feed
includes DraftKings lines, OR (b) an explicitly authorized DraftKings feed —
in compliance with DraftKings' Terms of Service and applicable gambling law.

This stub RAISES rather than returning invented prices. The system must never
fabricate market data (ground-or-research rule). Replace the bodies below with
your authorized feed, mapping its payloads into the `Event` / `MarketLine`
contracts. Until then, run with DK_EDGE_ODDS_SOURCE=mock.
"""

from __future__ import annotations

from typing import Any

from ..contracts import Event, MarketLine
from .base import OddsSource

_NOT_WIRED = (
    "DraftKingsSource is not wired. DraftKings has no public odds API; supply an "
    "authorized/licensed feed and map it into Event/MarketLine here. "
    "Run with DK_EDGE_ODDS_SOURCE=mock until then."
)


class DraftKingsSource(OddsSource):
    def __init__(self, **kwargs: Any):
        self._cfg = kwargs

    def fetch_slate(self, now: float) -> list[Event]:
        raise NotImplementedError(_NOT_WIRED)

    def fetch_lines(self, event_ids: list[str], now: float) -> list[MarketLine]:
        raise NotImplementedError(_NOT_WIRED)

    def fetch_results(self, event_ids: list[str], now: float) -> dict[str, dict[str, Any]]:
        raise NotImplementedError(_NOT_WIRED)
