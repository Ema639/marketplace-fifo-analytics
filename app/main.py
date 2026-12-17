"""HTTP API и раздача веб-интерфейса.

Запуск: uvicorn app.main:app --reload
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterator, Literal, Optional

from fastapi import Depends, FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import db, marketplaces, reports, services
from .marketplaces import to_kop

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="EXPIM — управленческая аналитика", version="0.1.0")


_ready: set[str] = set()   # базы, в которых схема и тестовые данные уже созданы


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        path = str(db.db_path())
        if path not in _ready:
            db.init_schema(conn)
            services.ensure_seeded(conn)
            _ready.add(path)
        yield conn
    finally:
        conn.close()


@app.exception_handler(services.BusinessError)
def business_error_handler(_, exc: services.BusinessError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


# --- Входные модели ---------------------------------------------------------

Money = Decimal


class PurchaseIn(BaseModel):
    product_id: Optional[int] = None
    product_name: Optional[str] = Field(default=None, max_length=200)   # новый товар
    purchase_date: date
    quantity: int = Field(gt=0, le=1_000_000)
    unit_cost: Money = Field(ge=0, le=100_000_000, decimal_places=2)

    @model_validator(mode="after")
    def _product_given(self):
        if self.product_id is None and not (self.product_name or "").strip():
            raise ValueError("Выберите товар или введите название нового")
        return self


class SaleIn(BaseModel):
    product_id: int
    marketplace_id: int
    sale_date: date
    quantity: int = Field(gt=0, le=1_000_000)
    unit_price: Money = Field(ge=0, le=100_000_000, decimal_places=2)
    commission: Money = Field(default=Decimal(0), ge=0, decimal_places=2)
    logistics: Money = Field(default=Decimal(0), ge=0, decimal_places=2)
    advertising: Money = Field(default=Decimal(0), ge=0, decimal_places=2)


DateParam = Optional[date]


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


# --- Чтение -----------------------------------------------------------------

@app.get("/api/meta")
def meta(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {
        "products": [dict(r) for r in conn.execute("SELECT id, sku, name FROM products ORDER BY name")],
        "marketplaces": [dict(r) for r in conn.execute("SELECT id, code, name FROM marketplaces ORDER BY id")],
        "listings": [
            dict(r)
            for r in conn.execute(
                "SELECT l.product_id, m.code AS marketplace_code, l.external_sku "
                "FROM product_listings l JOIN marketplaces m ON m.id = l.marketplace_id"
            )
        ],
    }


@app.get("/api/dashboard")
def dashboard(
    date_from: DateParam = None,
    date_to: DateParam = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    return reports.dashboard(conn, _iso(date_from), _iso(date_to))


@app.get("/api/purchases")
def purchases(
    date_from: DateParam = None,
    date_to: DateParam = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict]:
    return reports.list_purchases(conn, _iso(date_from), _iso(date_to))


@app.get("/api/sales")
def sales(
    date_from: DateParam = None,
    date_to: DateParam = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict]:
    return reports.list_sales(conn, _iso(date_from), _iso(date_to))


@app.get("/api/details")
def details(
    metric: Literal["revenue", "cogs", "expenses", "profit", "margin", "stock"] = Query(...),
    date_from: DateParam = None,
    date_to: DateParam = None,
    product_id: Optional[int] = None,
    marketplace_id: Optional[int] = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    return reports.details(conn, metric, _iso(date_from), _iso(date_to), product_id, marketplace_id)


# --- Изменение --------------------------------------------------------------

@app.post("/api/purchases", status_code=201)
def create_purchase(body: PurchaseIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    product_id = body.product_id
    if product_id is None:
        with services.transaction(conn):
            product_id = services.get_or_create_product(conn, body.product_name or "")
    purchase_id = services.add_purchase(
        conn,
        product_id=product_id,
        purchase_date=body.purchase_date.isoformat(),
        quantity=body.quantity,
        unit_cost=to_kop(body.unit_cost),
    )
    return {"id": purchase_id, "product_id": product_id}


@app.post("/api/sales", status_code=201)
def create_sale(body: SaleIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    sale_id = services.add_sale(
        conn,
        product_id=body.product_id,
        marketplace_id=body.marketplace_id,
        sale_date=body.sale_date.isoformat(),
        quantity=body.quantity,
        unit_price=to_kop(body.unit_price),
        expenses={
            "commission": to_kop(body.commission),
            "logistics": to_kop(body.logistics),
            "advertising": to_kop(body.advertising),
        },
    )
    return {"id": sale_id}


@app.delete("/api/purchases/{purchase_id}")
def remove_purchase(purchase_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    services.delete_purchase(conn, purchase_id)
    return {"deleted": purchase_id}


@app.delete("/api/sales/{sale_id}")
def remove_sale(sale_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    services.delete_sale(conn, sale_id)
    return {"deleted": sale_id}


@app.post("/api/import/mock")
def import_mock(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Имитация очередного опроса площадок: те же операции загружаются повторно."""
    return services.import_sales(conn, marketplaces.fetch_mock_sales())


@app.post("/api/reset")
def reset(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    services.seed_demo(conn)
    return {"status": "ok"}


# --- Интерфейс --------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
