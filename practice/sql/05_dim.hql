USE retail_lab;

-- 同一客户的性别和年龄应在所有订单中一致；存在冲突时断言失败。
WITH conflicts AS (
    SELECT customer_id
    FROM dwd_orders
    GROUP BY customer_id
    HAVING MIN(gender) <> MAX(gender) OR MIN(age) <> MAX(age)
)
SELECT ASSERT_TRUE(COUNT(*) = 0) FROM conflicts;

-- 品类维表每个品类一行。代理键按品类排序生成，品类集合变化时编号可能改变。
CREATE TABLE IF NOT EXISTS dim_category (category_key INT, category STRING) STORED AS ORC;
INSERT OVERWRITE TABLE dim_category
SELECT ROW_NUMBER() OVER (ORDER BY category), category
FROM (SELECT DISTINCT category FROM dwd_orders) categories;

-- 客户维表每个 customer_id 一行，保留性别、年龄及派生的年龄段。
CREATE TABLE IF NOT EXISTS dim_customer (
    customer_id STRING, gender STRING, age INT, age_group STRING
) STORED AS ORC;

-- 属性通过一致性校验后，用 MAX 取出每个客户对应的唯一属性值。
WITH attrs AS (
    SELECT customer_id, MAX(gender) AS gender, MAX(age) AS age
    FROM dwd_orders GROUP BY customer_id
)
INSERT OVERWRITE TABLE dim_customer
SELECT customer_id, gender, age,
       -- DWD 已校验年龄下限为 18 岁，这里按年龄上界分段。
       CASE WHEN age < 30 THEN '18-29'
            WHEN age < 40 THEN '30-39'
            WHEN age < 50 THEN '40-49'
            ELSE '50+' END AS age_group
FROM attrs;

-- 为订单明细补充品类键和客户年龄段。LEFT JOIN 保留维表匹配失败的订单。
CREATE OR REPLACE VIEW v_order_star AS
SELECT f.invoice_no, f.order_date, c.category_key, c.category,
       u.customer_id, u.age_group, f.quantity, f.line_amount
FROM dwd_orders f
LEFT JOIN dim_category c ON f.category = c.category
LEFT JOIN dim_customer u ON f.customer_id = u.customer_id;

-- 验收时检查行数、去重小票数、维表未匹配行数和金额合计。
SELECT COUNT(*) AS n, COUNT(DISTINCT invoice_no) AS orders,
       SUM(CASE WHEN age_group IS NULL OR category_key IS NULL THEN 1 ELSE 0 END) AS unmatched,
       SUM(line_amount) AS amount
FROM v_order_star;

-- 按年龄段统计去重客户数和消费金额，并按金额降序排列。
SELECT age_group, COUNT(DISTINCT customer_id) AS customers, SUM(line_amount) AS amount
FROM v_order_star
GROUP BY age_group
ORDER BY amount DESC;
