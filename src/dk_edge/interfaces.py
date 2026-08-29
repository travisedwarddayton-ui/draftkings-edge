"""Resources = the adapters/stores bound into graph nodes via closures (house
convention). One factory wires everything from Config so nodes stay pure and
testable. Switch real⇄in-memory infra with DK_EDGE_STORE=memory."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .adapters.base import ContextSource, NullContextSource, OddsSource
from .adapters.draftkings import DraftKingsSource
from .adapters.mock_source import MockContextSource, MockOddsSource
from .config import Config
from .learn.registry import ModelRegistry
from .storage.base import DocStore, GraphStore


@dataclass
class Resources:
    odds: OddsSource
    context: ContextSource
    docs: DocStore
    graph: GraphStore
    registry: ModelRegistry


def _build_docs(cfg: Config) -> DocStore:
    if os.getenv("DK_EDGE_STORE", "").lower() == "memory":
        from .storage.doc_store import MemoryDocStore
        return MemoryDocStore(cfg)
    from .storage.doc_store import MongoDocStore
    return MongoDocStore(cfg)


def _build_graph(cfg: Config) -> GraphStore:
    if os.getenv("DK_EDGE_STORE", "").lower() == "memory":
        from .storage.graph_store import MemoryGraphStore
        return MemoryGraphStore(cfg)
    from .storage.graph_store import FalkorGraphStore
    return FalkorGraphStore(cfg)


def _build_odds(cfg: Config) -> OddsSource:
    if cfg.odds_source == "draftkings":
        return DraftKingsSource()           # ⟦DE⟧ raises until wired
    return MockOddsSource(replay_path=cfg.replay_path)


def build_resources(cfg: Config) -> Resources:
    docs = _build_docs(cfg)
    odds = _build_odds(cfg)
    # mock world ships a synthetic context oracle so the full loop runs; real
    # deployments use a licensed stats feed here. ⟦DE⟧
    context: ContextSource = (MockContextSource(odds)
                              if isinstance(odds, MockOddsSource) else NullContextSource())
    return Resources(
        odds=odds, context=context, docs=docs,
        graph=_build_graph(cfg), registry=ModelRegistry(docs),
    )
