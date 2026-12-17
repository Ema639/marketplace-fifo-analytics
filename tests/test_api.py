"""Сквозная проверка через HTTP: добавили операцию — показатели пересчитались."""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPIM_DB", str(tmp_path / "test.db"))
    return TestClient(app)


def test_new_sale_recalculates_dashboard(client):
    meta = client.get("/api/meta").json()
    product_b = next(p["id"] for p in meta["products"] if p["name"] == "Товар Б")
    wb = next(m["id"] for m in meta["marketplaces"] if m["code"] == "wb")

    resp = client.post("/api/sales", json={
        "product_id": product_b, "marketplace_id": wb, "sale_date": "2026-12-08",
        "quantity": 1, "unit_price": "1300.50", "commission": 130, "logistics": 60, "advertising": 0,
    })
    assert resp.status_code == 201

    t = client.get("/api/dashboard").json()["totals"]
    assert t["revenue"] == 8200.5                  # 6900 + 1300.50
    assert t["cogs"] == 4600                       # + 1 x 600
    assert t["expenses"] == 1480                   # + 190
    assert t["profit"] == 2120.5
    assert t["stock_value"] == 2200                # Товар Б: осталось 2 x 600


def test_overselling_returns_readable_error(client):
    meta = client.get("/api/meta").json()
    resp = client.post("/api/sales", json={
        "product_id": meta["products"][0]["id"], "marketplace_id": meta["marketplaces"][0]["id"],
        "sale_date": "2026-12-08", "quantity": 99, "unit_price": 1000,
    })
    assert resp.status_code == 409
    assert "Не хватает остатка" in resp.json()["detail"]
