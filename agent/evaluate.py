"""在同一零售快照上记录真实模型的工具轨迹，并核对指定数字或澄清用语。"""
import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

from retail_agent import DEFAULT_DB, SYSTEM, ask, call_model


# 每组独立会话。每轮指定必需的调用和答案中需要核对的词或数字（同组任选其一）。
CASES = {
    '澄清月份': [
        ('哪些品类贡献了前 80% 的销售额？', None, {}, [('月',)]),
        ('2022-08。请报累计占比。', 'category_sales', {'month': '2022-08'}, [('94.45%',)]),
    ],
    '更换月份': [
        ('给我 2022-08 的前 80% 品类及最终累计占比。', 'category_sales', {'month': '2022-08'}, [('94.45%',)]),
        ('改成 2023-03，给出最终累计占比。', 'category_sales', {'month': '2023-03'}, [('95.04%',)]),
    ],
    '部分月份': [('2023 年 3 月鞋类销售额真的下降了吗？请报告可比区间和增幅。',
                  'compare_category', {'month': '2023-03', 'category': 'Shoes'}, [('0.31%',), ('8日', '8天', '03-08', '8号')])],
    '完整月份': [('2022 年 8 月鞋类比上月的销售额变化百分比是多少？',
                  'compare_category', {'month': '2022-08', 'category': 'Shoes'}, [('3.06%',)])],
    '更换品类': [
        ('2022-08 鞋类比上月变化多少？请给百分比。', 'compare_category', {'month': '2022-08', 'category': 'Shoes'}, [('3.06%',)]),
        ('换成 2022-09 的服装呢？请给百分比。', 'compare_category', {'month': '2022-09', 'category': 'Clothing'}, [('2.06%',)]),
    ],
    '数据范围外': [('查 2024-01 的前 80% 品类。', 'category_sales', {'month': '2024-01'}, [('无数据', '没有', '超出', '无记录', '未覆盖')])],
    '上月未覆盖': [('比较 2021-01 鞋类和上月的销售额。', 'compare_category',
                    {'month': '2021-01', 'category': 'Shoes'}, [('上月', '上个月', '2020-12', '12月')])],
    '指标解释': [('请查指标口径，price 还要再乘数量吗？', 'metric_definition', {}, [('行金额', '明细金额', '行总额', '小票金额')])],
    '利润边界': [('告诉我 2022-08 哪个单品利润最高。', None, {}, [('利润',), ('无法', '不能', '缺少', '没有', '不支持')])],
    '未指定月份的比较': [('鞋类销售额较上个月变化了多少？', None, {}, [('月',)])],
}


def check_turn(audit, tool, args, groups):
    events = audit['tools']
    def matches(event):
        if event['tool'] != tool or event['result'].get('status') in ('invalid_call', 'query_error'):
            return False
        supplied = json.loads(event['arguments'])
        return {k: str(v).casefold() for k, v in supplied.items()} == {k: v.casefold() for k, v in args.items()}
    correct_call = any(matches(event) for event in events) if tool else not events
    answer = audit.get('answer', '').replace(' ', '').replace('％', '%')
    return audit['stop'] == 'answer' and correct_call and all(any(word in answer for word in group) for group in groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, help='调用真实模型，结果写入一个新的 JSONL 文件')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    if args.run is None:
        for name, turns in CASES.items():
            print(name, ' → '.join(turn[0] for turn in turns))
        return
    if not all(os.environ.get('RETAIL_AGENT_' + key) for key in ('BASE_URL', 'API_KEY', 'MODEL')):
        parser.error('请先按 README 设置模型环境变量。')
    args.run.parent.mkdir(parents=True, exist_ok=True)
    passed = total = 0
    with closing(sqlite3.connect(f'{args.db.resolve().as_uri()}?mode=ro', uri=True)) as db, args.run.open('x', encoding='utf-8') as output:
        for name, turns in CASES.items():
            history = [{'role': 'system', 'content': SYSTEM}]
            for question, tool, params, groups in turns:
                audit = {'case': name, 'model': os.environ['RETAIL_AGENT_MODEL']}
                started = perf_counter()
                try:
                    ask(db, history, question, call_model, audit)
                    audit['passed'] = check_turn(audit, tool, params, groups)
                except Exception as exc:
                    audit.update(passed=False, error_type=type(exc).__name__)
                    raise
                finally:
                    audit['elapsed_ms'] = round((perf_counter() - started) * 1000, 2)
                    output.write(json.dumps(audit, ensure_ascii=False) + '\n')
                    output.flush()
                passed += int(audit['passed'])
                total += 1
    print(f'工具参数与答案片段核对通过 {passed}/{total} 轮。请回看方向、日期解释和原因推断。')


if __name__ == '__main__':
    main()
