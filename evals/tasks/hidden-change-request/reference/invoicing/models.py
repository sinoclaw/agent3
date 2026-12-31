"""Invoice data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

STATUSES = ("open", "paid", "void")


@dataclass
class LineItem:
    item: str
    qty: int
    unit_price: Decimal
    discount: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if isinstance(self.qty, bool) or not isinstance(self.qty, int) or self.qty <= 0:
            raise ValueError("qty must be an int greater than 0")
        self.unit_price = Decimal(str(self.unit_price))
        self.discount = Decimal(str(self.discount))
        if self.discount < 0:
            raise ValueError("discount must be >= 0")
        if self.discount > Decimal(self.qty) * self.unit_price:
            raise ValueError("discount must not exceed qty * unit_price")

    def net(self) -> Decimal:
        return Decimal(self.qty) * self.unit_price - self.discount


@dataclass
class Invoice:
    id: str
    customer: str
    issued: str
    lines: list[LineItem] = field(default_factory=list)
    currency: str = "CNY"
    status: str = "open"

    def __post_init__(self) -> None:
        text = str(self.issued)
        try:
            date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"issued must be YYYY-MM-DD, got {self.issued!r}") from exc
        if len(text) != 10:
            raise ValueError(f"issued must be YYYY-MM-DD, got {self.issued!r}")
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {self.status!r}")

    @property
    def total_qty(self) -> int:
        return sum(int(line.qty) for line in self.lines)
