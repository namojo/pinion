"""Tiny pure function fixture for sandbox tests."""


def divide(a: int, b: int) -> float:
    if b == 0:
        raise ZeroDivisionError("b must not be zero")
    return a / b
