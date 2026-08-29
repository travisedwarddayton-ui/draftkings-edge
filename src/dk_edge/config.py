"""Environment-driven config. All secrets/limits via env, never hardcoded
(architecture rule #6). One immutable Config per process/bankroll."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _f(key: str, default: float) -> float:
    return float(os.getenv(key, default))


def _i(key: str, default: int) -> int:
    return int(os.getenv(key, default))


@dataclass(frozen=True)
class Config:
    mode: str = os.getenv("DK_EDGE_MODE", "paper")          # paper | live

    # stores
    mongo_uri: str = os.getenv("DK_EDGE_MONGO_URI", "mongodb://localhost:27017")
    mongo_db: str = os.getenv("DK_EDGE_MONGO_DB", "dk_edge")
    falkor_host: str = os.getenv("DK_EDGE_FALKOR_HOST", "localhost")
    falkor_port: int = _i("DK_EDGE_FALKOR_PORT", 6379)
    falkor_graph: str = os.getenv("DK_EDGE_FALKOR_GRAPH", "dk_edge")

    # data source
    odds_source: str = os.getenv("DK_EDGE_ODDS_SOURCE", "mock")
    replay_path: str = os.getenv("DK_EDGE_REPLAY_PATH", "./data/replay_slate.json")

    # bankroll / risk
    bankroll_id: str = os.getenv("DK_EDGE_BANKROLL_ID", "default")
    bankroll: float = _f("DK_EDGE_BANKROLL", 10000.0)
    max_stake_pct: float = _f("DK_EDGE_MAX_STAKE_PCT", 0.02)
    kelly_fraction: float = _f("DK_EDGE_KELLY_FRACTION", 0.25)
    max_event_exposure_pct: float = _f("DK_EDGE_MAX_EVENT_EXPOSURE_PCT", 0.05)
    min_edge: float = _f("DK_EDGE_MIN_EDGE", 0.02)
    daily_stop_loss_pct: float = _f("DK_EDGE_DAILY_STOP_LOSS_PCT", 0.10)

    # loop / realtime
    max_cycles: int = _i("DK_EDGE_MAX_CYCLES", 1)
    poll_interval_sec: int = _i("DK_EDGE_POLL_INTERVAL_SEC", 30)
    batch_size: int = _i("DK_EDGE_BATCH_SIZE", 500)

    # learning
    holdout_n: int = _i("DK_EDGE_HOLDOUT_N", 200)
    promote_logloss_margin: float = _f("DK_EDGE_PROMOTE_LOGLOSS_MARGIN", 0.005)
    promote_clv_tolerance: float = _f("DK_EDGE_PROMOTE_CLV_TOLERANCE", 0.0)

    @property
    def is_live(self) -> bool:
        return self.mode == "live"


def load_config() -> Config:
    return Config()
