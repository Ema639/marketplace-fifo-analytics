"""Отчёты: читают данные SQL-запросами и сворачивают их для интерфейса.

Внутри все суммы в копейках (целые числа); в рубли переводятся на выходе.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

from .db import load_sql

PNL_SQL = load_sql("pnl_by_product_marketplace.sql")
STOCK_SQL = load_sql("stock_lots.sql")

MONEY_FIELDS = ("revenue", "cogs", "commission", "logistics", "advertising", "expenses", "profit")
CATEGORY_LABELS = {"commission": "Комиссия", "logistics": "Логистика", "advertising": "Реклама"}


def rub(kop: int | None) -> float:
    return round((kop or 0) / 100, 2)


def margin_pct(profit: int, revenue: int) -> float | None:
    """Маржинальность = прибыль / выручка. Без выручки показатель не определён."""
    return round(profit / revenue * 100, 2) if revenue else None


def _period(date_from: str | None, date_to: str | None) -> dict[str, str | None]:
    return {"date_from": date_from, "date_to": date_to}


def _rollup(rows: list[dict], key: str | None) -> list[dict]:
    """Суммирует строки отчёта по ключу (product_id / marketplace_id / всё вместе)."""
    groups: dict[Any, dict] = {}
    for r in rows:
        k = r[key] if key else None
        g = groups.setdefault(k, {"units": 0, **{f: 0 for f in MONEY_FIELDS}})
        g["units"] += r["units"]
        for f in MONEY_FIELDS:
            g[f] += r[f]
        if key == "product_id":
            g.update(product_id=r["product_id"], name=r["product_name"])
        elif key == "marketplace_id":
            g.update(marketplace_id=r["marketplace_id"], name=r["marketplace_name"], code=r["marketplace_code"])
    return list(groups.values())


def _money_out(row: dict) -> dict:
    out = dict(row)
    out["margin_pct"] = margin_pct(row["profit"], row["revenue"])
    for f in MONEY_FIELDS:
        out[f] = rub(row[f])
    return out


def stock_lots(conn: sqlite3.Connection, as_of: str | None) -> list[dict]:
    return [dict(r) for r in conn.execute(STOCK_SQL, {"as_of": as_of})]


def dashboard(conn: sqlite3.Connection, date_from: str | None = None, date_to: str | None = None) -> dict:
    grain = [dict(r) for r in conn.execute(PNL_SQL, _period(date_from, date_to))]

    # Остатки — это состояние на дату, поэтому считаются на конец периода.
    lots = stock_lots(conn, date_to)
    stock_by_product: dict[int, dict] = {}
    for lot in lots:
        p = stock_by_product.setdefault(
            lot["product_id"],
            {"product_id": lot["product_id"], "name": lot["product_name"], "units": 0, "value": 0, "lots": []},
        )
        value = lot["remaining"] * lot["unit_cost"]
        p["units"] += lot["remaining"]
        p["value"] += value
        p["lots"].append({
            "lot_id": lot["lot_id"],
            "date": lot["purchase_date"],
            "received": lot["received"],
            "sold": lot["sold"],
            "remaining": lot["remaining"],
            "unit_cost": rub(lot["unit_cost"]),
            "value": rub(value),
        })
    stock_value = sum(p["value"] for p in stock_by_product.values())
    stock_units = sum(p["units"] for p in stock_by_product.values())

    totals_rows = _rollup(grain, None)
    totals = totals_rows[0] if totals_rows else {"units": 0, **{f: 0 for f in MONEY_FIELDS}}

    by_product = {p["product_id"]: p for p in _rollup(grain, "product_id")}
    # Товар без продаж в периоде, но с остатком, тоже должен быть виден.
    for pid, s in stock_by_product.items():
        by_product.setdefault(pid, {"product_id": pid, "name": s["name"], "units": 0, **{f: 0 for f in MONEY_FIELDS}})
    products_out = []
    for pid, p in by_product.items():
        row = _money_out(p)
        row["stock_units"] = stock_by_product.get(pid, {}).get("units", 0)
        row["stock_value"] = rub(stock_by_product.get(pid, {}).get("value", 0))
        products_out.append(row)
    products_out.sort(key=lambda r: (-r["profit"], r["name"]))

    marketplaces_out = [_money_out(m) for m in _rollup(grain, "marketplace_id")]
    marketplaces_out.sort(key=lambda r: (-r["profit"], r["name"]))

    cells = []
    for r in grain:
        cell = _money_out(r)
        cell["expense_share_pct"] = round(r["expenses"] / r["revenue"] * 100, 2) if r["revenue"] else None
        cells.append(cell)
    cells.sort(key=lambda r: -r["expenses"])

    data_range = conn.execute(
        "SELECT MIN(d) AS dmin, MAX(d) AS dmax FROM ("
        "SELECT sale_date AS d FROM sales UNION ALL SELECT purchase_date FROM purchases)"
    ).fetchone()

    totals_out = _money_out(totals)
    totals_out["stock_value"] = rub(stock_value)
    totals_out["stock_units"] = stock_units

    return {
        "period": {
            "date_from": date_from,
            "date_to": date_to,
            "data_min": data_range["dmin"],
            "data_max": data_range["dmax"],
        },
        "totals": totals_out,
        "by_product": products_out,
        "by_marketplace": marketplaces_out,
        "by_product_marketplace": cells,
        "stock": {
            "as_of": date_to,
            "products": [
                {**p, "value": rub(p["value"])} for p in sorted(stock_by_product.values(), key=lambda p: p["name"])
            ],
        },
    }


def list_purchases(conn: sqlite3.Connection, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    rows = conn.execute(
        """
        SELECT pu.id, pu.purchase_date, pu.product_id, p.name AS product_name, pu.quantity, pu.unit_cost,
               pu.external_id,
               COALESCE((SELECT SUM(quantity) FROM fifo_allocations fa WHERE fa.purchase_id = pu.id), 0) AS sold
        FROM purchases pu
        JOIN products p ON p.id = pu.product_id
        WHERE (:date_from IS NULL OR pu.purchase_date >= :date_from)
          AND (:date_to   IS NULL OR pu.purchase_date <= :date_to)
        ORDER BY pu.purchase_date, pu.id
        """,
        _period(date_from, date_to),
    )
    return [
        {
            "id": r["id"],
            "date": r["purchase_date"],
            "product_id": r["product_id"],
            "product_name": r["product_name"],
            "quantity": r["quantity"],
            "unit_cost": rub(r["unit_cost"]),
            "amount": rub(r["quantity"] * r["unit_cost"]),
            "sold": r["sold"],
            "remaining": r["quantity"] - r["sold"],
            "external_id": r["external_id"],
        }
        for r in rows
    ]


def list_sales(conn: sqlite3.Connection, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM v_sale_pnl
            WHERE (:date_from IS NULL OR sale_date >= :date_from)
              AND (:date_to   IS NULL OR sale_date <= :date_to)
            ORDER BY sale_date, sale_id
            """,
            _period(date_from, date_to),
        )
    ]
    allocations: dict[int, list[dict]] = defaultdict(list)
    for a in conn.execute(
        """
        SELECT fa.sale_id, fa.purchase_id, pu.purchase_date, fa.quantity, fa.unit_cost
        FROM fifo_allocations fa
        JOIN purchases pu ON pu.id = fa.purchase_id
        ORDER BY pu.purchase_date, pu.id
        """
    ):
        allocations[a["sale_id"]].append({
            "lot_id": a["purchase_id"],
            "lot_date": a["purchase_date"],
            "quantity": a["quantity"],
            "unit_cost": rub(a["unit_cost"]),
            "amount": rub(a["quantity"] * a["unit_cost"]),
        })

    out = []
    for r in rows:
        profit = r["revenue"] - r["cogs"] - r["expenses"]
        out.append({
            "id": r["sale_id"],
            "date": r["sale_date"],
            "product_id": r["product_id"],
            "product_name": r["product_name"],
            "marketplace_id": r["marketplace_id"],
            "marketplace_name": r["marketplace_name"],
            "quantity": r["quantity"],
            "unit_price": rub(r["unit_price"]),
            "revenue": rub(r["revenue"]),
            "cogs": rub(r["cogs"]),
            "commission": rub(r["commission"]),
            "logistics": rub(r["logistics"]),
            "advertising": rub(r["advertising"]),
            "expenses": rub(r["expenses"]),
            "profit": rub(profit),
            "margin_pct": margin_pct(profit, r["revenue"]),
            "source": r["source"],
            "external_id": r["external_id"],
            "allocations": allocations.get(r["sale_id"], []),
        })
    return out


