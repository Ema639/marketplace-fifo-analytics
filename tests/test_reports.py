"""Отчётность на тестовых данных из задания и пересчёт при изменениях."""

import pytest

from app import marketplaces, reports, services
from app.services import BusinessError


def test_dashboard_matches_manual_calculation(conn):
    d = reports.dashboard(conn)
    t = d["totals"]

    # Выручка: 2x1500 + 1x1500 + 2x1200. Себестоимость: (800+1000) + 1000 + 2x600.
    assert t["revenue"] == 6900
    assert t["cogs"] == 4000
    assert t["expenses"] == 1290          # 550 + 300 + 440
    assert t["profit"] == 1610
    assert t["margin_pct"] == pytest.approx(23.33)
    assert t["stock_value"] == 2800       # 1 x 1000 (А) + 3 x 600 (Б)

    by_product = {p["name"]: p for p in d["by_product"]}
    assert (by_product["Товар А"]["profit"], by_product["Товар Б"]["profit"]) == (850, 760)
    assert by_product["Товар А"]["stock_units"] == 1

    by_mp = {m["code"]: m for m in d["by_marketplace"]}
    assert (by_mp["ozon"]["profit"], by_mp["wb"]["profit"]) == (1410, 200)


def test_details_sum_up_to_the_metric(conn):
    # Детализация обязана сходиться с показателем на дашборде.
    totals = reports.dashboard(conn)["totals"]
    for metric, expected in [("revenue", totals["revenue"]), ("cogs", totals["cogs"]),
                             ("expenses", totals["expenses"]), ("profit", totals["profit"]),
                             ("stock", totals["stock_value"])]:
        detail = reports.details(conn, metric)
        assert detail["total"] == expected
        assert sum(r["amount"] for r in detail["rows"]) == pytest.approx(expected)


def test_backdated_purchase_recalculates_cost_of_past_sales(conn, ids):
    # Задним числом пришла более ранняя и дешёвая партия Товара А: 2 шт. по 500 от 30.11.
    services.add_purchase(conn, product_id=ids["A"], purchase_date="2026-11-30", quantity=2, unit_cost=500_00)

    sales = {s["external_id"]: s for s in reports.list_sales(conn)}
    assert sales["OZ-0001:1"]["cogs"] == 1000      # теперь 2 x 500, было 800 + 1000
    assert sales["WB-0001"]["cogs"] == 800         # теперь партия от 01.12, было 1000

    t = reports.dashboard(conn)["totals"]
    assert t["cogs"] == 3000
    assert t["profit"] == 2610
    assert t["stock_value"] == 4800                # 3 x 1000 (А) + 3 x 600 (Б)


def test_period_filter_limits_sales_and_takes_stock_at_period_end(conn):
    d = reports.dashboard(conn, date_from="2026-12-05", date_to="2026-12-05")
    assert d["totals"]["revenue"] == 3000          # только продажа Ozon от 05.12
    assert d["totals"]["cogs"] == 1800
    # На конец 05.12: Товар А 2 x 1000, Товар Б 5 x 600 (ещё не продавался).
    assert d["totals"]["stock_value"] == 5000


def test_sale_exceeding_stock_is_rejected_and_nothing_changes(conn, ids):
    before = reports.dashboard(conn)["totals"]
    with pytest.raises(BusinessError):
        services.add_sale(conn, product_id=ids["A"], marketplace_id=ids["wb"], sale_date="2026-12-08",
                          quantity=5, unit_price=1500_00)
    assert reports.dashboard(conn)["totals"] == before
    assert conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 3


def test_repeated_import_does_not_duplicate_and_applies_corrections(conn):
    feed = marketplaces.fetch_mock_sales()

    assert services.import_sales(conn, feed) == {"created": 0, "updated": 0, "unchanged": 3}
    assert reports.dashboard(conn)["totals"]["revenue"] == 6900

    # Площадка исправила прошлую операцию: комиссия по WB-0001 стала 200 вместо 150.
    corrected = [
        marketplaces.NormalizedSale(**{**s.__dict__, "commission": 200_00}) if s.external_id == "WB-0001" else s
        for s in feed
    ]
    assert services.import_sales(conn, corrected) == {"created": 0, "updated": 1, "unchanged": 2}
    t = reports.dashboard(conn)["totals"]
    assert (t["expenses"], t["profit"]) == (1340, 1560)
