USE retail_lab;

-- 断言一：六张表（明细 + 两级汇总 + 三份报表）金额必须完全相同
WITH totals AS (
    SELECT SUM(line_amount)  AS amount FROM dwd_orders
    UNION ALL SELECT SUM(total_amount) FROM dwm_customer_day
    UNION ALL SELECT SUM(total_amount) FROM dws_category_month
    UNION ALL SELECT SUM(total_amount) FROM dm_monthly_sales
    UNION ALL SELECT SUM(total_amount) FROM dm_category_month_rank
    UNION ALL SELECT SUM(total_amount) FROM dm_category_rank
)
SELECT ASSERT_TRUE(COUNT(amount) = 6 AND MIN(amount) = MAX(amount) AND MIN(amount) > 0)
FROM totals;

-- 断言二：DWD 的固定基线（换数据源时要同步改）
SELECT ASSERT_TRUE(
    COUNT(*) = 99457 AND COUNT(DISTINCT invoice_no) = 99457
    AND SUM(quantity) = 298712 AND SUM(line_amount) = 68551365.91
)
FROM dwd_orders;
