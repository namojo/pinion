"""Minimal pure function fixture used by analyzer / emitter / coverage tests."""


def add(a: int, b: int = 0) -> int:
    """Return the sum of two ints."""
    return a + b
