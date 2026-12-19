import unittest
from unittest.mock import Mock
from tests.test_release import ready
from tests.test_router import response
from risklens.chat import run_chat
from risklens.result_context import ResultContext, numbers_grounded
from risklens.service import build_portfolio


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.ws = ready()
        build_portfolio(self.ws, "owner")
        self.ctx = ResultContext(self.ws, "owner", {"artifact":"old", "sections":[]}, "dashboard")

    def test_stale_or_unapproved(self):
        self.assertNotIn("report", self.ctx.packet)
        with self.assertRaises(ValueError):
            self.ctx.read({"id":"R01"})
        with self.assertRaises(ValueError):
            self.ctx.read({"id":"D1.1","offset":-1})
        with self.assertRaises(ValueError):
            run_chat(ready(),"owner","跨会话",Mock(),results=self.ctx)
        self.ws.filter_revision += 1
        with self.assertRaises(ValueError):
            run_chat(self.ws,"owner","旧范围",Mock(),results=self.ctx)

    def test_repair_and_read_only(self):
        before = dict(self.ws.filters)
        model = Mock(side_effect=[response(calls=[("set_dashboard_filters",{"region":"华东"})]),
                                  response("占比 99.99%"), response("总览中 DPD30+ 账户占比 50%。")])
        out = run_chat(self.ws,"owner","总结看板",model,results=self.ctx)
        self.assertIn("50%",out["text"])
        self.assertEqual(model.call_count,3)
        self.assertIn("error",out["traces"][0]["result"])
        self.assertEqual(before,self.ws.filters)
        self.assertNotIn("99.99",str(self.ws.messages))

    def test_sorted_table(self):
        out = self.ctx.read({"id":"D2.2","sort":"DPD30+账户占比"})
        self.assertEqual(out["data"][0]["渠道"], "B")
        self.assertNotIn("account_id",str(self.ctx.packet))

    def test_scorecard_aggregate_only_and_current_artifact(self):
        import pandas as pd
        card={"artifact":self.ws.artifact_id,"scope":"M1","files":{"score":"private"},
              "sections":[("04 模型评估","",pd.DataFrame({"AUC":[0.5092]})),
                          ("07 评分明细","private",pd.DataFrame({"account_id":["private"]}))]}
        ctx=ResultContext(self.ws,"owner",None,"card",card)
        self.assertEqual(ctx.read({"id":"C04"})["data"][0]["AUC"],0.5092)
        self.assertNotIn("private",str(ctx.packet))
        with self.assertRaises(ValueError):
            ctx.read({"id":"C07"})
        card["artifact"]="expired"
        self.assertNotIn("card",ResultContext(self.ws,"owner",None,"card",card).packet)

    def test_check_numeric_units_counts_and_precision(self):
        facts=[{"count":1,"source_months":{"count":13},"filters":{"months":["2026-09","2026-10","2026-11"]},
                "value":384/7800,"amount":1074691778}]
        for phrase in ("共13个月，筛选3个月，1条记录","DPD30+/60+/90+，留空不等于 0",
                       "4.92%（0.04923）","10.75 亿元"):
            self.assertTrue(numbers_grounded(phrase,facts,{}),phrase)
        for phrase in ("4.93%","0.04924","全部100%","共14个月","10.76亿元","缺失 0 份"):
            self.assertFalse(numbers_grounded(phrase,facts,{}),phrase)
