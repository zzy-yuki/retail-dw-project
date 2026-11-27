#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOME/retail-hive-lab/env.sh"
stamp="$(date +%Y%m%d_%H%M%S)_$$"
mkdir -p "$LAB/logs"
exec >>"$LAB/logs/run-$stamp.log" 2>&1
trap 'code=$?; printf "exit=%s %s\n" "$code" "$(date -Is)"' EXIT
trap 'printf "failed: %s\n" "$BASH_COMMAND"' ERR
printf 'start %s\n' "$(date -Is)"

exec 9>"$LAB/run.lock"
flock -n 9

hdfs dfs -test -s /retail_lab/raw/orders/customer_shopping_data.csv
hive_sql() {
  beeline -u "$RETAIL_HIVE_JDBC" -n "$USER" --force=false "$@"
}
hive_sql -e 'SELECT 1;'
for stage in 01_ods 02_dwd 03_summary 04_dm 05_dim 06_check; do
  printf 'running %s\n' "$stage"
  hive_sql -f "$PROJECT/practice/sql/$stage.hql"
done
"$LAB/report-env/bin/python" "$PROJECT/practice/python/report.py" \
  "$PROJECT/practice/reports/sales-$stamp.html"