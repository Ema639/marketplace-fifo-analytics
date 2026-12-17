-- Целевая структура БД (PostgreSQL) для боевой версии.
-- Прототип использует её упрощённое подмножество на SQLite: app/schema.sql.
-- Схемы: core — общие данные всех модулей, raw — сырые ответы площадок,
-- mart — производные данные для отчётов (их можно удалить и пересобрать).

CREATE SCHEMA core;
CREATE SCHEMA raw;
CREATE SCHEMA mart;

-- ---------------------------------------------------------------- справочники

CREATE TABLE core.products (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku         text NOT NULL UNIQUE,            -- внутренний артикул компании
    name        text NOT NULL,
    is_active   boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE core.marketplaces (
    id    smallint PRIMARY KEY,
    code  text NOT NULL UNIQUE,                  -- ozon, wb
    name  text NOT NULL
);

-- Кабинет продавца: у компании может быть несколько юрлиц и кабинетов на одной площадке.
CREATE TABLE core.marketplace_accounts (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    marketplace_id  smallint NOT NULL REFERENCES core.marketplaces(id),
    name            text NOT NULL,
    credentials_ref text NOT NULL,               -- ссылка на секрет в хранилище, не сам ключ
    is_active       boolean NOT NULL DEFAULT true
);

-- Один товар компании = разные идентификаторы на разных площадках и в разных кабинетах.
CREATE TABLE core.product_listings (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id    bigint NOT NULL REFERENCES core.products(id),
    account_id    bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    external_sku  text NOT NULL,                 -- идентификатор товара на площадке
    offer_id      text,                          -- артикул продавца на площадке
    valid_from    date NOT NULL DEFAULT CURRENT_DATE,
    valid_to      date,
    UNIQUE (account_id, external_sku)
);

CREATE TABLE core.expense_types (
    code       text PRIMARY KEY,                 -- commission, logistics, advertising, storage, penalty...
    name       text NOT NULL,
    is_direct  boolean NOT NULL                  -- относится ли на конкретную продажу
);

-- ------------------------------------------------------------- товарный учёт

-- Партия: поступление товара по своей цене. Возврат покупателя тоже создаёт партию
-- (source = 'return') с той себестоимостью, по которой товар был списан при продаже.
CREATE TABLE core.inventory_lots (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id   bigint NOT NULL REFERENCES core.products(id),
    received_at  date NOT NULL,
    quantity     integer NOT NULL CHECK (quantity > 0),
    unit_cost    numeric(14, 2) NOT NULL CHECK (unit_cost >= 0),
    source       text NOT NULL CHECK (source IN ('purchase', 'return', 'adjustment')),
    source_doc   text,                           -- номер документа закупки / id возврата
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, source_doc)
);
CREATE INDEX ix_lots_product_date ON core.inventory_lots (product_id, received_at, id);

CREATE TABLE core.sales (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    product_id   bigint NOT NULL REFERENCES core.products(id),
    external_id  text NOT NULL,                  -- номер операции на площадке
    sold_at      date NOT NULL,
    quantity     integer NOT NULL CHECK (quantity > 0),
    unit_price   numeric(14, 2) NOT NULL CHECK (unit_price >= 0),
    status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
    version      integer NOT NULL DEFAULT 1,     -- растёт при каждом исправлении от площадки
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (account_id, external_id)             -- ключ идемпотентности
);
CREATE INDEX ix_sales_product_date ON core.sales (product_id, sold_at, id);
CREATE INDEX ix_sales_date ON core.sales (sold_at);

CREATE TABLE core.returns (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sale_id      bigint NOT NULL REFERENCES core.sales(id),
    external_id  text NOT NULL,
    returned_at  date NOT NULL,
    quantity     integer NOT NULL CHECK (quantity > 0),
    refund_amount numeric(14, 2) NOT NULL,
    lot_id       bigint REFERENCES core.inventory_lots(id),   -- партия, в которую товар вернулся на склад
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (sale_id, external_id)
);

-- ------------------------------------------------------- финансовые операции

