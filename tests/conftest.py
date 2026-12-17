import pytest

from app import db, services


@pytest.fixture()
def conn():
    """Пустая база в памяти с тестовыми данными из задания."""
    connection = db.connect(":memory:")
    db.init_schema(connection)
    services.seed_demo(connection)
    yield connection
    connection.close()


@pytest.fixture()
def ids(conn):
    """Идентификаторы товаров и площадок по понятным именам."""
    products = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM products")}
    marketplaces = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM marketplaces")}
    return {"A": products["Товар А"], "B": products["Товар Б"], **marketplaces}
