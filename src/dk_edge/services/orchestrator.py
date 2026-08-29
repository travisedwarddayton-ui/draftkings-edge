"""Orchestrator service (microservice #2).

Owns the LangGraph runtime and drives Build-Measure-Learn cycles on a schedule
(and, in production, on the ingestion line-movement trigger). Each tick runs ONE
cycle at wall-clock time; durable learning (model registry, ledger, metrics)
lives in the stores, so cycles are independent and the service is restart-safe.

Production note: swap `MemorySaver` for the MongoDB LangGraph checkpointer
(langgraph-checkpoint-mongodb) so in-flight cycle state also survives restarts
(ARCHITECTURE §12)."""

from __future__ import annotations

import time

from ..config import load_config
from ..graph.build_measure_learn import build_bml_graph
from ..interfaces import build_resources
from ..logging_setup import get_logger

log = get_logger("dk_edge.orchestrator")


def run_one_cycle(cfg, deps, graph, now: float) -> dict:
    init = {
        "run_id": f"{cfg.bankroll_id}-orch", "bankroll_id": cfg.bankroll_id,
        "cycle": 0, "now": now, "sim_step": 0.0, "bankroll": cfg.bankroll,
        "max_cycles": 1, "log": [],
    }
    cfg_thread = {"configurable": {"thread_id": f"{cfg.bankroll_id}:{int(now)}"},
                  "recursion_limit": 40}
    return graph.invoke(init, cfg_thread)


def main() -> None:
    cfg = load_config()
    deps = build_resources(cfg)
    graph = build_bml_graph(cfg, deps)
    log.info("orchestrator up — mode=%s bankroll=%s interval=%ds",
             cfg.mode, cfg.bankroll_id, cfg.poll_interval_sec)

    iters = cfg.max_cycles if cfg.max_cycles > 0 else None
    n = 0
    while iters is None or n < iters:
        out = run_one_cycle(cfg, deps, graph, time.time())
        m = out.get("metrics", {})
        log.info("cycle done: settled=%s logloss=%s roi=%s promoted=%s",
                 m.get("n"), m.get("log_loss"), m.get("roi"),
                 out.get("promotion", {}).get("promoted"))
        n += 1
        if iters is not None and n >= iters:
            break
        time.sleep(cfg.poll_interval_sec)


if __name__ == "__main__":
    main()