-- Единый журнал денежных операций площадок: комиссии, логистика, реклама, хранение,
-- штрафы, компенсации. Привязка к продаже и товару необязательна: хранение и реклама
-- кампании не относятся к одной продаже и распределяются при построении отчёта.
CREATE TABLE core.finance_operations (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id    bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    external_id   text NOT NULL,
    operation_at  date NOT NULL,
    expense_type  text NOT NULL REFERENCES core.expense_types(code),
    amount        numeric(14, 2) NOT NULL,       -- расход > 0, компенсация < 0
    sale_id       bigint REFERENCES core.sales(id),
    product_id    bigint REFERENCES core.products(id),
    version       integer NOT NULL DEFAULT 1,
    recorded_at   timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (account_id, external_id)
);
CREATE INDEX ix_finops_date ON core.finance_operations (operation_at);
CREATE INDEX ix_finops_sale ON core.finance_operations (sale_id);

-- ------------------------------------------------------- интеграции и аудит

-- Сырой ответ площадки хранится как есть: можно перечитать без повторного запроса к API,
-- разобрать спор с площадкой и доказать, откуда взялась цифра.
CREATE TABLE raw.marketplace_events (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id    bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    entity        text NOT NULL,                 -- sale, return, finance_operation
    external_id   text NOT NULL,
    payload       jsonb NOT NULL,
    payload_hash  bytea NOT NULL,                -- изменился ли объект с прошлой загрузки
    sync_run_id   bigint NOT NULL,
    received_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (account_id, entity, external_id, payload_hash)
);

CREATE TABLE raw.sync_runs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id    bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    entity        text NOT NULL,
    period_from   date NOT NULL,
    period_to     date NOT NULL,
    status        text NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    rows_received integer,
    rows_created  integer,
    rows_updated  integer,
    control_total numeric(16, 2),                -- сумма по данным площадки для сверки
    loaded_total  numeric(16, 2),                -- сумма того, что легло в core
    error         text,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);

-- Кто, когда и что изменил в учётных данных (в том числе исправления задним числом).
CREATE TABLE core.change_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entity      text NOT NULL,
    entity_id   bigint NOT NULL,
    changed_at  timestamptz NOT NULL DEFAULT now(),
    changed_by  text NOT NULL,                   -- пользователь или sync_run
    before      jsonb,
    after       jsonb
);

-- Закрытый период: исправления площадки за него не меняют утверждённый отчёт молча,
-- а попадают в отчёт отдельной строкой корректировки.
CREATE TABLE core.period_closings (
    period_month  date PRIMARY KEY,
    closed_at     timestamptz NOT NULL DEFAULT now(),
    closed_by     text NOT NULL,
    snapshot      jsonb NOT NULL                 -- утверждённые итоги периода
);

-- ------------------------------------------------------- производные данные

-- Результат FIFO: какая партия закрыла какую продажу. Пересобирается по товару
-- начиная с самой ранней изменившейся даты.
CREATE TABLE mart.fifo_allocations (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sale_id    bigint NOT NULL REFERENCES core.sales(id) ON DELETE CASCADE,
    lot_id     bigint NOT NULL REFERENCES core.inventory_lots(id),
    quantity   integer NOT NULL CHECK (quantity > 0),
    unit_cost  numeric(14, 2) NOT NULL
);
CREATE INDEX ix_alloc_sale ON mart.fifo_allocations (sale_id);
CREATE INDEX ix_alloc_lot ON mart.fifo_allocations (lot_id);

-- Дневная витрина для отчётов: день x товар x кабинет. Обновляется инкрементально
-- после пересчёта FIFO; финансовый отчёт читает её, а не сырые операции.
CREATE TABLE mart.daily_pnl (
    day          date NOT NULL,
    product_id   bigint NOT NULL REFERENCES core.products(id),
    account_id   bigint NOT NULL REFERENCES core.marketplace_accounts(id),
    units        integer NOT NULL,
    revenue      numeric(16, 2) NOT NULL,
    cogs         numeric(16, 2) NOT NULL,
    commission   numeric(16, 2) NOT NULL,
    logistics    numeric(16, 2) NOT NULL,
    advertising  numeric(16, 2) NOT NULL,
    other        numeric(16, 2) NOT NULL,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, product_id, account_id)
);
