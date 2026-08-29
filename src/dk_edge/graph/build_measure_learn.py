"""Wire the Build-Measure-Learn StateGraph.

One cyclic StateGraph: tick → BUILD → MEASURE → LEARN → (loop | END). Compiled
with a checkpointer so a cycle is resumable and per-bankroll isolated
(thread_id = bankroll_id). Helpers are pure libs called from nodes; all
orchestration lives here (rule #4: LangGraph-first)."""

from __future__ import annotations

from functools import partial

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from ..config import Config
from ..interfaces import Resources
from . import nodes
from .state import BMLState

# nodes bound with (cfg, deps); plain (state)->partial functions
_BOUND = [
    "tick", "ingest", "build_graph", "predict", "price_edges", "risk_gate",
    "place_bets", "capture_clv", "settle", "measure", "diagnose", "calibrate",
    "promote_gate",
]

# the single linear spine of one cycle
_SPINE = [
    "tick", "ingest", "build_graph", "predict", "price_edges", "risk_gate",
    "place_bets", "capture_clv", "settle", "measure", "diagnose", "calibrate",
    "promote_gate",
]


def build_bml_graph(cfg: Config, deps: Resources, checkpointer=None):
    g = StateGraph(BMLState)
    for name in _BOUND:
        g.add_node(name, partial(getattr(nodes, name), cfg=cfg, deps=deps))

    g.add_edge(START, _SPINE[0])
    for a, b in zip(_SPINE, _SPINE[1:]):
        g.add_edge(a, b)

    # LOOP: after the LEARN phase, continue to the next cycle or stop
    g.add_conditional_edges("promote_gate", nodes.should_continue,
                            {"continue": "tick", "stop": END})

    return g.compile(checkpointer=checkpointer or MemorySaver())
