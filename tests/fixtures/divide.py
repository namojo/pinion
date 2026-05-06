"""Pure function with a value branch and an exception branch.

Used by coverage_check tests: feeding a normal case and a zero-divisor
case should fully cover both branches.
"""


def safe_div(a: float, b: float) -> float:
    if b == 0:
        raise ZeroDivisionError("b must be non-zero")
    return a / b