# --- Детализация показателя -------------------------------------------------

def details(
    conn: sqlite3.Connection,
    metric: str,
    date_from: str | None = None,
    date_to: str | None = None,
    product_id: int | None = None,
    marketplace_id: int | None = None,
) -> dict:
    """Возвращает операции, из которых сложился показатель, и формулу расчёта."""
    params = {
        "date_from": date_from,
        "date_to": date_to,
        "product_id": product_id,
        "marketplace_id": marketplace_id,
    }
    sale_filter = """
        (:date_from IS NULL OR v.sale_date >= :date_from)
        AND (:date_to IS NULL OR v.sale_date <= :date_to)
        AND (:product_id IS NULL OR v.product_id = :product_id)
        AND (:marketplace_id IS NULL OR v.marketplace_id = :marketplace_id)
    """
    col = lambda key, label, kind="text": {"key": key, "label": label, "type": kind}  # noqa: E731

    if metric == "revenue":
        rows = [
            {
                "date": r["sale_date"], "marketplace": r["marketplace_name"], "product": r["product_name"],
                "quantity": r["quantity"], "unit_price": rub(r["unit_price"]), "amount": rub(r["revenue"]),
            }
            for r in conn.execute(f"SELECT * FROM v_sale_pnl v WHERE {sale_filter} ORDER BY sale_date, sale_id", params)
        ]
        return {
            "metric": metric,
            "title": "Выручка",
            "formula": "Сумма по продажам: количество × цена за единицу",
            "columns": [col("date", "Дата продажи", "date"), col("marketplace", "Площадка"), col("product", "Товар"),
                        col("quantity", "Кол-во", "int"), col("unit_price", "Цена", "money"),
                        col("amount", "Выручка", "money")],
            "rows": rows,
            "total": round(sum(r["amount"] for r in rows), 2),
        }

    if metric == "cogs":
        rows = [
            {
                "date": r["sale_date"], "marketplace": r["marketplace_name"], "product": r["product_name"],
                "lot_date": r["purchase_date"], "quantity": r["quantity"], "unit_cost": rub(r["unit_cost"]),
                "amount": rub(r["quantity"] * r["unit_cost"]),
            }
            for r in conn.execute(
                f"""
                SELECT v.sale_date, v.marketplace_name, v.product_name, pu.purchase_date, fa.quantity, fa.unit_cost
                FROM v_sale_pnl v
                JOIN fifo_allocations fa ON fa.sale_id = v.sale_id
                JOIN purchases pu ON pu.id = fa.purchase_id
                WHERE {sale_filter}
                ORDER BY v.sale_date, v.sale_id, pu.purchase_date, pu.id
                """,
                params,
            )
        ]
        return {
            "metric": metric,
            "title": "Себестоимость продаж (FIFO)",
            "formula": "Каждая продажа списывает самые ранние партии: количество из партии × цена закупки партии",
            "columns": [col("date", "Дата продажи", "date"), col("marketplace", "Площадка"), col("product", "Товар"),
                        col("lot_date", "Партия от", "date"), col("quantity", "Списано", "int"),
                        col("unit_cost", "Цена закупки", "money"), col("amount", "Себестоимость", "money")],
            "rows": rows,
            "total": round(sum(r["amount"] for r in rows), 2),
        }

    if metric == "expenses":
        rows = [
            {
                "date": r["sale_date"], "marketplace": r["marketplace_name"], "product": r["product_name"],
                "category": CATEGORY_LABELS[r["category"]], "amount": rub(r["amount"]),
            }
            for r in conn.execute(
                f"""
                SELECT v.sale_date, v.marketplace_name, v.product_name, e.category, e.amount
                FROM v_sale_pnl v
                JOIN expenses e ON e.sale_id = v.sale_id
                WHERE {sale_filter}
                ORDER BY v.sale_date, v.sale_id,
                         CASE e.category WHEN 'commission' THEN 1 WHEN 'logistics' THEN 2 ELSE 3 END
                """,
                params,
            )
        ]
        return {
            "metric": metric,
            "title": "Расходы площадок",
            "formula": "Сумма комиссии, логистики и рекламы по продажам периода",
            "columns": [col("date", "Дата продажи", "date"), col("marketplace", "Площадка"), col("product", "Товар"),
                        col("category", "Статья"), col("amount", "Сумма", "money")],
            "rows": rows,
            "total": round(sum(r["amount"] for r in rows), 2),
        }

    if metric in ("profit", "margin"):
        rows, revenue, profit = [], 0, 0
        for r in conn.execute(f"SELECT * FROM v_sale_pnl v WHERE {sale_filter} ORDER BY sale_date, sale_id", params):
            p = r["revenue"] - r["cogs"] - r["expenses"]
            revenue += r["revenue"]
            profit += p
            rows.append({
                "date": r["sale_date"], "marketplace": r["marketplace_name"], "product": r["product_name"],
                "revenue": rub(r["revenue"]), "cogs": rub(r["cogs"]), "expenses": rub(r["expenses"]),
                "amount": rub(p), "margin_pct": margin_pct(p, r["revenue"]),
            })
        columns = [col("date", "Дата продажи", "date"), col("marketplace", "Площадка"), col("product", "Товар"),
                   col("revenue", "Выручка", "money"), col("cogs", "Себестоимость", "money"),
                   col("expenses", "Расходы", "money"), col("amount", "Прибыль", "money")]
        if metric == "margin":
            columns.append(col("margin_pct", "Маржа", "pct"))
            return {
                "metric": metric,
                "title": "Маржинальность",
                "formula": "Прибыль ÷ выручка × 100 %",
                "columns": columns,
                "rows": rows,
                "total": margin_pct(profit, revenue),
                "total_type": "pct",
                "total_note": f"{_fmt(rub(profit))} ₽ прибыли ÷ {_fmt(rub(revenue))} ₽ выручки",
            }
        return {
            "metric": metric,
            "title": "Прибыль",
            "formula": "Выручка − себестоимость по FIFO − расходы площадок",
            "columns": columns,
            "rows": rows,
            "total": rub(profit),
        }

    if metric == "stock":
        rows = [
            {
                "product": lot["product_name"], "lot_date": lot["purchase_date"], "received": lot["received"],
                "sold": lot["sold"], "remaining": lot["remaining"], "unit_cost": rub(lot["unit_cost"]),
                "amount": rub(lot["remaining"] * lot["unit_cost"]),
            }
            for lot in stock_lots(conn, date_to)
            if lot["remaining"] > 0 and (product_id is None or lot["product_id"] == product_id)
        ]
        return {
            "metric": metric,
            "title": "Деньги в товарных остатках",
            "formula": "По каждой партии: остаток × цена закупки этой партии. Остаток считается на конец периода",
            "columns": [col("product", "Товар"), col("lot_date", "Партия от", "date"),
                        col("received", "Поступило", "int"), col("sold", "Продано", "int"),
                        col("remaining", "Остаток", "int"), col("unit_cost", "Цена закупки", "money"),
                        col("amount", "Стоимость", "money")],
            "rows": rows,
            "total": round(sum(r["amount"] for r in rows), 2),
        }

    raise ValueError(f"unknown metric: {metric}")


def _fmt(value: float) -> str:
    text = f"{value:,.2f}".replace(",", " ").replace(".", ",")
    return text[:-3] if text.endswith(",00") else text
