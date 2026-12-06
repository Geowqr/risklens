"""运行：python -m unittest -v test_core.py；不需要真实API。"""
import unittest
from types import SimpleNamespace

import pandas as pd

from analytics import FIELDS, compare_channels, normalize, query_metrics
from demo import make_demo


class CoreTests(unittest.TestCase):
    def test_known_denominators(self):
        df = pd.DataFrame({'account_id': ['001','002','003','004'],
                           'month': ['2026-11'] * 4,
                           'opening_dpd': [5,15,40,55],
                           'closing_dpd': [35,0,60,0],
                           'opening_overdue_amount': [100,100,200,300],
                           'recovered_opening_overdue_amount': [0,100,50,200]})
        cases = [('m1_share', 0), ('m2_share', .5),
                 ('m1_to_m2plus_rate', .5), ('m2_recovery_rate', .5)]
        for metric, expected in cases:
            self.assertAlmostEqual(query_metrics(df, {'metric': metric})['rows'][0]['比例'], expected)

    def test_zero_denominator(self):
        df = make_demo().assign(opening_dpd=0)
        self.assertIsNone(query_metrics(df, {'metric': 'm1_to_m2plus_rate'})['rows'][0]['比例'])

    def test_identifier_and_duplicate(self):
        df = pd.DataFrame({'account_id':['001'], 'month':['2026-11'], 'closing_dpd':[2]})
        mapping = {k: k if k in df else '' for k in FIELDS}
        self.assertEqual(normalize(df,mapping).iloc[0]['account_id'],'001')
        with self.assertRaises(ValueError): normalize(pd.concat([df,df]), mapping)

    def test_invalid_filters_and_fields(self):
        df = make_demo()
        with self.assertRaises(ValueError): query_metrics(df, {'channel': '不存在'})
        with self.assertRaises(ValueError): query_metrics(df, {'metric': 'profit'})
        with self.assertRaises(ValueError): query_metrics(df, {'months': []})
        with self.assertRaises(ValueError): query_metrics(df.drop(columns='opening_dpd'), {'metric':'m1_to_m2plus_rate'})

    def test_demo_and_channel_compare(self):
        df = make_demo()
        self.assertEqual(len(df), 1440)
        output = compare_channels(df, {'metric':'m1_to_m2plus_rate'})
        self.assertEqual(output['months'], ['2026-10','2026-11'])
        for row in output['rows']:
            if row['变化'] is not None:
                self.assertAlmostEqual(row['变化'],row['本期比例']-row['前期比例'])

    def test_harness_calls_real_tool(self):
        from agent import run_agent
        class Message:
            def __init__(self, content=None, tool_calls=None):
                self.content=content
                self.tool_calls=tool_calls
            def model_dump(self, **kwargs):
                out={'role':'assistant'}
                if self.content is not None: out['content']=self.content
                if self.tool_calls:
                    out['tool_calls']=[{'id':t.id,'type':'function','function':{'name':t.function.name,'arguments':t.function.arguments}} for t in self.tool_calls]
                return out
        n = [0]
        def fake(messages, tools=None, timeout=15):
            n[0] += 1
            if n[0] == 1:
                tc=SimpleNamespace(id='call_1', function=SimpleNamespace(name='query_metrics', arguments='{"metric":"m1_share"}'))
                msg=Message(tool_calls=[tc])
            else:
                self.assertEqual(messages[-1]['role'],'tool')
                self.assertIn('rows',messages[-1]['content'])
                msg=Message('已完成工具查询。')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        result=run_agent(make_demo(),'查询M1',[],requester=fake)
        self.assertEqual(result['traces'][0]['tool'],'query_metrics')
        self.assertEqual(n[0],2)


if __name__ == '__main__':
    unittest.main()
