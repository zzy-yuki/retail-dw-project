"""从这里开始。完成第一关时，让程序打印 2022-08 的各品类销售额。"""
import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / 'output' / 'orders.sqlite3'


def main():
    with closing(sqlite3.connect(f'{DB.as_uri()}?mode=ro', uri=True)) as db:
        columns = db.execute('PRAGMA table_info(dws_category_month)').fetchall()
        print('月度品类表字段：', [column[1] for column in columns])
        # 在这里写第一条查询，用 ? 绑定月份，运行后与 README 的验收值核对。


if __name__ == '__main__':
    main()
