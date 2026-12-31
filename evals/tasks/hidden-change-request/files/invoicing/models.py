"""Invoice data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class LineItem:
    item: str
    qty: int
    unit_price: Decimal

    def net(self) -> Decimal:
        return Decimal(self.qty) * Decimal(self.unit_price)


@dataclass
class Invoice:
    id: str
    customer: str
    issued: str
    lines: list[LineItem] = field(default_factory=list)
    currency: str = "CNY"
    status: str = "open"
