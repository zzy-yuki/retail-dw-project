-- 切库；-f 执行时初始库是 default
USE retail_lab;

-- ========== 1. DM 月报：一个月一行 ==========
-- 粒度：一个月 一行；主键：stat_month
CREATE TABLE IF NOT EXISTS dm_monthly_sales (
    stat_month     STRING,          -- 'yyyy-MM'，展示和关联用
    month_start    DATE,            -- 该月 1 号，给图表当时间轴（DATE 才能做时间序列）
    order_count    BIGINT,          -- 当月小票数
    customer_count BIGINT,          -- 当月去重客户数
    total_qty      BIGINT,          -- 件数
    total_amount   DECIMAL(28,2)    -- 金额
) STORED AS ORC;

-- 两个来源：件数/金额复用 DWS，订单数/去重客户数回 DWD
WITH totals AS (
    SELECT stat_month,
           SUM(total_qty)    AS total_qty,
           SUM(total_amount) AS total_amount
    FROM dws_category_month          -- 月 × 品类粒度，按月份上卷求和即可
    GROUP BY stat_month
), counts AS (
    SELECT SUBSTR(CAST(order_date AS STRING), 1, 7) AS stat_month,
           COUNT(*)                  AS order_count,      -- DWD 已断言一票一行，所以数行即数票
           COUNT(DISTINCT customer_id) AS customer_count  -- 必须回明细去重，不能拿 DWS 的客户数相加
    FROM dwd_orders
    GROUP BY SUBSTR(CAST(order_date AS STRING), 1, 7)
)
INSERT OVERWRITE TABLE dm_monthly_sales
SELECT t.stat_month,
       CAST(CONCAT(t.stat_month, '-01') AS DATE),   -- '2021-01' → DATE 2021-01-01
       c.order_count,
       c.customer_count,
       t.total_qty,
       t.total_amount
FROM totals t
JOIN counts c ON t.stat_month = c.stat_month;       -- 内连接：两边月份集合应当完全一致，缺一边就是数据有问题

-- ========== 2. DM 月内品类排行 ==========
-- 粒度：一个月 × 一个品类 一行，带该月排名
CREATE TABLE IF NOT EXISTS dm_category_month_rank (
    stat_month   STRING,
    category     STRING,
    sales_rank   INT,               -- 月内排名，1 为该月销售额最高
    total_amount DECIMAL(28,2)
) STORED AS ORC;

INSERT OVERWRITE TABLE dm_category_month_rank
SELECT stat_month,
       category,
       RANK() OVER (PARTITION BY stat_month ORDER BY total_amount DESC),  -- 每月独立排名，金额相同并列
       total_amount
FROM dws_category_month;            -- DWS 已经是「月 × 品类」，直接排名即可，不用再聚合

-- ========== 3. DM 全期品类排行 ==========
-- 粒度：一个品类 一行，跨全部月份的总排名
CREATE TABLE IF NOT EXISTS dm_category_rank (
    category     STRING,
    sales_rank   INT,
    total_amount DECIMAL(28,2)
) STORED AS ORC;

-- 先把月份维度抹掉，得到每个品类的全期总额
WITH category_totals AS (
    SELECT category, SUM(total_amount) AS total_amount
    FROM dws_category_month
    GROUP BY category
)
INSERT OVERWRITE TABLE dm_category_rank
SELECT category,
       RANK() OVER (ORDER BY total_amount DESC),   -- 不分区，全表统一排名
       total_amount
FROM category_totals;

-- ========== 验收 ==========
-- 期望 2021-01：order_count=3835  customer_count=3835  total_qty=11483  total_amount=2656422.78
SELECT * FROM dm_monthly_sales WHERE stat_month = '2021-01';

-- 期望 8 行，前三 Clothing / Shoes / Technology
SELECT * FROM dm_category_rank ORDER BY sales_rank, category;
