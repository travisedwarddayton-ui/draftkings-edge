"""Recalibration: fit Platt scaling on settled (prob, outcome) pairs.

Gradient descent on logistic loss for `p' = sigmoid(a*logit(p) + b)`. Pure,
deterministic, dependency-light. Produces the (a, b) that a challenger model
carries. This is the concrete "learn" step of the loop.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..models.edge import logit, sigmoid


def fit_platt(probs: Sequence[float], outcomes: Sequence[int],
              iters: int = 500, lr: float = 0.05) -> tuple[float, float]:
    """Return (a, b) minimizing logistic loss of sigmoid(a*logit(p)+b) vs y.
    Starts at identity (1, 0); too-few samples ⇒ returns identity."""
    if len(probs) < 30:
        return 1.0, 0.0

    z = [logit(p) for p in probs]
    a, b = 1.0, 0.0
    n = len(z)
    for _ in range(iters):
        ga = gb = 0.0
        for zi, y in zip(z, outcomes):
            pred = sigmoid(a * zi + b)
            err = pred - y
            ga += err * zi
            gb += err
        a -= lr * ga / n
        b -= lr * gb / n
    return a, b


def apply_platt(prob: float, a: float, b: float) -> float:
    return sigmoid(a * logit(prob) + b)
