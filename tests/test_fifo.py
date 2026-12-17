"""Чистая логика FIFO — без базы данных."""

import pytest

from app.fifo import Allocation, InsufficientStock, Lot, Sale, allocate_fifo


def test_sale_spans_two_lots_at_different_prices():
    # Товар А из задания: партии 1 x 800 и 3 x 1000, продажи 2 шт. и 1 шт.
    lots = [Lot(1, "2026-12-01", 1, 800_00), Lot(2, "2026-12-03", 3, 1000_00)]
    sales = [Sale(10, "2026-12-05", 2), Sale(11, "2026-12-06", 1)]

    allocations = allocate_fifo(lots, sales)

    assert allocations == [
        Allocation(sale_id=10, lot_id=1, quantity=1, unit_cost=800_00),
        Allocation(sale_id=10, lot_id=2, quantity=1, unit_cost=1000_00),
        Allocation(sale_id=11, lot_id=2, quantity=1, unit_cost=1000_00),
    ]
    cogs = {sid: sum(a.quantity * a.unit_cost for a in allocations if a.sale_id == sid) for sid in (10, 11)}
    assert cogs == {10: 1800_00, 11: 1000_00}


def test_order_is_by_date_not_by_input_order():
    # Партия, введённая позже, но датированная раньше, списывается первой.
    lots = [Lot(1, "2026-12-03", 2, 1000_00), Lot(2, "2026-12-01", 2, 700_00)]
    allocations = allocate_fifo(lots, [Sale(10, "2026-12-05", 3)])
    assert [(a.lot_id, a.quantity) for a in allocations] == [(2, 2), (1, 1)]


def test_sale_cannot_use_lot_received_after_it():
    lots = [Lot(1, "2026-12-01", 1, 800_00), Lot(2, "2026-12-10", 5, 900_00)]
    with pytest.raises(InsufficientStock) as exc:
        allocate_fifo(lots, [Sale(10, "2026-12-05", 2)])
    assert exc.value.available == 1
