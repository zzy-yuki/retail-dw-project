import argparse
import csv
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV = PROJECT_ROOT / 'datasets' / 'customer_shopping_data.csv'
RETAIL_COLUMNS = ('invoice_no', 'customer_id', 'category', 'quantity', 'price', 'invoice_date')
SAMPLE_COLUMNS = ('order_id', 'product', 'amount', 'price', 'date')
STAGES = ('ods', 'dwd', 'dwm', 'dws', 'dm')
MODELS = (
    'ods_orders', 'dwd_orders', 'dwm_customer_day', 'dws_category_month',
    'dm_monthly_sales', 'dm_category_rank',
)


def cents(value):
    try:
        number = Decimal(value) * 100
        if number.is_finite() and abs(number) < 10**12:
            return int(number.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError):
        pass
    return None


def iso_date(value, primary_format):
    for pattern in (primary_format, '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except (ValueError, TypeError):
            continue
    return None


def source_rows(csv_path):
    with csv_path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        sample = set(SAMPLE_COLUMNS).issubset(header)
        columns = SAMPLE_COLUMNS if sample else RETAIL_COLUMNS
        if not set(columns).issubset(header):
            raise ValueError(f'CSV 表头缺少字段，应含有 {columns}')
        indexes = [header.index(column) for column in columns]
        rows = []
        for row in reader:
            if not row:
                continue
            if len(row) < len(header) or any(row[len(header):]):
                raise ValueError(f'CSV 第 {reader.line_num} 行列数异常，请检查源文件')
            values = [row[index] for index in indexes]
            if sample:
                values.insert(1, None)
            rows.append((reader.line_num, *values))
        return sample, rows


def export_csv(db, path, query):
    cursor = db.execute(query)
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(column[0] for column in cursor.description)
        writer.writerows(cursor)


def main():
    parser = argparse.ArgumentParser(description='运行订单数仓练习并导出报表 CSV')
    parser.add_argument('csv_file', nargs='?', type=Path, default=DEFAULT_CSV, help='输入 CSV，默认使用 datasets 中的 9 列电商数据')
    parser.add_argument('--through', choices=STAGES, default='dm', help='运行至指定层')
    parser.add_argument('--output', type=Path, default=PROJECT_ROOT / 'output', help='数据库和报表输出目录')
    args = parser.parse_args()

    sample, rows = source_rows(args.csv_file)
    args.output.mkdir(parents=True, exist_ok=True)
    db_path = args.output / 'orders.sqlite3'
    sql = (PROJECT_ROOT / 'sql' / 'order_dw.sql').read_text(encoding='utf-8')
    sections = re.split(r'^-- stage: (\w+)\s*\n', sql, flags=re.MULTILINE)[1:]

    with closing(sqlite3.connect(db_path)) as db:
        primary_format = '%Y-%m-%d' if sample else '%d/%m/%Y'
        db.create_function('iso_date', 1, lambda value: iso_date(value, primary_format), deterministic=True)
        db.create_function('cents', 1, cents, deterministic=True)
        db.create_function('price_is_unit', 0, lambda: int(sample), deterministic=True)

        with db:
            db.execute('BEGIN IMMEDIATE')
            for table in reversed(MODELS):
                db.execute(f'DROP TABLE IF EXISTS {table}')
            db.execute('''
                CREATE TABLE ods_orders (
                    source_row INTEGER PRIMARY KEY, invoice_no TEXT, customer_id TEXT,
                    category TEXT, quantity TEXT, price TEXT, invoice_date TEXT
                )
            ''')
            db.executemany('INSERT INTO ods_orders VALUES (?, ?, ?, ?, ?, ?, ?)', rows)
            for stage, statements in zip(sections[::2], sections[1::2]):
                if STAGES.index(stage) > STAGES.index(args.through):
                    break
                for statement in statements.split(';'):
                    if statement.strip():
                        db.execute(statement)

        print(f'数据库 {db_path} | 已构建到 {args.through.upper()}')
        for (table,) in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table' ORDER BY rowid"):
            count, = db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()
            print(f'{table}: {count:,} 行')

        if args.through == 'dm':
            export_csv(db, args.output / 'monthly_sales.csv', '''
                SELECT month, order_count, customer_count, quantity,
                       printf('%.2f', amount_cents / 100.0) AS sales_amount
                FROM dm_monthly_sales ORDER BY month
            ''')
            export_csv(db, args.output / 'category_rank.csv', '''
                SELECT sales_rank, category, printf('%.2f', amount_cents / 100.0) AS sales_amount
                FROM dm_category_rank ORDER BY sales_rank, category
            ''')


if __name__ == '__main__':
    main()
