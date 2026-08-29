"""Storage ABCs — the swap-point for persistence (rule #3). Nodes depend on
these, never on pymongo/falkordb directly."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class DocStore(ABC):
    """Document + time-series + ledger + registry store (MongoDB in prod)."""

    @abstractmethod
    def upsert(self, collection: str, key: dict[str, Any], doc: dict[str, Any]) -> None: ...

    @abstractmethod
    def bulk_upsert(self, collection: str, key_field: str, docs: list[dict[str, Any]]) -> int: ...

    @abstractmethod
    def append_ts(self, collection: str, doc: dict[str, Any]) -> None:
        """Append a time-series point (line snapshot)."""

    @abstractmethod
    def find(self, collection: str, query: dict[str, Any],
             sort: list[tuple[str, int]] | None = None, limit: int = 0) -> list[dict[str, Any]]: ...

    @abstractmethod
    def find_one(self, collection: str, query: dict[str, Any]) -> dict[str, Any] | None: ...


class GraphStore(ABC):
    """Relationship store (FalkorDB in prod)."""

    @abstractmethod
    def upsert_event_graph(self, event: dict[str, Any], lines: list[dict[str, Any]]) -> None:
        """Upsert Event→Market→Selection (+ teams/players) for one event."""

    @abstractmethod
    def correlated_selections(self, line_ids: list[str]) -> dict[str, list[str]]:
        """For each line_id, return line_ids it is correlated with (shared event /
        player / explicit CORRELATED_WITH edge). Used by the risk gate."""

    @abstractmethod
    def slate(self, league: str, start_before: float) -> list[str]:
        """Return event_ids for a league starting before a time (fan-out source)."""
