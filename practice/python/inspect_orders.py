import csv
from pathlib import Path

with Path("datasets/customer_shopping_data.csv").open(
    encoding="utf-8-sig", newline=""
) as stream:
    orders = list(csv.DictReader(stream))

print(len(orders)) # 行数
print(len({row["invoice_no"] for row in orders}))
print(orders[0])

cols = list(orders[0].keys())
print('列数:', len(cols))
print('列名:', cols)
print('列数不一致的行:', sum(1 for r in orders if None in r))

# 日期和金额的检查
# from collections import Counter

# def to_date(s):
#     d, m, y = map(int, s.split("/"))
#     return f"{y:04d}-{m:02d}-{d:02d}"

# print("日期范围:", min(to_date(r["invoice_date"]) for r in orders),
#                  max(to_date(r["invoice_date"]) for r in orders))
# print("总件数:", sum(int(r["quantity"]) for r in orders))
# print("总金额:", round(sum(float(r["price"]) for r in orders), 2))
# print("品类:", len({r["category"] for r in orders}))
