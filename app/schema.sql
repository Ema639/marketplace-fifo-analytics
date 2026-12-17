-- Схема прототипа (SQLite). Целевая схема для PostgreSQL — docs/schema_postgres.sql.
-- Деньги хранятся в копейках (INTEGER), даты — ISO-строки YYYY-MM-DD.

CREATE TABLE IF NOT EXISTS products (
    id   INTEGER PRIMARY KEY,
    sku  TEXT UNIQUE,                 -- внутренний артикул компании
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS marketplaces (
    id   INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,        -- ozon / wb
    name TEXT NOT NULL
);

-- Один товар = разные идентификаторы на разных площадках.
CREATE TABLE IF NOT EXISTS product_listings (
    id             INTEGER PRIMARY KEY,
    product_id     INTEGER NOT NULL REFERENCES products(id),
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    external_sku   TEXT NOT NULL,     -- Ozon SKU / WB nmId
    UNIQUE (marketplace_id, external_sku),
    UNIQUE (product_id, marketplace_id)
);

-- Поступление = партия со своей ценой закупки (основа FIFO).
CREATE TABLE IF NOT EXISTS purchases (
    id            INTEGER PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(id),
    purchase_date TEXT    NOT NULL,
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost     INTEGER NOT NULL CHECK (unit_cost >= 0),
    external_id   TEXT UNIQUE,        -- номер документа в источнике, ключ идемпотентности
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sales (
    id             INTEGER PRIMARY KEY,
    product_id     INTEGER NOT NULL REFERENCES products(id),
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    sale_date      TEXT    NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price     INTEGER NOT NULL CHECK (unit_price >= 0),
    external_id    TEXT,              -- номер операции на площадке, ключ идемпотентности
    source         TEXT NOT NULL DEFAULT 'manual',   -- manual / import
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (marketplace_id, external_id)
);

-- Расходы площадки, отнесённые на конкретную продажу.
CREATE TABLE IF NOT EXISTS expenses (
    id       INTEGER PRIMARY KEY,
    sale_id  INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    category TEXT    NOT NULL CHECK (category IN ('commission', 'logistics', 'advertising')),
    amount   INTEGER NOT NULL CHECK (amount >= 0),
    UNIQUE (sale_id, category)
);

-- Производные данные: какая партия закрыла какую продажу и по какой цене.
-- Полностью пересобираются по товару при любом изменении операций.
CREATE TABLE IF NOT EXISTS fifo_allocations (
    id          INTEGER PRIMARY KEY,
    sale_id     INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost   INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_purchases_product_date ON purchases (product_id, purchase_date);
CREATE INDEX IF NOT EXISTS ix_sales_product_date     ON sales (product_id, sale_date);
CREATE INDEX IF NOT EXISTS ix_sales_date             ON sales (sale_date);
CREATE INDEX IF NOT EXISTS ix_alloc_sale             ON fifo_allocations (sale_id);
CREATE INDEX IF NOT EXISTS ix_alloc_purchase         ON fifo_allocations (purchase_id);

-- Финансовый результат одной продажи. Себестоимость и расходы агрегируются
-- в отдельных подзапросах: прямой JOIN обеих таблиц к продаже размножил бы строки
-- (2 партии x 3 расхода = 6 строк) и завысил суммы.
CREATE VIEW IF NOT EXISTS v_sale_pnl AS
SELECT
    s.id                              AS sale_id,
    s.sale_date,
    s.product_id,
    p.name                            AS product_name,
    s.marketplace_id,
    m.code                            AS marketplace_code,
    m.name                            AS marketplace_name,
    s.quantity,
    s.unit_price,
    s.quantity * s.unit_price         AS revenue,
    COALESCE(c.cogs, 0)               AS cogs,
    COALESCE(e.commission, 0)         AS commission,
    COALESCE(e.logistics, 0)          AS logistics,
    COALESCE(e.advertising, 0)        AS advertising,
    COALESCE(e.total, 0)              AS expenses,
    s.source,
    s.external_id
FROM sales s
JOIN products p     ON p.id = s.product_id
JOIN marketplaces m ON m.id = s.marketplace_id
LEFT JOIN (
    SELECT sale_id, SUM(quantity * unit_cost) AS cogs
    FROM fifo_allocations
    GROUP BY sale_id
) c ON c.sale_id = s.id
LEFT JOIN (
    SELECT sale_id,
           SUM(CASE WHEN category = 'commission'  THEN amount ELSE 0 END) AS commission,
           SUM(CASE WHEN category = 'logistics'   THEN amount ELSE 0 END) AS logistics,
           SUM(CASE WHEN category = 'advertising' THEN amount ELSE 0 END) AS advertising,
           SUM(amount)                                                    AS total
    FROM expenses
    GROUP BY sale_id
) e ON e.sale_id = s.id;
