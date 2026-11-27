import sys

from pyspark.sql import SparkSession, functions as F

spark = SparkSession.builder.appName("retail-dwd-check").getOrCreate()
spark.sparkContext.setLogLevel("WARN")        #减少日志输出
spark.conf.set("spark.sql.ansi.enabled", "false")
spark.conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")

raw = spark.read.option("header", True).option("mode", "FAILFAST").csv(
    "hdfs:///retail_lab/raw/orders/customer_shopping_data.csv"
)
clean = raw.select(*(F.trim(F.col(name)).alias(name) for name in raw.columns))
parts = F.split(F.col("invoice_date"), "/")
iso_date = F.when(
    F.col("invoice_date").rlike(r"^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$"),
    F.concat_ws("-", parts.getItem(2), F.lpad(parts.getItem(1), 2, "0"),
                F.lpad(parts.getItem(0), 2, "0")),
)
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
required = ("invoice_no", "customer_id", "gender", "category", "payment_method")
valid = typed.where(
    F.col("age").between(18, 120)
    & (F.col("quantity") > 0)
    & (F.col("line_amount") > 0)
    & F.col("order_date").isNotNull()
)
for field in required:
    valid = valid.where(F.col(field) != "")

# sys.argv[2] 是本实验专用的 Spark Parquet 路径。
valid.write.mode("overwrite").parquet(sys.argv[2])
spark_rows = spark.read.parquet(sys.argv[2]).select(*valid.columns)
hive_rows = spark.read.orc(sys.argv[1]).select(*valid.columns)
spark_rows.agg(
    F.count("*").alias("row_count"),
    F.sum("quantity").alias("total_qty"),
    F.sum("line_amount").alias("total_amount"),
).show()
assert spark_rows.exceptAll(hive_rows).count() == 0, "Spark 多出或修改了记录"
assert hive_rows.exceptAll(spark_rows).count() == 0, "Spark 丢失或修改了记录"
spark.stop()