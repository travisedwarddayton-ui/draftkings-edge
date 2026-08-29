"""Structured logging (architecture rule #7: operationalisation)."""

from __future__ import annotations

import logging
import os
import sys


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        logger.addHandler(h)
        logger.setLevel(os.getenv("DK_EDGE_LOG_LEVEL", "INFO"))
    return logger
