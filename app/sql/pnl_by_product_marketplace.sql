-- Отчёт о прибылях и убытках в разрезе «товар x площадка» за период.
-- Источник — представление v_sale_pnl (см. app/schema.sql): выручка продажи,
-- себестоимость по FIFO из fifo_allocations и расходы площадки по категориям.
-- Свод по товарам, площадкам и итог получаются из этих строк суммированием.
SELECT
    product_id,
    product_name,
    marketplace_id,
    marketplace_code,
    marketplace_name,
    SUM(quantity)                   AS units,
    SUM(revenue)                    AS revenue,
    SUM(cogs)                       AS cogs,
    SUM(commission)                 AS commission,
    SUM(logistics)                  AS logistics,
    SUM(advertising)                AS advertising,
    SUM(expenses)                   AS expenses,
    SUM(revenue - cogs - expenses)  AS profit
FROM v_sale_pnl
WHERE (:date_from IS NULL OR sale_date >= :date_from)
  AND (:date_to   IS NULL OR sale_date <= :date_to)
GROUP BY product_id, marketplace_id
ORDER BY product_name, marketplace_name;
