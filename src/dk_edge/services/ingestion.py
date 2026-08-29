"""Ingestion service (microservice #1).

Polls the odds source, appends every line snapshot to the `odds_ts` time-series
collection, and emits a line-movement signal when implied probability moves past
a threshold — which the orchestrator can consume to fire an off-schedule cycle
(event-driven realtime, ARCHITECTURE §8). Independently deployable; touches only
the stores."""

from __future__ import annotations

import time

from ..config import Config, load_config
from ..interfaces import build_resources
from ..logging_setup import get_logger
from ..models.edge import american_to_decimal, decimal_to_implied

log = get_logger("dk_edge.ingestion")
_MOVE_THRESHOLD = 0.03   # implied-prob move that flags a sharp line


def ingest_once(cfg: Config, deps) -> list[str]:
    now = time.time()
    events = deps.odds.fetch_slate(now)
    deps.docs.bulk_upsert("events", "event_id", [e.model_dump(mode="json") for e in events])
    open_ids = [e.event_id for e in events if e.status.value == "scheduled"]
    lines = deps.odds.fetch_lines(open_ids, now)

    moved: list[str] = []
    for ln in lines:
        prev = deps.docs.find("odds_ts", {"line_id": ln.line_id}, sort=[("ts", -1)], limit=1)
        deps.docs.append_ts("odds_ts", ln.model_dump(mode="json"))
        if prev:
            prev_implied = decimal_to_implied(american_to_decimal(prev[0]["american_odds"]))
            if abs(decimal_to_implied(ln.decimal_odds) - prev_implied) >= _MOVE_THRESHOLD:
                moved.append(ln.line_id)
    if moved:
        log.info("ingest: %d lines moved ≥ %.2f → re-evaluate trigger", len(moved), _MOVE_THRESHOLD)
        deps.docs.upsert("triggers", {"kind": "line_move"},
                         {"kind": "line_move", "line_ids": moved, "ts": now})
    log.info("ingest: %d events, %d lines snapshotted", len(events), len(lines))
    return moved


def main() -> None:
    cfg = load_config()
    deps = build_resources(cfg)
    iters = cfg.max_cycles if cfg.max_cycles > 0 else None
    n = 0
    while iters is None or n < iters:
        ingest_once(cfg, deps)
        n += 1
        if iters is not None and n >= iters:
            break
        time.sleep(cfg.poll_interval_sec)


if __name__ == "__main__":
    main()
