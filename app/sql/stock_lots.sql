-- Остатки по партиям на дату :as_of (NULL = на текущий момент).
-- Остаток партии = поступило минус то, что FIFO списал на продажи не позже :as_of.
SELECT
    pu.id                                   AS lot_id,
    pu.product_id,
    p.name                                  AS product_name,
    pu.purchase_date,
    pu.quantity                             AS received,
    pu.unit_cost,
    COALESCE(a.sold, 0)                     AS sold,
    pu.quantity - COALESCE(a.sold, 0)       AS remaining
FROM purchases pu
JOIN products p ON p.id = pu.product_id
LEFT JOIN (
    SELECT fa.purchase_id, SUM(fa.quantity) AS sold
    FROM fifo_allocations fa
    JOIN sales s ON s.id = fa.sale_id
    WHERE (:as_of IS NULL OR s.sale_date <= :as_of)
    GROUP BY fa.purchase_id
) a ON a.purchase_id = pu.id
WHERE (:as_of IS NULL OR pu.purchase_date <= :as_of)
ORDER BY p.name, pu.purchase_date, pu.id;
