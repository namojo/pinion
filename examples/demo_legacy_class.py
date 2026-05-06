"""v2.0 demo classes — characterizable instance methods.

Three styles, all pure (no IO, no globals, no time/random):

* :class:`Cart`        — plain class with explicit __init__ and mutating helpers.
* :class:`Address`     — frozen-shape ``@dataclass``.
* :class:`Subscription` — ``pydantic.BaseModel``.

Each class exposes deterministic methods that compute returns from
instance state plus arguments. They are intentionally small, branchy,
and free of external side effects so an LLM (or a mock) can generate
representative input cases without further scaffolding.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Plain class
# ---------------------------------------------------------------------------


class Cart:
    """A minimal shopping cart. ``items`` maps item-name to (qty, unit_price)."""

    def __init__(self, currency: str = "USD") -> None:
        self.currency = currency
        self.items: dict[str, tuple[int, float]] = {}
        self.discount_rate: float = 0.0

    def add_item(self, name: str, quantity: int, unit_price: float) -> None:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        if unit_price < 0:
            raise ValueError("unit_price must be non-negative")
        self.items[name] = (quantity, unit_price)

    def apply_discount(self, rate: float) -> None:
        if rate < 0 or rate > 1:
            raise ValueError("rate must be in [0, 1]")
        self.discount_rate = rate

    def total(self) -> float:
        gross = sum(qty * price for qty, price in self.items.values())
        if self.discount_rate:
            return round(gross * (1.0 - self.discount_rate), 2)
        return round(gross, 2)


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------


@dataclass
class Address:
    """A simple postal address. Pure formatting helpers only."""

    street: str
    city: str
    country: str = "US"
    postal_code: str | None = None

    def format_short(self) -> str:
        return f"{self.city}, {self.country}"

    def format_full(self) -> str:
        head = self.street
        tail = f"{self.city} {self.postal_code or ''}".strip()
        return f"{head}, {tail}, {self.country}"


# ---------------------------------------------------------------------------
# Pydantic model
# ---------------------------------------------------------------------------


class Subscription(BaseModel):
    """A bare-bones pydantic subscription record."""

    plan: str
    monthly_price: float
    started: date
    ended: date | None = None

    def monthly_cost(self, months: int) -> float:
        if months <= 0:
            raise ValueError("months must be positive")
        return round(self.monthly_price * months, 2)

    def is_active_at(self, when: date) -> bool:
        if when < self.started:
            return False
        if self.ended is None:
            return True
        return when <= self.ended


__all__ = ["Cart", "Address", "Subscription"]
