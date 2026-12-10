"""Exponential backoff with full jitter."""

from __future__ import annotations

import random


def backoff_delay(attempt: int, base: float = 1.0, cap: float = 60.0, rng: random.Random | None = None) -> float:
    r = rng or random.Random()  # noqa: S311 - jitter, not crypto
    return r.uniform(0, min(cap, base * (2 ** max(0, attempt - 1))))
