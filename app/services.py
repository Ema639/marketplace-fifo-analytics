"""Операции над данными: добавление, удаление, импорт, пересчёт FIFO.

Каждая изменяющая функция выполняется в одной транзакции вместе с пересчётом FIFO.
Если после изменения какая-то продажа осталась без остатка — транзакция
откатывается целиком и данные остаются согласованными.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date

from . import marketplaces
from .fifo import InsufficientStock, Lot, Sale, allocate_fifo
from .marketplaces import NormalizedSale, to_kop

EXPENSE_CATEGORIES = ("commission", "logistics", "advertising")


class BusinessError(Exception):
    """Нарушение бизнес-правила; текст показывается пользователю."""


@contextmanager
def transaction(conn: sqlite3.Connection):
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _fmt_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


# --- FIFO -------------------------------------------------------------------

def rebuild_fifo(conn: sqlite3.Connection, product_id: int, hint: str = "") -> None:
    """Пересобирает распределение продаж по партиям для одного товара с нуля.

    `hint` — что сделать пользователю, если после изменения остатка не хватает.
    """
    lots = [
        Lot(r["id"], r["purchase_date"], r["quantity"], r["unit_cost"])
        for r in conn.execute(
            "SELECT id, purchase_date, quantity, unit_cost FROM purchases WHERE product_id = ?",
            (product_id,),
        )
    ]
    sales = [
        Sale(r["id"], r["sale_date"], r["quantity"])
        for r in conn.execute(
            "SELECT id, sale_date, quantity FROM sales WHERE product_id = ?", (product_id,)
        )
    ]
    try:
        allocations = allocate_fifo(lots, sales)
    except InsufficientStock as exc:
        name = conn.execute("SELECT name FROM products WHERE id = ?", (product_id,)).fetchone()["name"]
        raise BusinessError(
            f"Не хватает остатка: {name}, продажа {_fmt_date(exc.sale.date)} на {exc.sale.quantity} шт., "
            f"а к этой дате на складе {exc.available} шт. {hint}".strip()
        ) from exc

    conn.execute(
        "DELETE FROM fifo_allocations WHERE sale_id IN (SELECT id FROM sales WHERE product_id = ?)",
        (product_id,),
    )
    conn.executemany(
        "INSERT INTO fifo_allocations (sale_id, purchase_id, quantity, unit_cost) VALUES (?, ?, ?, ?)",
        [(a.sale_id, a.lot_id, a.quantity, a.unit_cost) for a in allocations],
    )


# --- Справочники ------------------------------------------------------------

def get_or_create_product(conn: sqlite3.Connection, name: str) -> int:
    name = name.strip()
    if not name:
        raise BusinessError("Укажите название товара.")
    row = conn.execute("SELECT id FROM products WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO products (name) VALUES (?)", (name,))
    conn.execute("UPDATE products SET sku = ? WHERE id = ?", (f"P-{cur.lastrowid:04d}", cur.lastrowid))
    return cur.lastrowid


def _require(conn: sqlite3.Connection, table: str, row_id: int, label: str) -> None:
    if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone() is None:
        raise BusinessError(f"{label} не найден(а).")


# --- Поступления ------------------------------------------------------------

def add_purchase(
    conn: sqlite3.Connection,
    *,
    product_id: int,
    purchase_date: str,
    quantity: int,
    unit_cost: int,
    external_id: str | None = None,
) -> int:
    with transaction(conn):
        _require(conn, "products", product_id, "Товар")
        cur = conn.execute(
            "INSERT INTO purchases (product_id, purchase_date, quantity, unit_cost, external_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (product_id, purchase_date, quantity, unit_cost, external_id),
        )
        # Поступление задним числом меняет очередь FIFO — пересчитываем весь товар.
        rebuild_fifo(conn, product_id)
        return cur.lastrowid


def delete_purchase(conn: sqlite3.Connection, purchase_id: int) -> None:
    with transaction(conn):
        row = conn.execute("SELECT product_id FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
        if row is None:
            raise BusinessError("Поступление не найдено.")
        conn.execute(
            "DELETE FROM fifo_allocations WHERE sale_id IN (SELECT id FROM sales WHERE product_id = ?)",
            (row["product_id"],),
        )
        conn.execute("DELETE FROM purchases WHERE id = ?", (purchase_id,))
        rebuild_fifo(conn, row["product_id"], hint="Без этого поступления продажам не хватит остатка, поэтому удалить его нельзя.")


# --- Продажи ----------------------------------------------------------------

def _set_expenses(conn: sqlite3.Connection, sale_id: int, expenses: dict[str, int]) -> None:
    conn.execute("DELETE FROM expenses WHERE sale_id = ?", (sale_id,))
    conn.executemany(
        "INSERT INTO expenses (sale_id, category, amount) VALUES (?, ?, ?)",
        [(sale_id, cat, expenses.get(cat, 0)) for cat in EXPENSE_CATEGORIES if expenses.get(cat, 0) > 0],
    )


def add_sale(
    conn: sqlite3.Connection,
    *,
    product_id: int,
    marketplace_id: int,
    sale_date: str,
    quantity: int,
    unit_price: int,
    expenses: dict[str, int] | None = None,
) -> int:
    with transaction(conn):
        _require(conn, "products", product_id, "Товар")
        _require(conn, "marketplaces", marketplace_id, "Площадка")
        cur = conn.execute(
            "INSERT INTO sales (product_id, marketplace_id, sale_date, quantity, unit_price, source) "
            "VALUES (?, ?, ?, ?, ?, 'manual')",
            (product_id, marketplace_id, sale_date, quantity, unit_price),
        )
        _set_expenses(conn, cur.lastrowid, expenses or {})
        rebuild_fifo(conn, product_id, hint="Сначала добавьте поступление.")
        return cur.lastrowid


def delete_sale(conn: sqlite3.Connection, sale_id: int) -> None:
    with transaction(conn):
        row = conn.execute("SELECT product_id FROM sales WHERE id = ?", (sale_id,)).fetchone()
        if row is None:
            raise BusinessError("Продажа не найдена.")
        conn.execute("DELETE FROM sales WHERE id = ?", (sale_id,))  # расходы и распределения — каскадом
        rebuild_fifo(conn, row["product_id"])


# --- Импорт с площадок ------------------------------------------------------

def import_sales(conn: sqlite3.Connection, sales: list[NormalizedSale]) -> dict[str, int]:
    """Идемпотентная загрузка продаж: ключ — (площадка, номер операции на площадке).

    Новая операция создаётся, изменившаяся — обновляется (площадка исправила данные
    задним числом), неизменившаяся — пропускается. Повторный импорт не создаёт дублей.
    """
    stats = {"created": 0, "updated": 0, "unchanged": 0}
    touched: set[int] = set()
    with transaction(conn):
        for s in sales:
            mp = conn.execute("SELECT id FROM marketplaces WHERE code = ?", (s.marketplace_code,)).fetchone()
            if mp is None:
                raise BusinessError(f"Неизвестная площадка: {s.marketplace_code}")
            listing = conn.execute(
                "SELECT product_id FROM product_listings WHERE marketplace_id = ? AND external_sku = ?",
                (mp["id"], s.external_sku),
            ).fetchone()
            if listing is None:
                raise BusinessError(
                    f"Товар с идентификатором {s.external_sku} на площадке {s.marketplace_code} "
                    f"не сопоставлен с товаром компании."
                )
            product_id = listing["product_id"]
            new_expenses = {
                "commission": s.commission,
                "logistics": s.logistics,
                "advertising": s.advertising,
            }
            existing = conn.execute(
                "SELECT id, product_id, sale_date, quantity, unit_price FROM sales "
                "WHERE marketplace_id = ? AND external_id = ?",
                (mp["id"], s.external_id),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    "INSERT INTO sales (product_id, marketplace_id, sale_date, quantity, unit_price, "
                    "external_id, source) VALUES (?, ?, ?, ?, ?, ?, 'import')",
                    (product_id, mp["id"], s.sale_date, s.quantity, s.unit_price, s.external_id),
                )
                _set_expenses(conn, cur.lastrowid, new_expenses)
                touched.add(product_id)
                stats["created"] += 1
                continue

            old_expenses = {
                r["category"]: r["amount"]
                for r in conn.execute("SELECT category, amount FROM expenses WHERE sale_id = ?", (existing["id"],))
            }
            same = (
                existing["product_id"] == product_id
                and existing["sale_date"] == s.sale_date
                and existing["quantity"] == s.quantity
                and existing["unit_price"] == s.unit_price
                and old_expenses == {k: v for k, v in new_expenses.items() if v > 0}
            )
            if same:
                stats["unchanged"] += 1
                continue

            conn.execute(
                "UPDATE sales SET product_id = ?, sale_date = ?, quantity = ?, unit_price = ? WHERE id = ?",
                (product_id, s.sale_date, s.quantity, s.unit_price, existing["id"]),
            )
            _set_expenses(conn, existing["id"], new_expenses)
            touched.update({product_id, existing["product_id"]})
            stats["updated"] += 1

        for product_id in touched:
            rebuild_fifo(conn, product_id)
    return stats


# --- Тестовые данные --------------------------------------------------------

def seed_demo(conn: sqlite3.Connection) -> None:
    """Очищает базу и загружает тестовые данные из задания."""
    seed_dir = marketplaces.SEED_DIR
    catalog = json.loads((seed_dir / "catalog.json").read_text(encoding="utf-8"))
    purchases = json.loads((seed_dir / "purchases.json").read_text(encoding="utf-8"))

    with transaction(conn):
        for table in ("fifo_allocations", "expenses", "sales", "purchases", "product_listings",
                      "products", "marketplaces"):
            conn.execute(f"DELETE FROM {table}")

        mp_ids = {}
        for mp in catalog["marketplaces"]:
            cur = conn.execute("INSERT INTO marketplaces (code, name) VALUES (?, ?)", (mp["code"], mp["name"]))
            mp_ids[mp["code"]] = cur.lastrowid

        product_ids = {}
        for product in catalog["products"]:
            cur = conn.execute("INSERT INTO products (sku, name) VALUES (?, ?)", (product["sku"], product["name"]))
            product_ids[product["sku"]] = cur.lastrowid
            for code, external_sku in product["listings"].items():
                conn.execute(
                    "INSERT INTO product_listings (product_id, marketplace_id, external_sku) VALUES (?, ?, ?)",
                    (cur.lastrowid, mp_ids[code], external_sku),
                )

        for p in purchases:
            conn.execute(
                "INSERT INTO purchases (product_id, purchase_date, quantity, unit_cost, external_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (product_ids[p["sku"]], p["date"], p["qty"], to_kop(p["unit_cost"]), p["doc_id"]),
            )

    import_sales(conn, marketplaces.fetch_mock_sales())


def ensure_seeded(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) FROM marketplaces").fetchone()[0] == 0:
        seed_demo(conn)
