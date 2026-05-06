"""Fixture exposing both a top-level function and a class method.

Analyzer must accept the top-level function and refuse the class method.
"""


def top_level(x: int) -> int:
    return x * 2


class Calc:
    def method_inside(self, x: int) -> int:  # must be rejected by analyzer
        return x + 1
