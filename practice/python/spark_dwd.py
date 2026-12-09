import sys

from pyspark.sql import SparkSession, functions as F

spark = SparkSession.builder.appName("retail-dwd-check").getOrCreate()
spark.sparkContext.setLogLevel("WARN")
# 让无效转换返回 NULL，再由后面的清洗条件过滤，并使用严格的日期解析。
spark.conf.set("spark.sql.ansi.enabled", "false")
spark.conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")

# 从 HDFS 读取带表头的 CSV，遇到无法解析的记录时终止读取。
raw = spark.read.option("header", True).option("mode", "FAILFAST").csv(
    "hdfs:///retail_lab/raw/orders/customer_shopping_data.csv"
)
clean = raw.select(*(F.trim(F.col(name)).alias(name) for name in raw.columns))
# 先将日/月/年补零并重排为 yyyy-MM-dd，再转为日期类型。
parts = F.split(F.col("invoice_date"), "/")
iso_date = F.when(
    F.col("invoice_date").rlike(r"^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$"),
    F.concat_ws("-", parts.getItem(2), F.lpad(parts.getItem(1), 2, "0"),
                F.lpad(parts.getItem(0), 2, "0")),
)
# 年龄和数量只接受纯数字字符串，源字段 price 直接作为明细金额。
typed = clean.select(
    "invoice_no", "customer_id", "gender",
    F.when(F.col("age").rlike(r"^[0-9]+$"), F.col("age").cast("int")).alias("age"),
    "category",
    F.when(F.col("quantity").rlike(r"^[0-9]+$"),
           F.col("quantity").cast("int")).alias("quantity"),
    F.col("price").cast("decimal(18,2)").alias("line_amount"),
    "payment_method",
    F.to_date(iso_date, "yyyy-MM-dd").alias("order_date"),
)
# 只保留年龄在 18 至 120 岁、数量和金额为正、日期有效且必填字段有值的订单。
required = ("invoice_no", "customer_id", "gender", "category", "payment_method")
valid = typed.where(
    F.col("age").between(18, 120)
    & (F.col("quantity") > 0)
    & (F.col("line_amount") > 0)
    & F.col("order_date").isNotNull()
)
for field in required:
    valid = valid.where(F.col(field) != "")

# 第一个参数是 Hive DWD 的 ORC 路径，第二个是本实验的 Parquet 输出路径。
valid.write.mode("overwrite").parquet(sys.argv[2])
# exceptAll 按列的位置比较，读取后用相同的列顺序对齐两边。
spark_rows = spark.read.parquet(sys.argv[2]).select(*valid.columns)
hive_rows = spark.read.orc(sys.argv[1]).select(*valid.columns)
spark_rows.agg(
    F.count("*").alias("row_count"),
    F.sum("quantity").alias("total_qty"),
    F.sum("line_amount").alias("total_amount"),
).show()
# 双向求差都为空，才说明两边每行的内容和出现次数都一致。
assert spark_rows.exceptAll(hive_rows).count() == 0, "Spark 多出或修改了记录"
assert hive_rows.exceptAll(spark_rows).count() == 0, "Spark 丢失或修改了记录"
spark.stop()
