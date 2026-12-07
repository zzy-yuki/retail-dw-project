"""Reconcile saved Superset charts against the project's source CSV (WSL)."""
import calendar
import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from publish_review import SLUG, app, db, security_manager, Dashboard, override_user
from superset.charts.schemas import ChartDataQueryContextSchema
from superset.commands.chart.data.get_data_command import ChartDataCommand

source = Path(__file__).resolve().parents[2] / "datasets/customer_shopping_data.csv"
amounts = defaultdict(lambda: defaultdict(Decimal))
buyers = defaultdict(set)
with source.open(encoding="utf-8-sig", newline="") as stream:
    for row in csv.DictReader(stream):
        month = datetime.strptime(row["invoice_date"], "%d/%m/%Y").strftime("%Y-%m")
        amounts[month][row["category"]] += Decimal(row["price"])
        buyers[month].add(row["customer_id"])
months = sorted(m for m in amounts if m < "2023-03")
totals = {m: sum(amounts[m].values()) for m in months}
expected = {
    "月销售额": totals,
    "日均销售额": {m: totals[m] / calendar.monthrange(*map(int, m.split("-")))[1] for m in months},
    "月购买客户数": {m: len(buyers[m]) for m in months},
    "每位购买客户消费": {m: totals[m] / len(buyers[m]) for m in months},
}

with app.test_request_context(), override_user(security_manager.find_user(username="admin")):
    dash = db.session.query(Dashboard).filter_by(slug=SLUG).one()
    positions = json.loads(dash.position_json)
    chart_filter, = json.loads(dash.json_metadata)["native_filter_configuration"]
    assert len(dash.slices) == 6
    assert sum(v.get("type") == "TAB" for v in positions.values() if isinstance(v, dict)) == 2
    default_month, = chart_filter["defaultDataMask"]["filterState"]["value"]
    assert default_month == "2023-02"
    for chart in dash.slices:
        title = chart.slice_name
        filtered = chart.id not in chart_filter["scope"]["excluded"]
        assert filtered == (title in {"品类销售额排行", "品类销售额环比增减"})
        for selected in ([default_month, "2023-01"] if filtered else [None]):
            payload = json.loads(chart.query_context)
            payload["force"] = True
            if selected:
                prev = months[months.index(selected) - 1]
                values = amounts[selected] if title == "品类销售额排行" else {
                    c: a - amounts[prev][c] for c, a in amounts[selected].items()}
                payload["queries"][0]["filters"] = [{"col": "stat_month", "op": "IN", "val": [selected]}]
            else:
                values = expected[title]
            command = ChartDataCommand(ChartDataQueryContextSchema().load(payload))
            command.validate()
            rows = command.run()["queries"][0]["data"]
            assert len(rows) == len(values), (title, len(rows), len(values))
            seen = set()
            for row in rows:
                if selected:
                    key = row["category"]
                else:
                    date = row["month_start"]
                    key = (datetime.fromtimestamp(date / 1000, tz=timezone.utc).strftime("%Y-%m")
                           if isinstance(date, (int, float)) else str(date)[:7])
                assert abs(Decimal(str(row[title])) - values[key]) < Decimal("0.005"), (title, row, key)
                seen.add(key)
            assert seen == set(values)
            print(f"PASS {title} {selected or '全历史'} {len(rows)}", flush=True)
