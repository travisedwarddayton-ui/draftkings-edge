"""Measurement: how good were our probabilities and our bets, really.

CLV (closing-line value) is the leading indicator — beating the closing line is
evidence of edge before P&L has the sample size to prove it. Brier / log-loss /
reliability measure calibration. ROI / yield measure realized money.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def brier_score(probs: Sequence[float], outcomes: Sequence[int]) -> float:
    if not probs:
        return 0.0
    return sum((p - y) ** 2 for p, y in zip(probs, outcomes)) / len(probs)


def log_loss(probs: Sequence[float], outcomes: Sequence[int]) -> float:
    if not probs:
        return 0.0
    s = 0.0
    for p, y in zip(probs, outcomes):
        p = min(max(p, 1e-9), 1 - 1e-9)
        s += -(y * math.log(p) + (1 - y) * math.log(1 - p))
    return s / len(probs)


def reliability_bins(probs: Sequence[float], outcomes: Sequence[int],
                     n_bins: int = 10) -> list[dict[str, float]]:
    """Calibration curve: per probability-bin, mean predicted vs observed freq."""
    bins: list[dict[str, float]] = []
    for i in range(n_bins):
        lo, hi = i / n_bins, (i + 1) / n_bins
        idx = [j for j, p in enumerate(probs) if (lo <= p < hi or (i == n_bins - 1 and p == 1.0))]
        if not idx:
            continue
        pred = sum(probs[j] for j in idx) / len(idx)
        obs = sum(outcomes[j] for j in idx) / len(idx)
        bins.append({"lo": lo, "hi": hi, "n": len(idx),
                     "pred": round(pred, 4), "obs": round(obs, 4)})
    return bins


def clv(taken_decimal: float, closing_decimal: float) -> float:
    """Closing-line value as fractional edge captured vs the close.
    Positive ⇒ we got a better price than the market's final price."""
    if closing_decimal <= 0:
        return 0.0
    taken_implied = 1.0 / taken_decimal
    closing_implied = 1.0 / closing_decimal
    return closing_implied - taken_implied   # >0 means our taken prob was cheaper


def max_drawdown(pnl_series: Sequence[float]) -> float:
    """Largest peak-to-trough drop over a cumulative P&L series."""
    peak = float("-inf")
    mdd = 0.0
    cum = 0.0
    for x in pnl_series:
        cum += x
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    return mdd


def roi_and_yield(staked: float, pnl: float, n: int) -> tuple[float, float]:
    """ROI = profit / total staked. Yield = profit per bet / avg stake (here ROI
    serves both at flat-ish staking); returns (roi, yield)."""
    roi = pnl / staked if staked > 0 else 0.0
    yld = pnl / n if n > 0 else 0.0
    return roi, yld
