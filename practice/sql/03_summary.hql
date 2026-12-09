-- 切到练习库；-f 执行时初始库是 default，这句不能省
USE retail_lab;

-- ========== 第一张：DWM 用户日汇总 ==========
-- 粒度：一个客户 × 一天 一行
-- 主键候选：customer_id + order_date
-- 用途：支撑用户维度分析（人均、复购、活跃）
CREATE TABLE IF NOT EXISTS dwm_customer_day (
    customer_id   STRING,          -- 客户编号，来自 DWD
    order_date    DATE,            -- 下单日期，DWD 已转成 DATE
    order_count   BIGINT,          -- 当天该客户下了几张小票
    total_qty     BIGINT,          -- 当天该客户买了多少件
    total_amount  DECIMAL(28,2)    -- 当天该客户花了多少钱；用 28 位防累加溢出
) STORED AS ORC;

-- 从 DWD 明细聚合，不是从 ODS
INSERT OVERWRITE TABLE dwm_customer_day
SELECT customer_id,
       order_date,
       COUNT(DISTINCT invoice_no),   -- 去重计数：同一天同一客户可能有多张小票，不能直接 COUNT(*)
       SUM(quantity),                -- 件数可直接累加
       SUM(line_amount)              -- 金额用 DECIMAL 累加，不用 DOUBLE
FROM dwd_orders
GROUP BY customer_id, order_date;    -- 分组字段就是这张表的粒度


-- ========== 第二张：DWS 品类月汇总 ==========
-- 粒度：一个月 × 一个品类 一行
-- 主键候选：stat_month + category
-- 用途：支撑品类和月度趋势报表，DM 层直接取这张
CREATE TABLE IF NOT EXISTS dws_category_month (
    stat_month    STRING,          -- 月份，格式 'yyyy-MM'（文本，便于排序和展示）
    category      STRING,          -- 品类
    order_count   BIGINT,          -- 该月该品类的订单数
    total_qty     BIGINT,          -- 件数
    total_amount  DECIMAL(28,2)    -- 金额
) STORED AS ORC;

INSERT OVERWRITE TABLE dws_category_month
SELECT SUBSTR(CAST(order_date AS STRING), 1, 7),   -- 从 'yyyy-MM-dd' 截前 7 位得到 'yyyy-MM'
       category,
       COUNT(DISTINCT invoice_no),                  -- 同样按小票去重
       SUM(quantity),
       SUM(line_amount)
FROM dwd_orders
GROUP BY SUBSTR(CAST(order_date AS STRING), 1, 7),  -- 分组表达式必须和 SELECT 里完全一致
         category;

-- ========== 验收：两张表都要和 DWD 对得上 ==========
-- 期望 DWM：n=99,457  qty=298,712  amount=68,551,365.91
SELECT COUNT(*) AS dwm_n, SUM(total_qty) AS qty, SUM(total_amount) AS amount
FROM dwm_customer_day;

-- 期望 DWS：n=216      qty=298,712  amount=68,551,365.91
SELECT COUNT(*) AS dws_n, SUM(total_qty) AS qty, SUM(total_amount) AS amount
FROM dws_category_month;