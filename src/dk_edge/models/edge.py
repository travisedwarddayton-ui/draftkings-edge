"""Pure pricing math. No I/O, no state — called from nodes (rule #4)."""

from __future__ import annotations

import math
from collections.abc import Sequence


def american_to_decimal(a: int) -> float:
    return 1.0 + (a / 100.0 if a > 0 else 100.0 / abs(a))


def decimal_to_implied(decimal_odds: float) -> float:
    """Raw implied probability (still contains the vig)."""
    return 1.0 / decimal_odds


def devig_proportional(implied: Sequence[float]) -> list[float]:
    """Remove the book's overround proportionally → 'fair' probabilities.

    For a market whose selections' raw implied probs sum to `overround` (>1),
    each fair prob = implied_i / overround. This is the market's own estimate of
    the true probability, stripped of the book's margin.
    """
    total = sum(implied)
    if total <= 0:
        return [0.0 for _ in implied]
    return [p / total for p in implied]


def expected_value(prob: float, decimal_odds: float) -> float:
    """EV per unit stake: win (odds-1) with prob, lose 1 with (1-prob)."""
    return prob * (decimal_odds - 1.0) - (1.0 - prob)


def kelly_fraction(prob: float, decimal_odds: float) -> float:
    """Full-Kelly optimal stake fraction. b = net decimal odds, q = 1-p.
    f* = (b*p - q) / b. Clamped at 0 (never stake on -EV)."""
    b = decimal_odds - 1.0
    if b <= 0:
        return 0.0
    f = (b * prob - (1.0 - prob)) / b
    return max(0.0, f)


def logit(p: float) -> float:
    p = min(max(p, 1e-9), 1 - 1e-9)
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)
