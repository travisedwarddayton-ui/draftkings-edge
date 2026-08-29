"""Settlement service (microservice #3).

Captures the closing line (CLV) and grades finished tickets. Reuses the graph's
`capture_clv` and `settle` node logic (DRY — same code path the loop uses), run
on wall-clock time against the shared stores. Independently deployable."""

from __future__ import annotations

import time

from ..config import load_config
from ..graph import nodes
from ..interfaces import build_resources
from ..logging_setup import get_logger

log = get_logger("dk_edge.settlement")


def settle_once(cfg, deps) -> None:
    state = {"bankroll_id": cfg.bankroll_id, "now": time.time(),
             "sim_step": cfg.poll_interval_sec, "cycle": 0, "log": []}
    nodes.capture_clv(state, cfg=cfg, deps=deps)
    nodes.settle(state, cfg=cfg, deps=deps)


def main() -> None:
    cfg = load_config()
    deps = build_resources(cfg)
    iters = cfg.max_cycles if cfg.max_cycles > 0 else None
    n = 0
    while iters is None or n < iters:
        settle_once(cfg, deps)
        n += 1
        if iters is not None and n >= iters:
            break
        time.sleep(cfg.poll_interval_sec)


if __name__ == "__main__":
    main()
