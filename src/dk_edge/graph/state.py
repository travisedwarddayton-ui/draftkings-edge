"""BMLState — the state threaded through one Build-Measure-Learn cycle and
across cycles (the loop reuses the same state, advancing `now`/`cycle`).

Kept as plain dicts inside the lists so the state serializes cleanly through the
checkpointer (resume/replay)."""

from __future__ import annotations

from typing import Any, TypedDict


class BMLState(TypedDict, total=False):
    run_id: str
    bankroll_id: str
    cycle: int
    max_cycles: int            # loop stops when cycle >= max_cycles (or halt)
    now: float                 # simulation/wall clock (epoch sec)
    sim_step: float            # how far `now` advances per cycle (replay/demo)
    bankroll: float

    # BUILD
    events: list[dict[str, Any]]
    lines: list[dict[str, Any]]
    predictions: list[dict[str, Any]]
    candidate_edges: list[dict[str, Any]]
    approved_tickets: list[dict[str, Any]]

    # MEASURE
    metrics: dict[str, Any]

    # LEARN
    diagnosis: dict[str, Any]
    challenger: dict[str, Any] | None
    promotion: dict[str, Any]

    # control
    halt: bool
    log: list[str]
