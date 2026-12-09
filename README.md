# 电商零售离线数仓

在 WSL2 上用 HDFS、Hive 和 Spark 搭建单机离线数仓。项目以 99,457 条公开零售小票为输入，产出月度销售额、购买客户数和品类排行，通过 Python HTML 报表和 Superset 看板展示。

## 数据链路

```text
零售 CSV → HDFS 原始文件 → Hive ODS 外部表 → DWD 小票明细（ORC）
                                              ├─ DWM 客户日汇总
                                              ├─ DIM 客户和品类维表 → 星型查询
                                              └─ DWS 品类月汇总 → DM 月报和排行
                                                                           └─ HTML 报表 / Superset
```

ODS 按原始字符串读取 CSV。DWD 统一日期、数量和金额类型，校验一张小票一行。DM 的月度件数和金额从 DWS 汇总，订单数和去重客户数从 DWD 按月计算。

Spark 读取同一份 HDFS 原始数据，重做清洗并写入 Parquet，再与 Hive DWD 的 ORC 逐行对账。项目还用小票明细和品类维表比较了 Spark 的排序合并 JOIN 与广播 JOIN，观察执行计划和 Shuffle 的变化。

Hive SQL 和 Python 脚本位于 `practice/`。完整步骤见 [实操手册](完整数仓实操手册.md)。
