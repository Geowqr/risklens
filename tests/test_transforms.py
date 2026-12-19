import unittest
from unittest.mock import patch

import pandas as pd
from tests.consent_helper import agreed_app

from risklens.advisor import initial_draft, proposal_plan
from risklens.data import correct
from risklens.transforms import propose, request_kind


class Changes(unittest.TestCase):
    @patch("provider.settings",return_value={"MODEL_API_KEY":"","MODEL_NAME":"","MODEL_BASE_URL":"","MODEL_PROVIDER":"deepseek"})
    @patch("provider._call",side_effect=AssertionError("Unexpected model call"))
    def test_selected_report_date_before_confirmation(self,*_):
        for use_form in [True, False]:
            app = agreed_app(self, 60).run()
            app.button(key="load_demo").click().run()
            rev = app.session_state["draft_revision"]
            app.session_state[f"field_selection_{rev}"] = {"selection":{"rows":[0],"columns":[],"cells":[]}}
            app.run()
            key = f"field_correction_note_{rev}" if use_form else "prompt_draft"
            app.text_area(key=key).set_value("提取年份为单独一列")
            label = "提交选中字段纠错" if use_form else "发送"
            next(b for b in app.button if b.label==label).click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.warning)
            self.assertFalse(app.session_state["field_draft"]["questions"])
            fields = next(d.value for d in app.dataframe if "修正后字段" in d.value)
            self.assertEqual(fields["修正后字段"].tolist(), [*app.session_state["workspace"].raw.columns,"报表年份"])
            self.assertTrue(any("19 · 报表年份 · 新增" in m.value for m in app.markdown))
            ws = app.session_state["workspace"]
            self.assertEqual(ws.stage,"CORRECTIONS_PENDING")
            candidate,_,_ = correct(ws.raw, proposal_plan(app.session_state["field_draft"]))
            self.assertEqual(candidate["报表年份"].tolist(),ws.raw["报表日期"].str[:4].astype(int).tolist())

    def test_instruction_scope(self):
        names = ["收入","成本","日期"]
        for text in ("如何新增一列？","先不要删除成本","删除成本会不会影响分析","两列做比较"):
            self.assertFalse(request_kind(text))
        self.assertEqual(propose("新增一列标记，固定值为正常",names,[])[0]["value"],"正常")
        self.assertEqual(propose("新增一列标记，固定值为正常",names,[])[0]["name"],"标记")
        self.assertEqual(propose("删除此列",names,["成本"])[0]["sources"],["成本"])
        self.assertEqual(propose("删除未知列",names,["成本"])["ask"],"sources")
        ratio = propose("成本和收入做比",names,[])
        step = propose(ratio["text"],names,[],answer="成本",pending=ratio)[0]
        self.assertEqual(step["sources"],["收入","成本"])
        self.assertEqual(propose("新增一列，收入加上成本",names,[])[0]["op"], "add")

    def test_dates_math_delete(self):
        df = pd.DataFrame({"日期":["2024-01","202502","bad"],"收入":["6","4","3"],"成本":["2","0",""]})
        draft = initial_draft(df)
        draft["transforms"] = [
            *propose("提取年份",list(df),["日期"]),
            *propose("收入除以成本，命名为倍数",list(df),[]),
            *propose("删除成本列",list(df),[])]
        out,report,_ = correct(df, proposal_plan(draft))
        self.assertEqual(out["年份"][:2].tolist(),[2024,2025])
        self.assertTrue(pd.isna(out["年份"].iloc[2]))
        self.assertEqual(out["倍数"].iloc[0],3)
        self.assertEqual(out["倍数"].isna().sum(),2)
        self.assertEqual(report["changes"][-2]["分母为零"],1)
        self.assertNotIn("成本",out.attrs["column_labels"].values())
        self.assertEqual(len(df.columns),3)

    @patch("provider.settings",return_value={"MODEL_API_KEY":"","MODEL_NAME":"","MODEL_BASE_URL":"","MODEL_PROVIDER":"deepseek"})
    @patch("provider._call",side_effect=AssertionError("Unexpected model call"))
    def test_demo(self,*_):
        app = agreed_app(self, 90).run()
        app.button(key="load_demo").click().run()
        def send(text):
            app.text_area(key="prompt_draft").set_value(text)
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
        rev = app.session_state["draft_revision"]
        app.session_state[f"field_selection_{rev}"] = {"selection":{"rows":[3],"columns":[],"cells":[]}}
        app.run()
        app.text_area(key=f"field_correction_note_{rev}").set_value("帮我提取年份，作为单独的一列，放在最后")
        next(b for b in app.button if b.label=="提交选中字段纠错").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["column_preview"][1][0].columns[-1],"放款年份")
        self.assertFalse(app.warning)
        send("逾期合计和本金未收做比")
        rev = app.session_state["draft_revision"]
        app.text_input(key=f"field_answer_{rev}").set_value("逾期合计 ÷ 本金未收")
        next(b for b in app.button if b.label=="提交回答").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state["field_draft"]["transforms"]),2)
        send("删除委外机构列")
        self.assertEqual(len(app.session_state["column_preview"][1][0].columns),19)
        app.button(key="undo_columns").click().run()
        self.assertEqual(len(app.session_state["column_preview"][1][0].columns),20)
        ws = app.session_state["workspace"]
        self.assertEqual(ws.stage,"CORRECTIONS_PENDING")
        app.button(key="confirm_fields").click().run()
        self.assertEqual(ws.stage,"REVIEW_PENDING")
        self.assertIsNone(ws.receipt)
        self.assertEqual(ws.candidate["放款年份"].tolist(),ws.raw["放款年月"].str[:4].astype(int).tolist())
        self.assertEqual(ws.candidate.columns[-1],"逾期合计÷本金未收")
        self.assertIn("放款年份",ws.corrected_bytes.decode("utf-8-sig").splitlines()[0])
        self.assertEqual(ws.raw.shape,(54600,18))

    @patch("provider.settings",return_value={"MODEL_API_KEY":"","MODEL_NAME":"","MODEL_BASE_URL":"","MODEL_PROVIDER":"deepseek"})
    def test_pages_and_skip(self,*_):
        app = agreed_app(self, 60).run()
        app.button(key="load_demo").click().run()
        draft = app.session_state["field_draft"]
        draft["questions"] = ["按哪个业务日期统计？","币种如何处理？"]
        app.run()
        def click(label):
            next(b for b in app.button if b.label==label).click().run()
            self.assertFalse(app.exception)
        def waiting():
            self.assertFalse(any(b.key=="confirm_fields" for b in app.button))
            self.assertFalse(app.warning)
        waiting()
        rev=app.session_state["draft_revision"]
        key = f"field_answer_{rev}_0"
        app.text_input(key=key).set_value("报表日期")
        click("下一题")
        waiting()
        click("上一题")
        self.assertEqual(app.text_input(key=key).value,"报表日期")
        click("跳过，交给 Agent")
        click("跳过，交给 Agent")
        self.assertTrue(app.button(key="confirm_fields"))
        app.text_area(key="prompt_draft").set_value("逾期合计和本金未收做比")
        click("发送")
        waiting()
        click("跳过，交给 Agent")
        self.assertTrue(app.button(key="confirm_fields"))
        self.assertEqual(app.session_state["column_preview"][1][0].columns[-1],"逾期合计÷本金未收")
        self.assertEqual(app.session_state["workspace"].stage,"CORRECTIONS_PENDING")
