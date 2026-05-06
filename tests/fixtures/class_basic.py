"""Fixture for v2 analyzer class tests."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from pydantic import BaseModel


class Counter:
    """Plain class with branchy methods."""

    def __init__(self, start: int = 0, step: int = 1) -> None:
        self.value = start
        self.step = step

    def bump(self, by: int | None = None) -> int:
        if by is None:
            self.value += self.step
        else:
            self.value += by
        return self.value

    def reset(self) -> None:
        self.value = 0

    @classmethod
    def zero(cls) -> "Counter":
        return cls(start=0)

    @staticmethod
    def safe_div(a: int, b: int) -> float:
        if b == 0:
            raise ZeroDivisionError("b cannot be zero")
        return a / b

    def _private(self) -> None:
        return None


@dataclass
class Point:
    x: float
    y: float = 0.0

    def distance_from_origin(self) -> float:
        return (self.x * self.x + self.y * self.y) ** 0.5


class Box(BaseModel):
    width: float
    height: float

    def area(self) -> float:
        return self.width * self.height


class _AbstractThing(ABC):
    @abstractmethod
    def do(self) -> None:
        ...


class CustomMeta(type):
    pass


class _MetaUser(metaclass=CustomMeta):
    pass
