"""FalkorDB GraphStore + an in-memory variant.

The graph answers correlation/slate/entity questions. Upserts are batched with
UNWIND (rule #2). Correlation = selections sharing an Event or a Player, plus
explicit CORRELATED_WITH edges — consumed by the risk gate.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..config import Config
from .base import GraphStore


class FalkorGraphStore(GraphStore):
    def __init__(self, cfg: Config):
        from falkordb import FalkorDB
        db = FalkorDB(host=cfg.falkor_host, port=cfg.falkor_port)
        self._g = db.select_graph(cfg.falkor_graph)
        self._ensure()

    def _ensure(self) -> None:
        for stmt in (
            "CREATE INDEX FOR (e:Event) ON (e.event_id)",
            "CREATE INDEX FOR (s:Selection) ON (s.line_id)",
            "CREATE INDEX FOR (p:Player) ON (p.player_id)",
        ):
            try:
                self._g.query(stmt)
            except Exception:
                pass  # index already exists

    def upsert_event_graph(self, event, lines):
        self._g.query(
            """
            MERGE (sp:Sport {name:$sport})
            MERGE (lg:League {name:$league}) MERGE (sp)-[:HAS_LEAGUE]->(lg)
            MERGE (ev:Event {event_id:$event_id})
              SET ev.start_time=$start_time, ev.status=$status
            MERGE (lg)-[:HAS_EVENT]->(ev)
            MERGE (h:Team {name:$home})-[:COMPETES_IN]->(ev)
            MERGE (a:Team {name:$away})-[:COMPETES_IN]->(ev)
            """,
            params={**event},
        )
        self._g.query(
            """
            UNWIND $lines AS ln
            MATCH (ev:Event {event_id: ln.event_id})
            MERGE (m:Market {market_id: ev.event_id + ':' + ln.market_type})
              SET m.market_type = ln.market_type
            MERGE (ev)-[:HAS_MARKET]->(m)
            MERGE (s:Selection {line_id: ln.line_id})
              SET s.name = ln.selection
            MERGE (m)-[:HAS_SELECTION]->(s)
            FOREACH (_ IN CASE WHEN ln.player_id IS NULL THEN [] ELSE [1] END |
              MERGE (pl:Player {player_id: ln.player_id})
              MERGE (pl)-[:SUBJECT_OF]->(s))
            """,
            params={"lines": lines},
        )

    def correlated_selections(self, line_ids):
        if not line_ids:
            return {}
        res = self._g.query(
            """
            UNWIND $ids AS lid
            MATCH (s:Selection {line_id: lid})<-[:HAS_SELECTION]-(m:Market)<-[:HAS_MARKET]-(ev:Event)
            MATCH (ev)-[:HAS_MARKET]->(:Market)-[:HAS_SELECTION]->(o:Selection)
            WHERE o.line_id <> lid
            RETURN lid AS src, collect(DISTINCT o.line_id) AS corr
            """,
            params={"ids": line_ids},
        )
        return {row[0]: row[1] for row in res.result_set}

    def slate(self, league, start_before):
        res = self._g.query(
            """
            MATCH (:League {name:$league})-[:HAS_EVENT]->(ev:Event)
            WHERE ev.start_time < $before RETURN ev.event_id
            """,
            params={"league": league, "before": start_before},
        )
        return [row[0] for row in res.result_set]


class MemoryGraphStore(GraphStore):
    """In-memory graph: enough for correlation-by-shared-event + slate."""

    def __init__(self, cfg: Config | None = None):
        self._event_of_line: dict[str, str] = {}
        self._lines_of_event: dict[str, set[str]] = defaultdict(set)
        self._player_of_line: dict[str, str] = {}
        self._lines_of_player: dict[str, set[str]] = defaultdict(set)
        self._event_meta: dict[str, dict[str, Any]] = {}

    def upsert_event_graph(self, event, lines):
        self._event_meta[event["event_id"]] = event
        for ln in lines:
            self._event_of_line[ln["line_id"]] = ln["event_id"]
            self._lines_of_event[ln["event_id"]].add(ln["line_id"])
            pid = ln.get("player_id")
            if pid:
                self._player_of_line[ln["line_id"]] = pid
                self._lines_of_player[pid].add(ln["line_id"])

    def correlated_selections(self, line_ids):
        out: dict[str, list[str]] = {}
        for lid in line_ids:
            corr: set[str] = set()
            ev = self._event_of_line.get(lid)
            if ev:
                corr |= self._lines_of_event[ev]
            pid = self._player_of_line.get(lid)
            if pid:
                corr |= self._lines_of_player[pid]
            corr.discard(lid)
            out[lid] = sorted(corr)
        return out

    def slate(self, league, start_before):
        return [eid for eid, m in self._event_meta.items()
                if m.get("league") == league and m.get("start_time", 0) < start_before]
