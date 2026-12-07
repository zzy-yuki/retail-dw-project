USE retail_lab;

-- 快照含 27 个月 × 8 品类。仅取完整月份；首月没有环比基准。
CREATE OR REPLACE VIEW vw_category_month_change AS
SELECT stat_month, category, sales_rank, total_amount, previous_amount,
       total_amount - previous_amount AS amount_delta
FROM (
    SELECT stat_month, category, sales_rank, total_amount,
           CASE WHEN LAG(stat_month) OVER (PARTITION BY category ORDER BY stat_month)
                      = SUBSTR(ADD_MONTHS(CONCAT(stat_month, '-01'), -1), 1, 7)
                THEN LAG(total_amount) OVER (PARTITION BY category ORDER BY stat_month)
           END AS previous_amount
    FROM dm_category_month_rank
    WHERE stat_month < '2023-03'
) compared;
