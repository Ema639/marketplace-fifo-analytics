"""Расчёт себестоимости методом FIFO.

Чистая функция без базы данных: на вход партии и продажи одного товара,
на выход — какая партия закрыла какую продажу. Так логику удобно тестировать
и можно пересобрать с нуля при изменении данных задним числом.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Lot:
    id: int
    date: str        # YYYY-MM-DD
    quantity: int
    unit_cost: int   # копейки


@dataclass(frozen=True)
class Sale:
    id: int
    date: str
    quantity: int


@dataclass(frozen=True)
class Allocation:
    sale_id: int
    lot_id: int
    quantity: int
    unit_cost: int


class InsufficientStock(Exception):
    """Продажа не обеспечена остатком на свою дату."""

    def __init__(self, sale: Sale, available: int):
        self.sale = sale
        self.available = available
        super().__init__(
            f"sale {sale.id} on {sale.date}: requested {sale.quantity}, available {available}"
        )


def allocate_fifo(lots: Iterable[Lot], sales: Iterable[Sale]) -> list[Allocation]:
    """Распределяет продажи по партиям: первой списывается самая ранняя партия.

    Продажа может списать только партии, поступившие не позже её даты.
    При равных датах порядок задаёт id (порядок ввода в систему).
    """
    lots = sorted(lots, key=lambda lot: (lot.date, lot.id))
    sales = sorted(sales, key=lambda sale: (sale.date, sale.id))
    remaining = [lot.quantity for lot in lots]

    allocations: list[Allocation] = []
    i = 0
    for sale in sales:
        need = sale.quantity
        while need > 0:
            while i < len(lots) and remaining[i] == 0:
                i += 1
            if i == len(lots) or lots[i].date > sale.date:
                raise InsufficientStock(sale, available=sale.quantity - need)
            take = min(need, remaining[i])
            allocations.append(Allocation(sale.id, lots[i].id, take, lots[i].unit_cost))
            remaining[i] -= take
            need -= take
    return allocations
