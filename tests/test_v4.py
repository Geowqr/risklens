"""RiskLens 4.0 checks, no API calls or remote database."""
import unittest
from unittest.mock import Mock, patch
import pandas as pd
from risklens.risk_tools import calculate
from risklens.main_chat import converse
from risklens.knowledge import lookup, retrieve
from risklens.knowledge_catalog import catalog
from risklens.result_context import numbers_grounded
from risklens.workflow import Workspace
from tests.test_router import response
from tests.test_release import raw,plan
from tests.consent_helper import agreed_app


def approved():
    first = raw().copy()
    first["统计账期"] = "2026-10"
    first["月末逾期日数"] = ["60","60","60","0"]
    w = Workspace(pd.concat([first,raw()],ignore_index=True),"owner")
    w.confirm_plan(plan(),"owner")
    w.approve(w.artifact_id,w.file_hash,"owner",True)
    return w


class Risks(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(dict(month=["2025-02"]*2+["2026-01"]*2+["2026-02"]*3,
                                    account_id=list("abababc"),channel=list("ABABACC"),
                                    closing_dpd=[1,40,60,30,30,1,None],
                                    currency=["CNY"]*7,closing_principal_balance=[1,2,1,1,1,3,4]))

    def test_periods_and_units(self):
        r = calculate("compare_periods",{},self.df)
        self.assertEqual(r["change_pp"],-50)
        self.assertEqual(r["periods"][1]["excluded"],1)
        self.assertEqual(calculate("compare_periods",{"period":"yoy"},self.df)["change_pp"],0)
        self.assertEqual(calculate("compare_periods",{"period":"custom","start":"2025-02",
                                                       "basis":"balance"},self.df)["periods"][1]["rate"],.25)
        self.assertTrue(numbers_grounded("下降50个百分点",[r],set()))
        self.assertFalse(numbers_grounded("上升50个百分点",[r],set()))
        self.assertFalse(numbers_grounded("下降10个百分点",[r],set()))
        self.assertTrue(numbers_grounded("| 渠道 | −0.25 | 合计 −0.54 个百分点 |",
            [{"change_pp":-.5352564,"parts":[{"contribution_pp":-.25}]}],set()))

    def test_contributions_reconcile_entering_exiting_groups(self):
        for basis in ["account","balance"]:
            r = calculate("risk_contribution",{"basis":basis},self.df)
            self.assertAlmostEqual(sum(x["contribution_pp"] for x in r["parts"]),r["change_pp"])
            self.assertEqual(len(r["parts"]),3)
            self.assertIsNone(next(p for p in r["parts"] if p["group"]=="B")["current"]["rate"])
        r = calculate("compare_periods",{},self.df,{"channel":["A"]})
        self.assertEqual(r["change_pp"],0)

    def test_guards(self):
        for bad in [{"unknown":1},{"start":"2025-02"},{"threshold":15},{"period":"custom"}]:
            with self.assertRaises(ValueError):
                calculate("compare_periods",bad,self.df)
        with self.assertRaises(ValueError):
            calculate("compare_periods",{},self.df,{"months":["2026-02"]})
        with self.assertRaises(ValueError):
            calculate("detect_anomaly",{},self.df)
        with self.assertRaises(ValueError):
            calculate("compare_periods",{},pd.concat([self.df,self.df]))
        self.df.loc[4,"currency"]="USD"
        with self.assertRaises(ValueError):
            calculate("compare_periods",{"basis":"balance"},self.df)

    def test_anomalies_use_previous_months_only(self):
        df=pd.DataFrame([dict(month=f"2026-{i:02}",account_id=j,closing_dpd=30 if j<n else 0)
                         for i,n in enumerate([1,2,1,2,1,2,10],1) for j in range(10)])
        for method in ("iqr","zscore"):
            r=calculate("detect_anomaly",{"method":method},df)
            self.assertTrue(r["anomaly"])
            self.assertLess(r["upper"],1)
        df["closing_dpd"]=1
        self.assertIsNone(calculate("detect_anomaly",{},df)["anomaly"])

    def test_graph_observations_duplicate_and_approval(self):
        statuses=[]
        model=Mock(side_effect=[response(calls=[("compare_periods",{})]),
                                response(calls=[("compare_periods",{}),("risk_contribution",{})]),
                                response("下降25个百分点")])
        reply,_=converse(approved(),"owner","比较环比及渠道贡献",requester=model,progress=statuses.append)
        self.assertIn("下降25",reply["text"])
        self.assertIn("相同",reply["traces"][1]["result"]["error"])
        self.assertIn("执行工具 · risk_contribution",statuses)
        self.assertIn("核验分析证据",statuses)
        self.assertIn("tool_call_id",str(model.call_args.args[0]))
        model=Mock(side_effect=[response(calls=[("compare_periods",{})]),response("请复核数据")])
        reply,_=converse(Workspace(raw(),"owner"),"owner","比较环比",requester=model)
        self.assertIn("未开放",reply["traces"][0]["result"]["error"])

    def test_token_stop_and_unverified(self):
        first=response(calls=[("compare_periods",{})])
        first.usage=Mock(total_tokens=50000)
        model=Mock(return_value=first)
        reply,_=converse(approved(),"owner","环比",requester=model)
        self.assertIn("上限",reply["text"])
        self.assertEqual(model.call_count,1)
        model=Mock(return_value=response("本月环比上升95个百分点"))
        reply,_=converse(approved(),"owner","环比",requester=model)
        self.assertNotIn("95",reply["text"])

    def test_vector_fallback_and_catalog(self):
        self.assertEqual(len(catalog()[0]),252)
        with patch("risklens.embedding.model",return_value=None):
            self.assertIn("dpd30",[r["id"] for r in retrieve("DPD30分母")])
        self.assertEqual(retrieve("DPD30+本金占比的分母是什么")[0]["id"],"dpd30_balance")

    def test_remote_fallback(self):
        import psycopg
        from risklens.embedding import model
        if not model():
            self.skipTest("需要本机向量文件")
        with patch("risklens.vector_store.connect",side_effect=psycopg.OperationalError):
            data=lookup("逾期率异常上升案例",url="unreachable")
        self.assertIn("NumPy",data["retrieval"])
        self.assertEqual(data["evidence"][0]["id"],"case_rise")

    def test_ui_trace_then_source(self):
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), \
             patch("risklens.usage_view.setting",return_value=""), \
             patch("provider.request",side_effect=[
                response(calls=[("search_knowledge",{"query":"DPD30+账户占比"}),("compare_periods",{})]),
                response("下降25个百分点 [知识:dpd30]")]):
            app=agreed_app(self,45).run()
            app.session_state["workspace"]=approved()
            app.session_state["owner"]="owner"
            app.text_area(key="prompt_draft").set_value("对比账户逾期率环比，引用指标定义")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            labels=[e.label for e in app.expander]
            step=next(i for i,l in enumerate(labels) if "compare_periods" in l)
            self.assertIn("已完成",labels[step])
            self.assertTrue(any("参考依据" in l for l in labels[step+1:]))
