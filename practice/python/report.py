import getpass
import sys
from contextlib import closing
from pathlib import Path

from pyecharts import options as opts
from pyecharts.charts import Bar, Line, Page
from pyhive import hive

# 消除重复
def fetch(cursor, sql):
    cursor.execute(sql)
    return cursor.fetchall()


def main(destination: Path):
    # 建立连接（`closing` 包住）
    with closing(hive.Connection(
        host="127.0.0.1", port=10010, username=getpass.getuser(), database="retail_lab"
    )) as connection, closing(connection.cursor()) as cursor:
        #查两张表
        monthly = fetch(cursor, """
            SELECT stat_month, total_amount
            FROM dm_monthly_sales ORDER BY stat_month
        """)
        categories = fetch(cursor, """
            SELECT category, total_amount
            FROM dm_category_rank ORDER BY sales_rank, category
        """)
    #`with` 块结束时连接就关了，**画图阶段不占 HS2 会话**

    ## 画图
    # `Line` 折线图：X 轴取 `month`（`'2021-01'` 这种字符串，字典序即时间序），Y 轴取 `float(amount)`
    trend = (
        Line()
        .add_xaxis([month for month, _ in monthly])
        .add_yaxis("销售额", [float(amount) for _, amount in monthly],
                   label_opts=opts.LabelOpts(is_show=False))
        .set_global_opts(title_opts=opts.TitleOpts(
            title="月度销售额", subtitle="历史快照末月覆盖至 2023-03-08"
        ))
    )
    #`Bar` 条形图，`reversal_axis()` 转成横向
    ranking = (
        Bar()
        .add_xaxis([category for category, _ in reversed(categories)])
        .add_yaxis("销售额", [float(amount) for _, amount in reversed(categories)])
        .reversal_axis()
        .set_global_opts(title_opts=opts.TitleOpts(title="品类销售额"))
    )

    page = Page(layout=Page.SimplePageLayout).add(trend, ranking)#两张图排在同一个 HTML
    destination.parent.mkdir(parents=True, exist_ok=True)#输出目录不存在就建
    #先写临时文件再原子替换：浏览器正在读旧文件时，不会读到写了一半的内容；失败时也不会留下一个残缺的 HTML 覆盖掉上一版好文件
    temporary = destination.with_suffix(".tmp.html")
    page.render(str(temporary)) 
    temporary.replace(destination)

    #验收输出：`27 months | 8 categories`
    print(f"{destination} | {len(monthly)} months | {len(categories)} categories")


if __name__ == "__main__":
    main(Path(sys.argv[1]))