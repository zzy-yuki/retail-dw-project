import json
import sqlite3
import unittest

from retail_agent import MAX_TOOL_ROUNDS, SYSTEM, ask, category_sales, compare_category, dispatch


def tool_reply(name, arguments):
    return {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': 'call_1', 'type': 'function',
         'function': {'name': name, 'arguments': json.dumps(arguments)}},
    ]}


class RetailAgentTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE dwd_orders (order_date TEXT, category TEXT, amount_cents INT, quantity INT, order_id TEXT);
            INSERT INTO dwd_orders VALUES
                ('2022-06-01','A',4000,4,'1'), ('2022-07-02','A',2000,2,'2'),
                ('2022-07-09','A',6000,6,'3'), ('2022-08-08','A',5000,5,'4');
            CREATE TABLE dws_category_month (
                month TEXT, category TEXT, amount_cents INTEGER, PRIMARY KEY(month, category)
            );
            INSERT INTO dws_category_month VALUES
                ('2022-06', 'A', 4000), ('2022-06', 'B', 1000),
                ('2022-07', 'A', 8000), ('2022-07', 'B', 2000),
                ('2022-08', 'A', 5000), ('2022-08', 'B', 2000),
                ('2022-08', 'C', 2000), ('2022-08', 'D', 1000);
        ''')
        self.history = [{'role': 'system', 'content': SYSTEM}]

    def test_exact_threshold_includes_only_first_category(self):
        result = category_sales(self.db, '2022-07')
        self.assertEqual(result['partial_months'], [])
        self.assertEqual([row['category'] for row in result['categories']], ['A'])
        self.assertEqual(result['categories'][0]['cumulative_share'], '80.00%')
        self.assertEqual(result['categories'][0]['change'], '100.00%')

    def test_partial_month_uses_matching_days(self):
        result = compare_category(self.db, '2022-08', 'a')
        self.assertEqual(result['basis'], 'same_days')
        self.assertEqual(result['previous']['end'], '2022-07-08')
        self.assertEqual(result['previous']['sales_try'], '20.00')
        self.assertEqual(result['current']['units'], 5)
        self.assertEqual(result['sales_change'], '150.00%')

    def test_full_month_uses_all_days_and_requires_baseline(self):
        result = compare_category(self.db, '2022-07', 'A')
        self.assertEqual(result['basis'], 'full_months')
        self.assertEqual(result['previous']['end'], '2022-06-30')
        self.assertEqual(result['current']['receipts'], 2)
        self.assertEqual(result['sales_change'], '100.00%')
        self.assertEqual(compare_category(self.db, '2022-06', 'A')['status'], 'no_comparison')
        self.assertEqual(compare_category(self.db, '2022-07', 'Z')['status'], 'unknown_category')

    def test_crossing_threshold_and_previous_month_without_record(self):
        result = category_sales(self.db, '2022-08')
        self.assertEqual(result['partial_months'], ['2022-08'])
        self.assertEqual([row['category'] for row in result['categories']], ['A', 'B', 'C'])
        self.assertEqual(result['categories'][-1]['cumulative_share'], '90.00%')
        self.assertIsNone(result['categories'][0]['change'])
        self.assertIsNone(result['categories'][-1]['change'])

    def test_invalid_and_empty_month(self):
        self.assertEqual(category_sales(self.db, '2024-01')['status'], 'no_data')
        for arguments in ('not json', '[]', '{"month":"2022-13"}', '{"month":123}'):
            with self.subTest(arguments=arguments):
                call = {'name': 'category_sales', 'arguments': arguments}
                self.assertEqual(dispatch(self.db, call)['status'], 'invalid_call')

    def test_follow_up_preserves_context_and_returns_tool_result(self):
        clarify = {'role': 'assistant', 'content': '请问要查询哪个月份？'}
        answer, trace = ask(self.db, self.history, '哪些品类贡献前 80%？', lambda _: clarify)
        self.assertEqual(trace, [])
        self.assertEqual(answer, clarify['content'])

        def model(messages):
            self.assertIn(clarify, messages)
            if messages[-1]['role'] == 'tool':
                self.assertEqual(messages[-1]['tool_call_id'], 'call_1')
                result = json.loads(messages[-1]['content'])
                return {'role': 'assistant', 'content': result['total_sales_try']}
            return tool_reply('category_sales', {'month': '2022-08'})

        answer, trace = ask(self.db, self.history, '2022-08', model)
        self.assertEqual(answer, '100.00')
        self.assertEqual(trace[0]['tool'], 'category_sales')

    def test_model_cannot_execute_an_unregistered_tool(self):
        count_before = self.db.execute('SELECT COUNT(*) FROM dwd_orders').fetchone()[0]
        call = {'name': 'run_sql', 'arguments': '{"sql":"DROP TABLE dwd_orders"}'}
        self.assertEqual(dispatch(self.db, call)['status'], 'invalid_call')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM dwd_orders').fetchone()[0], count_before)

    def test_tool_round_limit_keeps_history_complete(self):
        answer, trace = ask(self.db, self.history, '查询', lambda _: tool_reply('metric_definition', {}))
        self.assertIn('上限', answer)
        self.assertEqual(len(trace), MAX_TOOL_ROUNDS)
        self.assertEqual(self.history, [{'role': 'system', 'content': SYSTEM}])


if __name__ == '__main__':
    unittest.main()
