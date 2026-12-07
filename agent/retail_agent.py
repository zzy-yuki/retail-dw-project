import argparse
import json
import os
import sqlite3
from calendar import monthrange
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import TypedDict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_DB = Path(__file__).resolve().parents[1] / 'output' / 'orders.sqlite3'
MAX_TOOL_ROUNDS = 4
SYSTEM = '''你是商家月度销售分析助手，只根据工具输出回答。
支持按月份查询累计贡献前 80% 销售额的品类，并与上月同品类比较。
用户未明确指定绝对月份时，询问 YYYY-MM；追问中可以沿用用户刚确认的月份。
用户问指标口径时调用 metric_definition。查数据时调用 category_sales。
询问某一品类的销售变化或原因时调用 compare_category，品类使用数据中的英文名（鞋类为 Shoes，服装为 Clothing，科技为 Technology）。
使用工具返回的两个实际日期区间和比较方式。引用销售额、销量、小票数的变化，区分观察结果和原因假设。
区分品类销售额、销售占比和环比。上月无记录时不计算环比；不完整月份明确说明。
用工具给出的金额和占比，不猜测销量变化的原因，不把销售额等同于利润。
无法按周、门店或单品查询。工具返回错误时说明原因，或修正参数后重试。'''

TOOLS = [
    {'type': 'function', 'function': {
        'name': 'metric_definition', 'description': '查看销售额、累计占比及月度对比口径',
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    }},
    {'type': 'function', 'function': {
        'name': 'category_sales', 'description': '查询指定月累计达到 80% 的品类及其上月金额',
        'parameters': {'type': 'object', 'properties': {'month': {
            'type': 'string', 'description': '用户已确认的绝对月份，YYYY-MM',
        }}, 'required': ['month'], 'additionalProperties': False},
    }},
    {'type': 'function', 'function': {
        'name': 'compare_category', 'description': '从小票明细比较一个品类本月与上月的销售额、件数和小票数，自动处理部分月份。',
        'parameters': {'type': 'object', 'properties': {
            'month': {'type': 'string', 'description': 'YYYY-MM'},
            'category': {'type': 'string', 'description': '品类英文名称，如 Shoes'},
        }, 'required': ['month', 'category'], 'additionalProperties': False},
    }},
]

CATEGORY_SQL = '''
WITH ranked AS (
    SELECT category, amount_cents,
           SUM(amount_cents) OVER () AS total_cents,
           SUM(amount_cents) OVER (
               ORDER BY amount_cents DESC, category ROWS UNBOUNDED PRECEDING
           ) AS cumulative_cents
    FROM dws_category_month
    WHERE month = ?
)
SELECT ranked.category, ranked.amount_cents, total_cents, cumulative_cents,
       previous.amount_cents AS previous_cents
FROM ranked
LEFT JOIN dws_category_month AS previous
    ON previous.month = ? AND previous.category = ranked.category
WHERE 5 * (cumulative_cents - ranked.amount_cents) < 4 * total_cents
ORDER BY ranked.amount_cents DESC, ranked.category
'''


def metric_definition():
    return {
        '销售额': '有效小票明细金额之和，单位为土耳其里拉（TRY）。原始 price 已是该行金额。',
        '前80%': '按当月品类销售额降序、品类名升序，包含使累计占比首次达到或超过 80% 的品类。',
        '环比': '比较所选品类与自然上月同品类。上月无记录或任一月只覆盖部分日期时，环比为空。',
        '同天数对比': '任一月份数据只覆盖部分日期时，取两个月共有的日号区间。销售额、件数和去重小票数来自 dwd_orders。',
        '数据来源': '月度排名来自 dws_category_month，品类比较来自 dwd_orders。',
    }


def currency(cents):
    return None if cents is None else f'{Decimal(cents) / 100:.2f}'


def percent(numerator, denominator):
    return f'{Decimal(numerator) * 100 / denominator:.2f}%'


def month_dates(month):
    if not isinstance(month, str):
        raise ValueError('月份必须使用 YYYY-MM 格式。')
    try:
        first_day = date.fromisoformat(f'{month}-01')
        if first_day.isoformat()[:7] != month or first_day.year < 2:
            raise ValueError
    except ValueError:
        raise ValueError('月份必须使用 YYYY-MM 格式，例如 2022-08。') from None

    previous_day = date.fromordinal(first_day.toordinal() - 1)
    return first_day, previous_day.replace(day=1)


