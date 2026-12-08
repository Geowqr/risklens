"""Real Streamlit widget rendering; no sockets or paid model calls.
BaseEventLoop is an inert test dependency: this synchronous app does not use async IO.
This does not replace a real browser/network acceptance test.
"""
import asyncio,unittest
from pathlib import Path
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from tests.test_release import ready,raw,plan
from risklens.data import csv_bytes
from risklens.workflow import Workspace
from risklens.service import build_analysis,undo_layout,publish_layout
class UITests(unittest.TestCase):
    def setUp(self):
        self.loop=patch("asyncio.new_event_loop",side_effect=asyncio.BaseEventLoop);self.loop.start()
        self.cfg=patch("provider.settings",return_value={"MODEL_API_KEY":"","MODEL_NAME":"","MODEL_BASE_URL":"","MODEL_PROVIDER":"deepseek"});self.cfg.start()
        self.api=patch("provider._call",side_effect=AssertionError("Paid requests forbidden in UI tests"));self.api.start()
    def tearDown(self):self.api.stop();self.cfg.stop();self.loop.stop()
    def app(self):return AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=10)
    def button(self,at,label):return next(b for b in at.button if b.label==label)
    def test_initial_page_not_dashboard(self):
        a=self.app().run();self.assertFalse(a.exception);self.assertIn("今天",a.title[0].value);self.assertEqual(len(a.metric),0)
    def test_real_upload_and_two_confirmation_buttons(self):
        a=self.app().run()
        file=csv_bytes(ready().candidate)
        a.file_uploader[0].set_value(("clean.csv",file,"text/csv")).run()
        self.assertFalse(a.exception)
        self.button(a,"确认字段与修正").click().run()
        self.assertFalse(a.exception)
        self.assertEqual(a.session_state["workspace"].stage,"REVIEW_PENDING")
        self.assertIsNone(a.session_state["workspace"].receipt)
        self.assertNotIn("generate_dashboard",[b.key for b in a.button])
        self.button(a,"确认数据，进入分析").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.session_state["workspace"].stage,"DATA_APPROVED")
        self.button(a,"确认生成看板").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.session_state["workspace"].stage,"DASHBOARD_READY")
        a.switch_page("ui_pages/dashboard.py").run()
        self.assertFalse(a.exception);self.assertEqual(a.title[0].value,"分析看板");self.assertGreater(len(a.metric),0)
    def test_dashboard_direct_page_guard(self):
        a=self.app().run();a.switch_page("ui_pages/dashboard.py").run()
        self.assertFalse(a.exception);self.assertEqual(len(a.metric),0)
    def test_review_reject_returns_to_decisions(self):
        w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner")
        a=self.app();a.session_state["workspace"]=w;a.session_state["owner"]="owner";a.run()
        self.button(a,"标记错误，退回修改").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.session_state["workspace"].stage,"CORRECTIONS_PENDING")
    def test_files_page_exports(self):
        w=ready();build_analysis(w,"owner","overview","risk_overview")
        a=self.app();a.session_state["workspace"]=w;a.session_state["owner"]="owner";a.run()
        a.switch_page("ui_pages/files.py").run()
        self.assertFalse(a.exception);self.assertEqual(a.title[0].value,"文件与证据")
    def test_undo_layout_uses_same_approved_data(self):
        w=ready();build_analysis(w,"owner","x","risk_overview")
        original=[c.metric for c in w.dashboard_plan.cards]
        p=w.dashboard_plan.model_copy(deep=True);p.cards=list(reversed(p.cards))
        publish_layout(w,p,"owner");undo_layout(w,"owner")
        self.assertEqual(original,[c.metric for c in w.dashboard_plan.cards])

    def test_demo_uses_normal_confirmation_gates_and_clear(self):
        a=self.app().run();a.button(key="load_demo").click().run()
        self.assertFalse(a.exception)
        self.assertEqual(len(a.session_state["workspace"].raw),120)
        self.assertEqual(a.session_state["workspace"].stage,"CORRECTIONS_PENDING")
        self.assertIsNone(a.session_state["workspace"].receipt)
        a.button(key="confirm_fields").click().run();a.button(key="approve_data").click().run()
        a.button(key="generate_dashboard").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.session_state["workspace"].stage,"DASHBOARD_READY")
        result=next(c["result"] for c in a.session_state["workspace"].cards if c["result"]["metric"]=="dpd30plus_count_rate")
        self.assertAlmostEqual(result["rows"][-1]["value"],.5)
        a.button(key="clear_data").click().run()
        self.assertFalse(a.exception);self.assertIsNone(a.session_state["workspace"])

    def test_prompt_optimization_is_editable_reversible_and_does_not_send(self):
        original="分析支出\n保留最近两个月，不补缺失。"
        optimized="请分析最近两个月的支出，展示分组对比与数据限制，不补充缺失值。"
        a=self.app().run();a.text_area(key="prompt_draft").set_value(original).run()
        with patch("provider.request_json",return_value={"optimized_prompt":optimized}):
            a.button(key="optimize_prompt").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.text_area(key="prompt_draft").value,optimized)
        self.assertEqual(a.session_state["chat_display"],[])
        a.button(key="undo_prompt").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.text_area(key="prompt_draft").value,original)
        self.assertTrue(a.button(key="undo_prompt").disabled)

    def test_optimization_failure_preserves_original(self):
        a=self.app().run();a.text_area(key="prompt_draft").set_value("请分析数据").run()
        with patch("provider.request_json",side_effect=ValueError("模型不可用")):
            a.button(key="optimize_prompt").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.text_area(key="prompt_draft").value,"请分析数据")
        self.assertTrue(a.button(key="undo_prompt").disabled)

    def test_unfamiliar_schema_can_confirm_and_generate_dashboard(self):
        import pandas as pd
        frame=pd.DataFrame({"项目组":["甲","乙","甲"],"支出":["10","20","30"]})
        a=self.app().run();a.file_uploader[0].set_value(("other.csv",csv_bytes(frame),"text/csv")).run()
        a.button(key="confirm_fields").click().run();self.assertFalse(a.exception)
        a.button(key="approve_data").click().run();a.button(key="generate_dashboard").click().run()
        self.assertFalse(a.exception)
        self.assertTrue(all(c.metric.startswith("generic.") for c in a.session_state["workspace"].dashboard_plan.cards))
        a.switch_page("ui_pages/dashboard.py").run();self.assertFalse(a.exception)
        self.assertFalse(any("应用到整个" in b.label for b in a.button))

    def test_downloads_are_html_only(self):
        w=ready();build_analysis(w,"owner","x","risk_overview")
        a=self.app();a.session_state["workspace"]=w;a.session_state["owner"]="owner";a.run()
        for page in ["ui_pages/home.py","ui_pages/dashboard.py","ui_pages/files.py"]:
            a.switch_page(page).run();self.assertFalse(a.exception)
            self.assertTrue(all("HTML" in b.label for b in a.get("download_button")))

    def test_schema_advice_is_presented_before_any_data_mutation(self):
        import pandas as pd
        frame=pd.DataFrame({"费用":["10","20"]})
        advice={"summary":"费用是数值，保留原字段。","fields":[{"source":"c0","meaning":"支出金额","kind":"numeric","target":""}],"questions":[],"cell_edits":[]}
        a=self.app().run()
        with patch("risklens.ui.configured",return_value=True),patch("provider.request_json",return_value=advice):
            a.file_uploader[0].set_value(("cost.csv",csv_bytes(frame),"text/csv")).run()
        self.assertFalse(a.exception)
        w=a.session_state["workspace"]
        self.assertEqual(w.stage,"CORRECTIONS_PENDING");self.assertIsNone(w.candidate)
        self.assertEqual(a.session_state["field_draft"]["fields"][0]["meaning"],"支出金额")

    def test_chat_correction_requires_new_confirmations(self):
        import pandas as pd
        frame=pd.DataFrame({"费用":["10","20"]})
        a=self.app().run();a.file_uploader[0].set_value(("cost.csv",csv_bytes(frame),"text/csv")).run()
        a.button(key="confirm_fields").click().run()
        self.assertEqual(a.session_state["workspace"].stage,"REVIEW_PENDING")
        a.text_area(key="prompt_draft").set_value("把第2行的费用10修正为12").run()
        advice={"summary":"建议修正费用。","fields":[],"cell_edits":[{"source":"c0","row":2,"old_value":"10","value":"12","reason":"用户明确修正"}]}
        with patch("risklens.ui.configured",return_value=True),patch("provider.request_json",return_value=advice):
            a.button(key="send_prompt").click().run()
        self.assertFalse(a.exception)
        w=a.session_state["workspace"]
        self.assertEqual(w.stage,"CORRECTIONS_PENDING");self.assertEqual(w.raw.iloc[0,0],"10");self.assertIsNone(w.receipt)
        a.button(key="confirm_fields").click().run()
        self.assertEqual(w.candidate.iloc[0,0],"12");self.assertIsNone(w.receipt)
