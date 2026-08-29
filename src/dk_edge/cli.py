"""CLI: seed a replay slate, or run N Build-Measure-Learn cycles (paper mode).

  python -m dk_edge.cli seed [n_events]
  python -m dk_edge.cli cycle [n_cycles]
"""

from __future__ import annotations

import json
import os
import sys

from .adapters.mock_source import generate_replay_slate
from .config import load_config
from .graph.build_measure_learn import build_bml_graph
from .interfaces import build_resources
from .logging_setup import get_logger

log = get_logger("dk_edge.cli")


def seed(n_events: int = 200) -> None:
    cfg = load_config()
    slate = generate_replay_slate(n_events=n_events)
    os.makedirs(os.path.dirname(cfg.replay_path) or ".", exist_ok=True)
    with open(cfg.replay_path, "w") as f:
        json.dump(slate, f, indent=2)
    log.info("seeded %d events → %s", len(slate), cfg.replay_path)


def run_cycles(n_cycles: int = 1, sim_step: float = 3600.0) -> dict:
    cfg = load_config()
    deps = build_resources(cfg)
    graph = build_bml_graph(cfg, deps)

    # start the clock just before the slate's first event so it opens bettable
    slate = deps.odds.fetch_slate(0.0)
    now0 = min(e.start_time for e in slate) - 1.0

    init = {
        "run_id": f"{cfg.bankroll_id}-run", "bankroll_id": cfg.bankroll_id,
        "cycle": 0, "now": now0, "sim_step": sim_step, "bankroll": cfg.bankroll,
        "max_cycles": n_cycles, "log": [],
    }
    cfg_thread = {"configurable": {"thread_id": cfg.bankroll_id},
                  "recursion_limit": n_cycles * 16 + 20}
    final = graph.invoke(init, cfg_thread)

    m = final.get("metrics", {})
    promo = final.get("promotion", {})
    print("\n──────── BML run summary ────────")
    print(f" cycles run     : {final.get('cycle')}")
    print(f" settled bets   : {m.get('n', 0)}")
    print(f" log-loss       : {m.get('log_loss')}")
    print(f" brier          : {m.get('brier')}")
    print(f" ROI            : {m.get('roi')}")
    print(f" CLV (mean)     : {m.get('clv_mean')}")
    print(f" hit rate       : {m.get('hit_rate')}")
    print(f" last promotion : {promo.get('promoted')} — {promo.get('reason')}")
    print("─────────────────────────────────")
    return final


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    cmd = args[0]
    if cmd == "seed":
        seed(int(args[1]) if len(args) > 1 else 200)
    elif cmd == "cycle":
        run_cycles(int(args[1]) if len(args) > 1 else 1)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