def category_sales(db, month):
    _, previous = month_dates(month)
    previous_month = previous.isoformat()[:7]
    db.row_factory = sqlite3.Row
    rows = db.execute(CATEGORY_SQL, (month, previous_month)).fetchall()
    first, last = db.execute('SELECT MIN(order_date), MAX(order_date) FROM dwd_orders').fetchone()
    result = {'month': month, 'previous_month': previous_month, 'source_date_range': [first, last]}
    if not rows:
        return result | {'status': 'no_data', 'categories': []}

    # 日历月是否完整只按样本边界判断，不假定范围内每一天都有交易。
    month_after_last = date.fromordinal(date.fromisoformat(last).toordinal() + 1).isoformat()[:7]
    partial = [candidate for candidate in (previous_month, month) if (
        candidate == first[:7] and first[-2:] != '01'
        or candidate == last[:7] and month_after_last == candidate
    )]
    categories = []
    for row in rows:
        amount = row['amount_cents']
        previous = row['previous_cents']
        change = percent(amount - previous, previous) if previous and not partial else None
        categories.append({
            'category': row['category'], 'sales_try': currency(amount),
            'share': percent(amount, row['total_cents']),
            'cumulative_share': percent(row['cumulative_cents'], row['total_cents']),
            'previous_sales_try': currency(previous),
            'change': change,
        })
    return result | {
        'status': 'ok', 'partial_months': partial, 'total_sales_try': currency(rows[0]['total_cents']),
        'categories': categories,
    }


def compare_category(db, month, category):
    current, previous = month_dates(month)
    if not isinstance(category, str) or not category.strip():
        raise ValueError('请指定品类。')
    name = db.execute('SELECT category FROM dws_category_month WHERE category = ? COLLATE NOCASE LIMIT 1',
                      (category.strip(),)).fetchone()
    if not name:
        return {'status': 'unknown_category', 'available': [
            row[0] for row in db.execute('SELECT DISTINCT category FROM dws_category_month ORDER BY category')
        ]}
    first, last = db.execute('SELECT MIN(order_date), MAX(order_date) FROM dwd_orders').fetchone()
    windows = []
    partial = False
    for start in (current, previous):
        end = start.replace(day=monthrange(start.year, start.month)[1])
        if not first or first > end.isoformat() or last < start.isoformat():
            return {'status': 'no_comparison', 'source_date_range': [first, last], 'month': month}
        lower = max(start, date.fromisoformat(first))
        upper = min(end, date.fromisoformat(last))
        partial |= (lower, upper) != (start, end)
        windows.append((lower, upper))
    if partial:
        low = max(lower.day for lower, _ in windows)
        high = min(upper.day for _, upper in windows)
        if low > high:
            return {'status': 'no_comparison', 'source_date_range': [first, last], 'month': month}
        windows = [(start.replace(day=low), start.replace(day=high)) for start in (current, previous)]
    periods = []
    amounts = []
    for lower, upper in windows:
        cents, units, receipts = db.execute('''
            SELECT COALESCE(SUM(amount_cents), 0), COALESCE(SUM(quantity), 0), COUNT(DISTINCT order_id)
            FROM dwd_orders WHERE category = ? AND order_date BETWEEN ? AND ?
        ''', (name[0], lower.isoformat(), upper.isoformat())).fetchone()
        periods.append({'start': lower.isoformat(), 'end': upper.isoformat(),
                        'sales_try': currency(cents), 'units': units, 'receipts': receipts})
        amounts.append(cents)
    return {'status': 'ok', 'category': name[0], 'basis': 'same_days' if partial else 'full_months',
            'current': periods[0], 'previous': periods[1],
            'sales_change': percent(amounts[0] - amounts[1], amounts[1]) if amounts[1] else None}


def dispatch(db, function):
    try:
        args = json.loads(function.get('arguments', ''))
        if not isinstance(args, dict):
            raise ValueError('工具参数必须是 JSON 对象。')
        if function.get('name') == 'metric_definition' and not args:
            return metric_definition()
        if function.get('name') == 'category_sales' and args.keys() == {'month'}:
            return category_sales(db, args['month'])
        if function.get('name') == 'compare_category' and args.keys() == {'month', 'category'}:
            return compare_category(db, **args)
        raise ValueError('工具未定义，或参数与工具定义不符。')
    except (TypeError, ValueError) as exc:
        return {'status': 'invalid_call', 'error': str(exc)}
    except sqlite3.Error:
        return {'status': 'query_error', 'error': '查数失败，请检查本地数仓数据库。'}


def call_model(messages):
    base = os.environ['RETAIL_AGENT_BASE_URL'].rstrip('/')
    body = json.dumps({'model': os.environ['RETAIL_AGENT_MODEL'], 'messages': messages,
                       'tools': TOOLS, 'tool_choice': 'auto'}, ensure_ascii=False).encode('utf-8')
    request = Request(f'{base}/chat/completions', data=body, headers={
        'Content-Type': 'application/json',
        'Authorization': f"Bearer {os.environ['RETAIL_AGENT_API_KEY']}",
    })
    with urlopen(request, timeout=30) as response:
        message = json.load(response)['choices'][0]['message']
    return {key: message[key] for key in ('role', 'content', 'tool_calls') if key in message}


