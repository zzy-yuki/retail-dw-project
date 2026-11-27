USE retail_lab;

WITH conflicts AS (
    SELECT customer_id
    FROM dwd_orders
    GROUP BY customer_id
    HAVING MIN(gender) <> MAX(gender) OR MIN(age) <> MAX(age)
)
SELECT ASSERT_TRUE(COUNT(*) = 0) FROM conflicts;

CREATE TABLE IF NOT EXISTS dim_category (category_key INT, category STRING) STORED AS ORC;
INSERT OVERWRITE TABLE dim_category
SELECT ROW_NUMBER() OVER (ORDER BY category), category
FROM (SELECT DISTINCT category FROM dwd_orders) categories;

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_id STRING, gender STRING, age INT, age_group STRING
) STORED AS ORC;

WITH attrs AS (
    SELECT customer_id, MAX(gender) AS gender, MAX(age) AS age
    FROM dwd_orders GROUP BY customer_id
)
INSERT OVERWRITE TABLE dim_customer
SELECT customer_id, gender, age,
       CASE WHEN age < 30 THEN '18-29'
            WHEN age < 40 THEN '30-39'
            WHEN age < 50 THEN '40-49'
            ELSE '50+' END AS age_group
FROM attrs;

CREATE OR REPLACE VIEW v_order_star AS
SELECT f.invoice_no, f.order_date, c.category_key, c.category,
       u.customer_id, u.age_group, f.quantity, f.line_amount
FROM dwd_orders f
LEFT JOIN dim_category c ON f.category = c.category
LEFT JOIN dim_customer u ON f.customer_id = u.customer_id;

SELECT COUNT(*) AS n, COUNT(DISTINCT invoice_no) AS orders,
       SUM(CASE WHEN age_group IS NULL OR category_key IS NULL THEN 1 ELSE 0 END) AS unmatched,
       SUM(line_amount) AS amount
FROM v_order_star;

SELECT age_group, COUNT(DISTINCT customer_id) AS customers, SUM(line_amount) AS amount
FROM v_order_star
GROUP BY age_group
ORDER BY amount DESC;