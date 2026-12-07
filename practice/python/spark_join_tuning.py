import argparse
import json
from decimal import Decimal
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from pyspark.sql import SparkSession, functions as F


VARIANTS = {
    "sort_merge": (-1, "SortMergeJoin"),
    "broadcast": (10 * 1024 * 1024, "BroadcastHashJoin"),
}


def join_orders(spark, fact, dimension, variant):
    threshold, _ = VARIANTS[variant]
    spark.conf.set("spark.sql.autoBroadcastJoinThreshold", str(threshold))
    orders = spark.read.orc(fact).select("invoice_no", "category", "quantity", "line_amount")
    categories = spark.read.orc(dimension).select("category", "category_key")
    return orders.join(categories, "category", "left").select(
        "invoice_no", "category", "category_key", "quantity", "line_amount"
    )


def measure(spark, args, variant, group):
    orders = join_orders(spark, args.fact_orc, args.category_orc, variant)
    query = orders.agg(
        F.count("*").alias("rows"),
        F.count("category_key").alias("matched"),
        F.sum("quantity").alias("units"),
        F.sum("line_amount").alias("amount"),
    )
    # Counting matches keeps the dimension side in the query being timed.
    spark.sparkContext.setJobGroup(group, f"JOIN audit: {group}")
    started = perf_counter()
    result = query.collect()[0]
    elapsed = perf_counter() - started
    plan = query._jdf.queryExecution().executedPlan().toString()
    _, expected_operator = VARIANTS[variant]
    if expected_operator not in plan:
        raise RuntimeError(f"{group}: expected {expected_operator}\n{plan}")
    expected = (99457, 99457, 298712, Decimal("68551365.91"))
    if tuple(result) != expected:
        raise RuntimeError(f"{group}: expected {expected}, got {result}")
    print(f"{group}: {elapsed:.3f} s, {expected_operator}, {result.rows} rows", flush=True)
    return {"variant": variant, "group": group, "seconds": elapsed, "plan": plan}


def verify_result_rows(spark, args):
    # Materialize each side under its own threshold before comparing the outputs.
    # Spark SQL reads these settings when planning an action.
    context = spark.sparkContext
    context.setJobGroup("verification", "Verify complete JOIN rows")
    with TemporaryDirectory() as verification:
        root = Path(verification)
        for variant in VARIANTS:
            frame = join_orders(spark, args.fact_orc, args.category_orc, variant)
            frame.write.parquet((root / variant).as_uri())
        left = spark.read.parquet((root / "sort_merge").as_uri())
        right = spark.read.parquet((root / "broadcast").as_uri()).select(*left.columns)
        differences = [left.exceptAll(right).count(), right.exceptAll(left).count()]
    if differences != [0, 0]:
        raise RuntimeError(f"JOIN results differ: {differences}")
    return differences


def shuffle_by_group(event_logs, groups):
    stages_by_group = {group: set() for group in groups}
    successful_tasks = {}
    for log in event_logs.iterdir():
        if not log.is_file() or log.name.startswith("."):
            continue
        with log.open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                if event["Event"] == "SparkListenerJobStart":
                    group = (event.get("Properties") or {}).get("spark.jobGroup.id")
                    if group in stages_by_group:
                        stages_by_group[group].update(event["Stage IDs"])
                elif event["Event"] == "SparkListenerTaskEnd":
                    if event["Task End Reason"]["Reason"] != "Success":
                        continue
                    metrics = event.get("Task Metrics") or {}
                    read = metrics.get("Shuffle Read Metrics") or {}
                    write = metrics.get("Shuffle Write Metrics") or {}
                    key = (event["Stage ID"], event["Stage Attempt ID"], event["Task Info"]["Index"])
                    successful_tasks[key] = (
                        read.get("Local Bytes Read", 0) + read.get("Remote Bytes Read", 0),
                        write.get("Shuffle Bytes Written", 0),
                    )

    results = {}
    for group, stages in stages_by_group.items():
        tasks = [values for key, values in successful_tasks.items() if key[0] in stages]
        if not stages or not tasks:
            raise RuntimeError(f"Missing Spark stage metrics for {group}")
        read, written = (sum(values) for values in zip(*tasks))
        results[group] = {
            "stages": len(stages), "tasks": len(tasks),
            "shuffle_read_bytes": read, "shuffle_write_bytes": written,
        }
    return results


def main():
    parser = argparse.ArgumentParser(description="Compare Spark JOIN plans on the retail warehouse")
    parser.add_argument("fact_orc")
    parser.add_argument("category_orc")
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error("--rounds must be at least 2")

    # Local event logs keep shuffle measurements available after Spark stops.
    with TemporaryDirectory() as events:
        spark = (
            SparkSession.builder.appName("retail-join-tuning")
            .config("spark.sql.adaptive.enabled", "false")
            .config("spark.sql.shuffle.partitions", "8")
            .config("spark.eventLog.enabled", "true")
            .config("spark.eventLog.compress", "false")
            .config("spark.eventLog.rolling.enabled", "false")
            .config("spark.eventLog.dir", Path(events).as_uri())
            .getOrCreate()
        )
        try:
            if spark.sparkContext.master != "local[2]":
                raise RuntimeError("Run with spark-submit --master local[2]")
            spark.sparkContext.setLogLevel("WARN")
            for variant in VARIANTS:
                measure(spark, args, variant, f"warmup-{variant}")
            runs = []
            for round_no in range(1, args.rounds + 1):
                order = list(VARIANTS)
                if round_no % 2 == 0:
                    order.reverse()
                for variant in order:
                    runs.append(measure(spark, args, variant, f"round-{round_no}-{variant}"))
            differences = verify_result_rows(spark, args)
            spark_version = spark.version
        finally:
            spark.stop()
        metrics = shuffle_by_group(Path(events), [run["group"] for run in runs])

    plans = {}
    for run in runs:
        plans.setdefault(run["variant"], run.pop("plan"))
        run.update(metrics[run["group"]])
    result = {
        "spark_version": spark_version,
        "master": "local[2]",
        "shuffle_partitions": 8,
        "aqe": False,
        "fact_orc": args.fact_orc,
        "category_orc": args.category_orc,
        "threshold_bytes": {key: value[0] for key, value in VARIANTS.items()},
        "expected": {"rows": 99457, "matched": 99457, "units": 298712, "amount": "68551365.91"},
        "except_all_counts": differences,
        "plans": plans,
        "runs": runs,
    }
    for variant in VARIANTS:
        values = [run for run in runs if run["variant"] == variant]
        for metric in ("seconds", "shuffle_read_bytes", "shuffle_write_bytes"):
            print(f"{variant} median {metric}: {median(run[metric] for run in values):.3f}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
