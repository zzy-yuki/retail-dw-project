-- stage: dwd
-- 一行对应一条有效小票记录。ODS 保留本练习所用的原始字段，可按 source_row 回查。
CREATE TABLE dwd_orders AS
WITH cleaned AS (
    SELECT
        source_row,
        TRIM(invoice_no) AS order_id,
        NULLIF(TRIM(customer_id), '') AS customer_id,
        TRIM(category) AS category,
        CASE
            WHEN TRIM(quantity) <> '' AND TRIM(quantity) NOT GLOB '*[^0-9]*'
            THEN CAST(TRIM(quantity) AS INTEGER)
        END AS quantity,
        cents(TRIM(price)) AS price_cents,
        iso_date(TRIM(invoice_date)) AS order_date
    FROM ods_orders
)
SELECT source_row, order_id, customer_id, category, quantity, order_date,
       CASE WHEN price_is_unit() THEN quantity * price_cents ELSE price_cents END AS amount_cents
FROM cleaned
WHERE order_id <> '' AND category <> '' AND quantity > 0
  AND price_cents > 0 AND order_date IS NOT NULL;

-- stage: dwm
-- 用户 × 天。汇总后没有品类字段。
CREATE TABLE dwm_customer_day AS
SELECT customer_id, order_date, COUNT(DISTINCT order_id) AS order_count,
       SUM(quantity) AS quantity, SUM(amount_cents) AS amount_cents
FROM dwd_orders
WHERE customer_id IS NOT NULL
GROUP BY customer_id, order_date;

-- stage: dws
-- 月份 × 品类，从仍有品类字段的 DWD 聚合。
CREATE TABLE dws_category_month AS
SELECT SUBSTR(order_date, 1, 7) AS month, category,
       COUNT(DISTINCT order_id) AS order_count,
       SUM(quantity) AS quantity, SUM(amount_cents) AS amount_cents
FROM dwd_orders
GROUP BY month, category;

-- stage: dm
-- 月度金额按品类汇总表相加。订单数和去重客户数在月粒度上重新计数。
CREATE TABLE dm_monthly_sales AS
WITH sales AS (
    SELECT month, SUM(quantity) AS quantity, SUM(amount_cents) AS amount_cents
    FROM dws_category_month
    GROUP BY month
), counts AS (
    SELECT SUBSTR(order_date, 1, 7) AS month,
           COUNT(DISTINCT order_id) AS order_count,
           COUNT(DISTINCT customer_id) AS customer_count
    FROM dwd_orders
    GROUP BY month
)
SELECT month, order_count, customer_count, quantity, amount_cents
FROM sales JOIN counts USING (month);

CREATE TABLE dm_category_rank AS
WITH totals AS (
    SELECT category, SUM(amount_cents) AS amount_cents
    FROM dws_category_month
    GROUP BY category
)
SELECT RANK() OVER (ORDER BY amount_cents DESC) AS sales_rank, category, amount_cents
FROM totals;