class TurnState(TypedDict):
    turn: list
    rounds: int


def ask(db, history, question, model, audit=None):
    from langgraph.graph import END, START, StateGraph

    trace = []
    if audit is None:
        audit = {}
    audit.update(question=question, tools=trace, model_ms=[], stop='error')

    def request_model(state):
        started = perf_counter()
        try:
            reply = model(history + state['turn'])
        finally:
            audit['model_ms'].append(round((perf_counter() - started) * 1000, 2))
        return {'turn': [*state['turn'], reply]}

    def route(state):
        calls = state['turn'][-1].get('tool_calls')
        return 'tools' if calls and state['rounds'] < MAX_TOOL_ROUNDS else END

    def run_tools(state):
        turn = state['turn'].copy()
        for call in turn[-1]['tool_calls']:
            function = call['function']
            started = perf_counter()
            result = dispatch(db, function)
            trace.append({'tool': function['name'], 'arguments': function['arguments'], 'result': result,
                          'elapsed_ms': round((perf_counter() - started) * 1000, 2)})
            turn.append({'role': 'tool', 'tool_call_id': call['id'],
                         'content': json.dumps(result, ensure_ascii=False)})
        return {'turn': turn, 'rounds': state['rounds'] + 1}

    graph = StateGraph(TurnState)
    graph.add_node('model', request_model)
    graph.add_node('tools', run_tools)
    graph.add_edge(START, 'model')
    graph.add_conditional_edges('model', route, ['tools', END])
    graph.add_edge('tools', 'model')
    result = graph.compile().invoke({'turn': [{'role': 'user', 'content': question}], 'rounds': 0})
    reply = result['turn'][-1]
    if reply.get('tool_calls'):
        audit['stop'] = 'round_limit'
        answer = '工具调用达到本轮上限，请缩小问题范围后重试。'
    else:
        audit['stop'] = 'answer'
        answer = reply.get('content') or '模型没有返回文字，请换一种问法。'
        history.extend(result['turn'])
    audit['answer'] = answer
    return answer, trace


def main():
    parser = argparse.ArgumentParser(description='零售月度品类分析助手')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    parser.add_argument('--month', help='直接查询工具，不调用模型。格式 YYYY-MM')
    parser.add_argument('--category', help='与 --month 合用，从明细查询品类变化，如 Shoes')
    parser.add_argument('--trace', type=Path, help='将每轮对话和工具耗时追加到 JSONL 文件')
    args = parser.parse_args()
    if args.category and not args.month:
        parser.error('--category 需要同时指定 --month')
    if not args.db.is_file():
        parser.error(f'找不到数仓数据库 {args.db}，请先运行 scripts/order_dw.py。')

    with closing(sqlite3.connect(f'{args.db.resolve().as_uri()}?mode=ro', uri=True)) as db:
        if args.month is not None:
            params = {'month': args.month}
            name = 'category_sales'
            if args.category:
                name = 'compare_category'
                params['category'] = args.category
            result = dispatch(db, {'name': name, 'arguments': json.dumps(params)})
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if result['status'] in {'invalid_call', 'query_error'} else 0

        required = ('RETAIL_AGENT_BASE_URL', 'RETAIL_AGENT_MODEL', 'RETAIL_AGENT_API_KEY')
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            parser.error(f'请先设置 {", ".join(missing)}，或使用 --month 直接查询。')
        history = [{'role': 'system', 'content': SYSTEM}]
        print('输入问题。/reset 清空上下文，/exit 退出。')
        while True:
            try:
                question = input('你 > ').strip()
            except (EOFError, KeyboardInterrupt):
                return 0
            if question == '/exit':
                return 0
            if question == '/reset':
                del history[1:]
                continue
            if not question:
                continue
            audit = {'model': os.environ['RETAIL_AGENT_MODEL']}
            try:
                answer, trace = ask(db, history, question, call_model, audit)
            except HTTPError as exc:
                print(f'模型请求失败（HTTP {exc.code}），请检查模型、地址和密钥。')
                continue
            except (URLError, TimeoutError, KeyError, ValueError, IndexError, TypeError):
                print('模型请求失败或返回格式不兼容，请重试或检查服务配置。')
                continue
            finally:
                if args.trace:
                    args.trace.parent.mkdir(parents=True, exist_ok=True)
                    with args.trace.open('a', encoding='utf-8') as stream:
                        stream.write(json.dumps(audit, ensure_ascii=False) + '\n')
            for event in trace:
                print('[工具]', json.dumps(event, ensure_ascii=False))
            print('助手 >', answer)


if __name__ == '__main__':
    raise SystemExit(main())
