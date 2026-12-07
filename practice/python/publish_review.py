"""Publish the retail monthly review to the project's local Superset 6 instance."""
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZipFile, ZIP_DEFLATED

lab = Path.home() / "retail-hive-lab"
os.environ.setdefault("SUPERSET_HOME", str(lab / "superset"))
if "SUPERSET_SECRET_KEY" not in os.environ:
    os.environ["SUPERSET_SECRET_KEY"] = (lab / "superset/secret-key").read_text().strip()

from superset.app import create_app
app = create_app()
from superset.commands.dashboard.export import ExportDashboardsCommand, get_default_position
from superset.connectors.sqla.models import SqlaTable
from superset.extensions import db, security_manager
from superset.models.core import Database
from superset.models.dashboard import Dashboard
from superset.models.slice import Slice
from superset.utils.core import override_user

SLUG = "retail-monthly-review"
TITLE = "电商月度销售复盘"
PACKAGE = Path(__file__).resolve().parents[1] / "retail-monthly-review.zip"
CHARTS = [
    ("sales", "月销售额", "SUM(total_amount)", "sales"),
    ("daily", "日均销售额", "SUM(total_amount) / MAX(DAY(LAST_DAY(month_start)))", "sales"),
    ("rank", "品类销售额排行", "SUM(total_amount)", "category"),
    ("delta", "品类销售额环比增减", "SUM(amount_delta)", "category"),
    ("buyers", "月购买客户数", "SUM(customer_count)", "sales"),
    ("spend", "每位购买客户消费", "SUM(total_amount) / SUM(customer_count)", "sales"),
]


def owned(model, key):
    uid = uuid5(NAMESPACE_URL, f"urn:retail-dw:{SLUG}:{key}")
    item = db.session.query(model).filter_by(uuid=uid).one_or_none()
    if item is None:
        item = model(uuid=uid)
        db.session.add(item)
    return item


def make_chart(spec, dataset, owner):
    key, title, expression, source = spec
    category = source == "category"
    axis = "category" if category else "month_start"
    viz = "echarts_timeseries_bar" if category else "echarts_timeseries_line"
    metric = dict(expressionType="SQL", sqlExpression=expression, label=title,
                  hasCustomLabel=True, optionName="metric_" + key)
    where = "" if category else "stat_month < '2023-03'"
    form = dict(datasource=f"{dataset.id}__table", viz_type=viz, x_axis=axis,
                metrics=[metric], groupby=[], row_limit=100, show_legend=False,
                rich_tooltip=True, color_scheme="supersetColors", y_axis_format=",.0f",
                truncateXAxis=False, truncateYAxis=False, annotation_layers=[],
                adhoc_filters=[dict(expressionType="SQL", clause="WHERE",
                                    sqlExpression=where)] if where else [])
    if category:
        form.update(xAxisForceCategorical=True, x_axis_sort=title,
                    x_axis_sort_asc=False, orientation="horizontal")
    else:
        form.update(time_grain_sqla="P1M", x_axis_time_format="%Y-%m",
                    x_axis_sort_asc=True, markerSize=4)
    col = dict(columnType="BASE_AXIS", sqlExpression=axis, label=axis,
               expressionType="SQL", isColumnReference=True)
    if not category:
        col["timeGrain"] = "P1M"
    query = dict(columns=[col], metrics=[metric], filters=[], row_limit=100,
                 orderby=[[metric, False]], extras={"where": where},
                 post_processing=[dict(operation="pivot", options={
                     "index": [axis], "columns": [], "aggregates": {title: {"operator": "mean"}},
                     "drop_missing_columns": False}), {"operation": "flatten"}])
    chart = owned(Slice, key)
    chart.slice_name, chart.viz_type = title, viz
    chart.datasource_id, chart.datasource_type = dataset.id, "table"
    chart.owners = [owner]
    db.session.flush()
    form["slice_id"] = chart.id
    chart.params = json.dumps(form, ensure_ascii=False)
    chart.query_context = json.dumps(dict(datasource={"id": dataset.id, "type": "table"},
        queries=[query], form_data=form, result_format="json", result_type="full"))
    return chart


def layout(charts):
    position = get_default_position(TITLE)

    def add(kind, key, parent, **meta):
        node = dict(type=kind, id=key, children=[], meta=meta,
                    parents=[*position[parent].get("parents", []), parent])
        position[parent]["children"].append(key)
        position[key] = node
        return key

    tabs = add("TABS", "TABS-review", "GRID_ID")
    for index, (title, rows) in enumerate([
        ("销售与品类", [charts[:2], charts[2:4]]),
        ("购买客户与消费", [charts[4:]])]):
        tab = add("TAB", f"TAB-{index}", tabs, text=title)
        for i, pair in enumerate(rows):
            row = add("ROW", f"ROW-{index}-{i}", tab, background="BACKGROUND_TRANSPARENT")
            for chart in pair:
                add("CHART", f"CHART-{chart.id}", row, chartId=chart.id, width=6,
                    height=42, sliceName=chart.slice_name, uuid=str(chart.uuid))
    return position


def publish(owner):
    database = db.session.query(Database).filter_by(database_name="retail_lab Hive").one()
    tables = {}
    for source, name in [("sales", "dm_monthly_sales"), ("category", "vw_category_month_change")]:
        table = db.session.query(SqlaTable).filter_by(database_id=database.id,
                    schema="retail_lab", table_name=name).one_or_none()
        if table is None:
            table = SqlaTable(database=database, schema="retail_lab", table_name=name, owners=[owner])
            db.session.add(table)
            table.fetch_metadata()
        tables[source] = table
    db.session.flush()
    charts = [make_chart(spec, tables[spec[3]], owner) for spec in CHARTS]
    dashboard = owned(Dashboard, "dashboard")
    dashboard.dashboard_title, dashboard.slug = TITLE, SLUG
    dashboard.owners, dashboard.slices, dashboard.published = [owner], charts, True
    dashboard.position_json = json.dumps(layout(charts), ensure_ascii=False)
    month = dict(id="NATIVE_FILTER-review-month", name="复盘月份", filterType="filter_select",
        type="NATIVE_FILTER", targets=[{"datasetId": tables["category"].id, "column": {"name": "stat_month"}}],
        controlValues=dict(multiSelect=False, enableEmptyFilter=False, defaultToFirstItem=False),
        defaultDataMask=dict(extraFormData={"filters": [{"col": "stat_month", "op": "IN", "val": ["2023-02"]}]},
                             filterState={"value": ["2023-02"], "label": "2023-02"}),
        cascadeParentIds=[], scope={"rootPath": ["ROOT_ID"], "excluded": [c.id for c in charts if c not in charts[2:4]]},
        chartsInScope=[c.id for c in charts[2:4]], tabsInScope=["TAB-0"])
    dashboard.json_metadata = json.dumps({"native_filter_configuration": [month]}, ensure_ascii=False)
    db.session.commit()
    staging = PACKAGE.with_suffix(".tmp")
    with ZipFile(staging, "w", ZIP_DEFLATED) as archive:
        for name, content in ExportDashboardsCommand([dashboard.id]).run():
            archive.writestr(f"{SLUG}/{name}", content())
    staging.replace(PACKAGE)
    print(f"http://localhost:8089/superset/dashboard/{SLUG}/")


if __name__ == "__main__":
    with app.test_request_context():
        owner = security_manager.find_user(username="admin")
        with override_user(owner):
            publish(owner)
