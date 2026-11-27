USE retail_lab;

-- 1. 清洗视图（可重复执行，改逻辑直接重跑）
CREATE OR REPLACE VIEW v_orders_checked AS
WITH raw AS (
    SELECT TRIM(invoice_no) AS invoice_no,
           TRIM(customer_id) AS customer_id,
           TRIM(gender) AS gender,
           TRIM(age) AS age_raw,
           TRIM(category) AS category,
           TRIM(quantity) AS qty_raw,
           TRIM(price) AS price_raw,
           TRIM(payment_method) AS payment_method,
           TRIM(invoice_date) AS date_raw,
           SPLIT(TRIM(invoice_date), '/') AS parts
    FROM ods_orders
), normalized AS (
    SELECT invoice_no, customer_id, gender, category, payment_method, date_raw,
           CASE WHEN age_raw RLIKE '^[0-9]+$' THEN CAST(age_raw AS INT) END AS age,
           CASE WHEN qty_raw RLIKE '^[0-9]+$' THEN CAST(qty_raw AS INT) END AS quantity,
           CAST(price_raw AS DECIMAL(18,2)) AS line_amount,
           CASE WHEN date_raw RLIKE '^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$'
                THEN CONCAT_WS('-', parts[2], LPAD(parts[1],2,'0'), LPAD(parts[0],2,'0'))
           END AS iso_date
    FROM raw
), typed AS (
    SELECT *, CAST(iso_date AS DATE) AS order_date FROM normalized
)
SELECT invoice_no, customer_id, gender, age, category, quantity, line_amount,
       payment_method, order_date, date_raw,
       CASE
           WHEN COALESCE(invoice_no,'')   = '' THEN 'missing_invoice'
           WHEN COALESCE(customer_id,'')  = '' THEN 'missing_customer'
           WHEN COALESCE(gender,'')       = '' THEN 'missing_gender'
           WHEN age IS NULL OR age < 18 OR age > 120 THEN 'invalid_age'
           WHEN COALESCE(category,'')     = '' THEN 'missing_category'
           WHEN quantity IS NULL OR quantity <= 0 THEN 'invalid_quantity'
           WHEN line_amount IS NULL OR line_amount <= 0 THEN 'invalid_amount'
           WHEN COALESCE(payment_method,'') = '' THEN 'missing_payment_method'
           WHEN order_date IS NULL OR CAST(order_date AS STRING) <> iso_date THEN 'invalid_date'
       END AS reject_reason
FROM typed;

-- 2. 拒绝原因分布（期望 0 行，有脏数据时能一眼看到是哪类）
SELECT reject_reason, COUNT(*) AS n
FROM v_orders_checked
WHERE reject_reason IS NOT NULL
GROUP BY reject_reason;

-- 3. 基线断言：有效记录里一张小票只有一行
SELECT ASSERT_TRUE(COUNT(*) > 0 AND COUNT(*) = COUNT(DISTINCT invoice_no))
FROM v_orders_checked
WHERE reject_reason IS NULL;

-- 4. 建 ORC 表
CREATE TABLE IF NOT EXISTS dwd_orders (
    invoice_no STRING, customer_id STRING, gender STRING, age INT,
    category STRING, quantity INT, line_amount DECIMAL(18,2),
    payment_method STRING, order_date DATE
) STORED AS ORC;

-- 5. 只写入有效记录
INSERT OVERWRITE TABLE dwd_orders
SELECT invoice_no, customer_id, gender, age, category, quantity, line_amount,
       payment_method, order_date
FROM v_orders_checked
WHERE reject_reason IS NULL;

-- 6. 验收
SELECT COUNT(*) AS row_count, MIN(order_date) AS first_day, MAX(order_date) AS last_day,
       SUM(quantity) AS units, SUM(line_amount) AS amount
FROM dwd_orders;

SELECT * FROM dwd_orders WHERE invoice_no = 'I138884';
