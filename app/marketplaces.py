"""Адаптеры площадок: приводят ответ каждой площадки к единому виду.

У Ozon и Wildberries разные форматы и разные идентификаторы товара. Адаптер —
единственное место, которое знает формат площадки; дальше система работает
с нормализованной операцией `NormalizedSale`.

В прототипе ответы читаются из файлов app/seed/*_mock.json (упрощённая имитация,
не реальные схемы API). В боевой версии вместо чтения файла будет HTTP-клиент.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterator

SEED_DIR = Path(__file__).resolve().parent / "seed"


def to_kop(value) -> int:
    """Рубли (строка, число или Decimal) -> копейки без ошибок округления float."""
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class NormalizedSale:
    marketplace_code: str
    external_id: str      # идентификатор операции на площадке
    external_sku: str     # идентификатор товара на площадке
    sale_date: str
    quantity: int
    unit_price: int       # копейки
    commission: int
    logistics: int
    advertising: int


def parse_ozon(payload: dict) -> Iterator[NormalizedSale]:
    for posting in payload["result"]["postings"]:
        fin = posting.get("financial", {})
        for n, item in enumerate(posting["products"], start=1):
            # В одном отправлении может быть несколько товаров: расходы относим на первую строку.
            first = n == 1
            yield NormalizedSale(
                marketplace_code="ozon",
                external_id=f'{posting["posting_number"]}:{n}',
                external_sku=str(item["sku"]),
                sale_date=posting["delivered_at"][:10],
                quantity=int(item["quantity"]),
                unit_price=to_kop(item["price"]),
                commission=to_kop(fin.get("commission", 0)) if first else 0,
                logistics=to_kop(fin.get("logistics", 0)) if first else 0,
                advertising=to_kop(fin.get("advertising", 0)) if first else 0,
            )


def parse_wb(payload: dict) -> Iterator[NormalizedSale]:
    for row in payload["sales"]:
        yield NormalizedSale(
            marketplace_code="wb",
            external_id=str(row["srid"]),
            external_sku=str(row["nmId"]),
            sale_date=row["date"][:10],
            quantity=int(row["quantity"]),
            unit_price=to_kop(row["retail_price"]),
            commission=to_kop(row.get("commission", 0)),
            logistics=to_kop(row.get("delivery", 0)),
            advertising=to_kop(row.get("advert", 0)),
        )


ADAPTERS = {
    "ozon": ("ozon_mock.json", parse_ozon),
    "wb": ("wb_mock.json", parse_wb),
}


def fetch_mock_sales() -> list[NormalizedSale]:
    """Имитация опроса API площадок: читает сохранённые ответы и нормализует их."""
    sales: list[NormalizedSale] = []
    for filename, parser in ADAPTERS.values():
        payload = json.loads((SEED_DIR / filename).read_text(encoding="utf-8"))
        sales.extend(parser(payload))
    return sales
