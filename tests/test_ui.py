"""Real Streamlit widget rendering; no sockets or paid model calls.
BaseEventLoop is an inert test dependency: this synchronous app does not use async IO.
This does not replace a real browser/network acceptance test.
"""
import asyncio,unittest
from unittest.mock import patch
from tests.consent_helper import agreed_app
from tests.test_release import ready,raw,plan
from tests.test_router import response
from risklens.data import csv_bytes
from risklens.workflow import Workspace
from risklens.service import build_analysis,undo_layout,publish_layout
class UITests(unittest.TestCase):
    def setUp(self):
        self.loop=patch("asyncio.new_event_loop",side_effect=asyncio.BaseEventLoop);self.loop.start()
        self.cfg=patch("provider.settings",return_value={"MODEL_API_KEY":"","MODEL_NAME":"","MODEL_BASE_URL":"","MODEL_PROVIDER":"deepseek"});self.cfg.start()
        self.api=patch("provider._call",side_effect=AssertionError("Paid requests forbidden in UI tests"));self.api.start()
    def tearDown(self):self.api.stop();self.cfg.stop();self.loop.stop()
    def app(self):return agreed_app(self, 45)
    def button(self,at,label):return next(b for b in at.button if b.label==label)

    def test_hybrid_conversation_flow(self):
        app = self.app().run()

        def ask(text):
            app.text_area(key="prompt_draft").set_value(text)
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            return app.session_state["chat_display"][-1]

        self.assertIn("DPD", ask("DPD30+ 的分母是什么？")["text"])
        app.file_uploader[0].set_value(("data.csv", csv_bytes(ready().candidate), "text/csv")).run()
        ws = app.session_state["workspace"]
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as router, \
                patch("provider.request") as model:
            model.side_effect = [response(calls=[("inspect_fields", {"operation":"shape"})]),
                                 response("RL_REVIEW: DIRECT\n原表共四行。"), response("RL_REVIEW: DIRECT\n你想查看哪个字段？"),
                                 response("RL_REVIEW: DIRECT\n可以解释第一列的用途。"),
                                 response(calls=[("query_metrics", {"metric":"dpd30plus_count_rate"})]),
                                 response("RL_REVIEW: DIRECT\n请先复核。")]
            self.assertIn("原表共", ask("这张宽表规模多大")["text"])
            self.assertIn("原表共", str(model.call_args))
            self.assertEqual(ask("刚才那个呢")["text"], "你想查看哪个字段？")
            before = app.session_state["draft_revision"]
            self.assertIn("第一列", ask("再给我讲讲第一列")["text"])
            self.assertEqual(app.session_state["draft_revision"], before)
            self.assertEqual(ws.stage, "CORRECTIONS_PENDING")
            blocked = ask("最新月DPD30+账户占比")
            self.assertIn("复核", blocked["text"])
            self.assertIn("error", blocked["traces"][0]["result"])
            self.assertFalse(ws.results)
            router.assert_not_called()
        app.button(key="confirm_fields").click().run()
        app.button(key="approve_data").click().run()
        self.assertIn("50.00%", ask("最新月DPD30+账户占比")["text"])
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as router, \
                patch("provider.request") as model:
            router.return_value = {"intent":"DATA_ANALYSIS","need_rag":False}
            model.side_effect = [response(calls=[("query_metrics", {"metric":"dpd30plus_count_rate"})]),
                                 response("RL_REVIEW: DIRECT\n本期为50%。")]
            reply = ask("按月份看看风险水平")
            self.assertIn("50%", reply["text"])
            self.assertFalse(reply.get("knowledge_context"))
            router.assert_not_called()
            self.assertEqual(model.call_count, 2)
        app.button(key="generate_dashboard").click().run()
        revision = ws.filter_revision
        self.assertIn("待应用", ask("看板只看最近三个月")["text"])
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as classifier:
            with patch("provider.request", side_effect=[response(calls=[("prepare_workflow",{"task":"filter"})]), response("请确认。")]):
                self.assertIn("华东", ask("仅显示华东地区")["text"])
            classifier.assert_not_called()
        self.assertEqual(ws.filter_revision, revision)
        app.switch_page("ui_pages/dashboard.py").run()
        app.button(key="apply_filter_chat").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(ws.filter_revision, revision+1)
        self.assertEqual(ws.filters["months"], ["2026-11"])
        self.assertEqual(ws.filters["region"], ["华东"])

    def test_table_questions_are_read_only_before_and_after_field_confirmation(self):
        import pandas as pd
        app = self.app().run()
        frame = pd.DataFrame({"报表日期":["2026-01-31","2026-02-28"], "费用":["10",""]})
        app.file_uploader[0].set_value(("dates.csv", csv_bytes(frame), "text/csv")).run()
        revision = app.session_state["draft_revision"]
        self.assertFalse(app.session_state["chat_display"][-1].get("knowledge_context"))

        def ask(text):
            count = len(app.session_state["chat_display"])
            app.text_area(key="prompt_draft").set_value(text)
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.session_state["chat_display"]), count + 2)
            self.assertEqual(app.text_area(key="prompt_draft").value, "")
            self.assertFalse(app.button(key="send_prompt").disabled)
            self.assertEqual(app.session_state["draft_revision"], revision)
            return app.session_state["chat_display"][-1]

        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as classifier, \
                patch("provider.request") as model:
            def read(op,key):
                return response(calls=[("inspect_fields", {"operation":op,"sources":[key]})])
            model.side_effect = [read("format","c0"),response("日期格式已核对。"),
                                 read("missing","c0"),response("日期完整。"),
                                 read("missing","c1"),response("存在缺失。"),
                                 response(calls=[("search_knowledge",{"query":"DPD30+账户占比"})]),
                                 response("参见[知识:dpd30]。"), read("format","c0"),response("已核对日期。")]
            with patch("risklens.knowledge.retrieve") as retrieve:
                result = ask("报表日期是什么格式？")
                data = result["traces"][0]["result"]["text"]
                self.assertIn("YYYY-MM-DD", data)
                self.assertIn("2026-01-31", data)
                self.assertNotIn("knowledge_context", result)
                self.assertIn("「报表日期」有 0 个空值", ask("那它有多少空值？")["traces"][0]["result"]["text"])
                self.assertIn("1 个空值", ask("费用有多少空值？")["traces"][0]["result"]["text"])
                retrieve.assert_not_called()
            definition = ask("DPD30+ 怎么算？")
            self.assertIn("dpd30", [doc["id"] for doc in definition["knowledge_context"]["evidence"]])
            app.button(key="confirm_fields").click().run()
            ws = app.session_state["workspace"]
            candidate = ws.candidate.copy()
            self.assertIn("YYYY-MM-DD", ask("报表日期的格式是怎么样的")["traces"][0]["result"]["text"])
            self.assertEqual(ws.stage, "REVIEW_PENDING")
            pd.testing.assert_frame_equal(candidate, ws.candidate)
            classifier.assert_not_called()

    def test_selected_field_formats_and_invalid_values(self):
        import pandas as pd
        from risklens.advisor import initial_draft
        from risklens.field_questions import field_reply
        frame = pd.DataFrame({"报表日期":["2026/01/31", "2026-02-29", "20260331"],
                              "放款年月":["2026-01", "", "2026-03"], "核销日期":["", "", ""]})
        draft = initial_draft(frame)
        result = field_reply(frame, draft, "这个字段是什么格式", ["c0"])["text"]
        for expected in ("YYYY/MM/DD", "YYYYMMDD", "1 条非空值无法识别"):
            self.assertIn(expected, result)
        self.assertIn("全为空", field_reply(frame, draft, "核销日期格式", ["c0"])["text"])
        self.assertIn("年-月（YYYY-MM）", field_reply(frame, draft, "放款年月什么格式")["text"])
        self.assertIsNone(field_reply(frame, draft, "把报表日期格式改为 YYYY-MM-DD"))

    def test_skill_starter_upload_and_exit(self):
        app = self.app().run()
        app.button(key="pick_card").click().run()
        self.assertEqual(sum(b.key == "load_demo" for b in app.button), 1)
        self.assertEqual(len(app.main.file_uploader), 0)
        self.assertEqual(len(app.bottom.file_uploader), 2)
        app.bottom.file_uploader[0].set_value(("data.csv", csv_bytes(raw()), "text/csv")).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["task_skill"], "card")
        self.assertEqual(app.session_state["workspace"].stage, "CORRECTIONS_PENDING")
        app.button(key="exit_skill").click().run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.session_state["task_skill"])
        self.assertEqual(app.session_state["file_name"], "data.csv")

    def ask_result(self, app, question):
        app.text_area(key="prompt_draft").set_value(question)
        app.button(key="send_prompt").click().run()
        self.assertFalse(app.exception)
        return app.session_state["chat_display"][-1]["text"]

    def test_report_and_dashboard_summary(self):
        app = self.app().run()
        for key in ("load_demo", "confirm_fields", "approve_data", "generate_dashboard",
                    "pick_report", "check_task", "run_task"):
            app.button(key=key).click().run()
            self.assertFalse(app.exception)
        report = app.session_state["skill_outputs"]["report"]
        self.assertEqual(len(report["sections"]), 10)
        for question in ("每个部分进行一个简单的分析", "01-10部分都解读一下", "帮我总结一下报告内容"):
            reply = self.ask_result(app, question)
            for title, body, _ in report["sections"]:
                self.assertIn(title, reply)
                self.assertIn(body, reply)
        self.assertIn("期初 M1", reply)
        self.assertIn("DPD30+账户占比", reply)
        board = self.ask_result(app, "帮我总结一下看板内容")
        self.assertIn("看板解读", board)
        self.assertIn("本金占比较账户占比", board)
        reply = self.ask_result(app, "解读第03到04章")
        self.assertIn("03 资产质量", reply)
        self.assertNotIn("01 核心结论", reply)
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as classifier, \
                patch("provider.request") as model:
            model.side_effect = [response(calls=[("read_result", {"id":"R04"}), ("read_result", {"id":"D1.1"})]),
                                 response("RL_REVIEW: DIRECT\n先复核迁移分母，再看规模。"), response("RL_REVIEW: DIRECT\n复核分母。")]
            self.assertIn("迁移分母", self.ask_result(app, "给业务同事挑一个最值得质疑的假设"))
            self.assertIn("期初可配对", str(model.call_args))
            self.assertIn("合同数", str(model.call_args))
            self.assertEqual("复核分母。", self.ask_result(app, "浓缩成四个字"))
            self.assertIn("先复核迁移分母", str(model.call_args))
            classifier.assert_not_called()
        self.assertIs(app.session_state["skill_outputs"]["report"], report)

    def test_first_turn_skills_require_review(self):
        from risklens.skill_report import CHAPTERS
        app = self.app().run()
        def click(key):
            app.button(key=key).click().run()
            self.assertFalse(app.exception)
        for key in ("pick_report", "load_demo", "confirm_fields", "approve_data", "check_task"):
            click(key)
        self.assertNotIn("skill_outputs", app.session_state)
        app.multiselect(key="skill_option_chapters").set_value([CHAPTERS[3]]).run()
        self.assertNotIn("run_task", [b.key for b in app.button])
        click("check_task")
        click("run_task")
        result = app.session_state["skill_outputs"]["report"]
        self.assertEqual(len(result["sections"]), 1)
        reply = self.ask_result(app, "01-10部分都解读一下")
        self.assertIn("未包含", reply)
        self.assertIn(result["sections"][0][1], reply)
        self.assertIn("贷后报告解读", self.ask_result(app, "帮我总结一下看板内容"))
        self.assertIn("M6+", result["files"]["贷后风控分析报告.html"].decode())
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as router, \
                patch("provider.request", side_effect=[response(calls=[("list_results",{})]), response("RL_REVIEW: DIRECT\n建议对照迁移和恢复表现。")]) as model:
            reply = self.ask_result(app, "这个报告内容可以更加丰富吗？")
            router.assert_not_called()
            self.assertIn("建议对照", reply)
            self.assertIn("R04", str(model.call_args))
            self.assertNotIn("R01", str(model.call_args))
        self.assertIn("调整配置", self.ask_result(app, "这个报告内容可以更加丰富吗？"))
        self.assertIs(app.session_state["skill_outputs"]["report"], result)
        self.assertEqual(app.session_state["workspace"].events[-1]["intent"], "REPORT_HELP")
        click("toggle_report")
        click("task_again")
        self.assertEqual(app.multiselect(key="skill_option_chapters").value, [CHAPTERS[3]])
        click("pick_card")
        click("check_task")
        self.assertNotIn("card", app.session_state["skill_outputs"])
        click("run_task")
        files = app.session_state["skill_outputs"]["card"]["files"]
        self.assertIn("C卡规则与评估.xlsx", files)
        self.assertNotIn("评分明细.xlsx", files)
        click("exit_skill")
        click("reopen_corrections")
        self.assertNotIn("skill_outputs", app.session_state)
        import provider
        provider._call.assert_not_called()

    def test_initial_page_not_dashboard(self):
        a=self.app().run();self.assertFalse(a.exception);self.assertEqual(len(a.main.title),0);self.assertEqual(len(a.metric),0)
        self.assertEqual(len(a.bottom.text_area), 1)

    def test_composer_stays_at_bottom_and_upload_preserves_conversation(self):
        app = self.app().run()
        self.assertEqual(len(app.bottom.text_area), 1)
        goal = "分析本月的逾期变化"
        app.bottom.text_area(key="prompt_draft").set_value(goal).run()
        app.bottom.button(key="send_prompt").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.main.text_area), 0)
        self.assertEqual(app.bottom.text_area(key="prompt_draft").value, "")
        self.assertIn(goal, [link.proto.label for link in app.sidebar.get("page_link")])

        app.bottom.file_uploader[0].set_value(("data.csv", csv_bytes(raw()), "text/csv")).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["chat_display"][0]["text"], goal)
        self.assertEqual(app.bottom.button(key="confirm_fields").label, "确认字段与修正")
        self.assertGreater(len(app.main.dataframe), 0)
        app.bottom.button(key="clear_data").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.main.text_area), 0)
        self.assertEqual(app.bottom.text_area(key="prompt_draft").value, "")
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
        self.assertEqual(len(a.session_state["workspace"].raw),54600)
        self.assertEqual(a.session_state["workspace"].stage,"CORRECTIONS_PENDING")
        self.assertIsNone(a.session_state["workspace"].receipt)
        a.button(key="confirm_fields").click().run();a.button(key="approve_data").click().run()
        a.button(key="generate_dashboard").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.session_state["workspace"].stage,"DASHBOARD_READY")
        ws=a.session_state["workspace"]
        self.assertTrue(all(ws.portfolio.pages))
        last=ws.raw[ws.raw["报表日期"].eq(ws.raw["报表日期"].max())]
        expected=last["当前逾期天数"].astype(int).ge(30).mean()
        card=next(p for p in ws.portfolio.pages[0] if p.title=="DPD30+账户占比")
        self.assertAlmostEqual(card.data.iat[0,0],expected)
        revision = ws.filter_revision
        for question, count in [("每个部分进行一个简单的分析", 5), ("01-10部分都解读一下", 10),
                                ("帮我总结一下看板内容", 5)]:
            reply = self.ask_result(a, question)
            self.assertIn(f"{expected:.2%}", reply)
            self.assertIn(ws.portfolio.period, reply)
            for i in range(1, count+1):
                self.assertIn(f"**{i:02} ", reply)
            self.assertEqual(ws.filter_revision, revision)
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
        self.assertNotIn("undo_prompt", [b.key for b in a.button])

    def test_optimization_failure_preserves_original(self):
        a=self.app().run();a.text_area(key="prompt_draft").set_value("请分析数据").run()
        with patch("provider.request_json",side_effect=ValueError("模型不可用")):
            a.button(key="optimize_prompt").click().run()
        self.assertFalse(a.exception);self.assertEqual(a.text_area(key="prompt_draft").value,"请分析数据")
        self.assertNotIn("undo_prompt", [b.key for b in a.button])

    def test_unfamiliar_schema_can_confirm_and_generate_dashboard(self):
        import pandas as pd
        frame=pd.DataFrame({"项目组":["甲","乙","甲"],"支出":["10","20","30"]})
        a=self.app().run();a.file_uploader[0].set_value(("other.csv",csv_bytes(frame),"text/csv")).run()
        a.button(key="confirm_fields").click().run();self.assertFalse(a.exception)
        a.button(key="approve_data").click().run();a.button(key="generate_dashboard").click().run()
        self.assertFalse(a.exception)
        self.assertEqual(a.session_state["workspace"].portfolio.pages,[[],[],[],[],[]])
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
        with patch("risklens.ui.configured",return_value=True),patch("provider.request_json",return_value=advice), \
                patch("provider.request", side_effect=[response(calls=[("prepare_workflow",{"task":"correction"})]),response("已提出修正建议。")]):
            a.button(key="send_prompt").click().run()
        self.assertFalse(a.exception)
        w=a.session_state["workspace"]
        self.assertEqual(w.stage,"CORRECTIONS_PENDING");self.assertEqual(w.raw.iloc[0,0],"10");self.assertIsNone(w.receipt)
        a.button(key="confirm_fields").click().run()
        self.assertEqual(w.candidate.iloc[0,0],"12");self.assertIsNone(w.receipt)

    def test_filter_conversation_draft_apply_and_reset(self):
        app = self.app().run()
        for key in ["load_demo", "confirm_fields", "approve_data", "generate_dashboard"]:
            app.button(key=key).click().run()
        app.switch_page("ui_pages/dashboard.py").run()
        ws = app.session_state["workspace"]
        revision = ws.filter_revision
        app.button(key="toggle_filter_chat").click().run()
        self.assertFalse(app.exception)
        app.chat_input(key="filter_question").set_value("最近三个月，只看 M1 和 M2").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["filter_dialog"]["draft"]["months"], ["2026-09","2026-10","2026-11"])
        app.button(key="toggle_filter_chat").click().run()
        self.assertFalse(app.chat_input)
        app.button(key="toggle_filter_chat").click().run()
        self.assertTrue(app.button(key="apply_filter_chat"))
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json") as model, \
                patch("provider.request") as agent:
            agent.side_effect = [response(calls=[("prepare_workflow",{"task":"filter"})]),response("请核对。"),
                                  response(calls=[("prepare_workflow",{"task":"filter"})]),response("请核对。")]
            app.chat_input(key="filter_question").set_value("天空为什么是蓝色？").run()
            self.assertIn("服务范围", app.session_state["filter_dialog"]["history"][-1]["content"])
            agent.assert_not_called()
            self.assertTrue(app.session_state["filter_dialog"]["ready"])
            model.assert_not_called()
            model.return_value = {"changes":{"region":["不存在"]}}
            app.chat_input(key="filter_question").set_value("再选不存在的大区").run()
            self.assertFalse(app.session_state["filter_dialog"]["ready"])
            self.assertNotIn("apply_filter_chat", [b.key for b in app.button])
            model.return_value = {"changes":{"region":["华东"]}}
            app.chat_input(key="filter_question").set_value("改成华东").run()
            self.assertFalse(app.exception)
            payload = model.call_args.args[1]
            self.assertNotIn("account_id", str(payload))
            self.assertEqual(payload["current"]["stages"], ["M1","M2"])
            self.assertIn("最近三个月", str(payload["history"]))
            self.assertEqual(ws.filter_revision, revision)
            app.button(key="apply_filter_chat").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(model.call_count, 2)
        self.assertEqual(ws.filter_revision, revision + 1)
        self.assertEqual(ws.filters["region"], ["华东"])
        self.assertEqual(ws.filters["stages"], ["M1","M2"])
        self.assertEqual(len(ws.portfolio.pages), 5)
        for key, values in ws.filters.items():
            self.assertEqual(app.multiselect(key="filter_" + key + "_" + ws.content_hash[:12]).value, values)
        app.button(key="reset_dashboard_filters").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(ws.filters, {})
        self.assertNotIn("filter_dialog", app.session_state)

    def test_dashboard_filters_and_panel_interpretation_use_displayed_data(self):
        from risklens.metrics import bucket
        app = self.app().run()
        app.button(key="load_demo").click().run()
        app.button(key="confirm_fields").click().run()
        app.button(key="approve_data").click().run()
        app.button(key="generate_dashboard").click().run()
        app.switch_page("ui_pages/dashboard.py").run()
        ws = app.session_state["workspace"]
        frame = ws.approved_frame(ws.owner)
        month = sorted(frame.month.unique())[-1]
        app.multiselect(key="filter_months_" + ws.content_hash[:12]).set_value([month])
        app.multiselect(key="filter_stages_" + ws.content_hash[:12]).set_value(["M1", "M2"])
        self.button(app, "应用筛选").click().run()
        self.assertFalse(app.exception)
        expected = frame[frame.month.eq(month) & frame.closing_dpd.map(bucket).isin(["M1", "M2"])]
        metric = next(p for p in ws.portfolio.pages[0] if p.title == "合同数")
        self.assertEqual(metric.data.iat[0, 0], expected.account_id.nunique())
        button = next(b for b in app.button if str(b.key).startswith("interpret_"))
        with patch("provider.request_json", return_value={"analysis": "当前范围的合同数已核对。", "sources": ["profile"]}) as model:
            button.click().run()
            self.assertFalse(app.exception)
            payload = model.call_args.args[1]
            self.assertEqual(payload["filters"]["stages"], ["M1", "M2"])
            self.assertEqual(payload["rows"], [{"值": expected.account_id.nunique()}])
            self.assertIn("profile", {d["id"] for d in payload["knowledge_context"]["evidence"]})
            self.assertTrue(any("本次引用" in c.value for c in app.caption))

            self.assertEqual(payload["data_version"], ws.content_hash)
            self.assertEqual(payload["observation_month"], month)

        app.switch_page("ui_pages/dashboard.py").run()
        app.button(key="reset_dashboard_filters").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(ws.filters, {})
        self.assertEqual(app.multiselect(key="filter_months_" + ws.content_hash[:12]).value, [])
        restored = next(p for p in ws.portfolio.pages[0] if p.title == "合同数")
        self.assertEqual(restored.data.iat[0, 0], frame[frame.month.eq(month)].account_id.nunique())

    def test_panel_followups_keep_history_and_isolate_components_and_filters(self):
        from risklens.service import build_portfolio
        w = ready(); build_portfolio(w, "owner")
        app = self.app()
        app.session_state["workspace"] = w; app.session_state["owner"] = "owner"
        app.run(); app.switch_page("ui_pages/dashboard.py").run()
        buttons = [b.key for b in app.button if str(b.key).startswith("interpret_")]
        def reply(system, data, *args, **kwargs):
            return {"analysis": "初始解读", "sources": [d["id"] for d in data["knowledge_context"]["evidence"][:1]]}
        with patch("provider.request_json", side_effect=reply) as model:
            app.button(key=buttons[0]).click().run()
            first_payload = model.call_args.args[1]
            app.chat_input[0].set_value("这个指标如何计算？").run()
            self.assertFalse(app.exception)
            followup = model.call_args.args[1]
            self.assertEqual(followup["rows"], first_payload["rows"])
            self.assertEqual(followup["question"], "这个指标如何计算？")
            self.assertEqual(followup["conversation"], [{"role": "assistant", "content": "初始解读"}])
            app.chat_input[0].set_value("再解释一下刚才的口径").run()
            self.assertFalse(app.exception)
            self.assertEqual(model.call_count, 3)
            self.assertIn("这个指标如何计算？", str(model.call_args.args[1]["conversation"]))
            counts = [len(e.get("messages", [])) for e in app.session_state["panel_interpretations"].values()]
            self.assertEqual(counts, [4])
            # A malformed answer cannot become evidence in later turns.
            model.side_effect = None
            model.return_value = {"analysis": "", "sources": []}
            app.chat_input[0].set_value("失败的追问").run()
            self.assertFalse(app.exception)
            self.assertTrue(any("有效回答" in e.value for e in app.error))
            self.assertEqual(len(next(iter(app.session_state["panel_interpretations"].values()))["messages"]), 4)
            model.side_effect = reply
            app.switch_page("ui_pages/dashboard.py").run()
            app.button(key=buttons[1]).click().run()
            app.chat_input[0].set_value("这个组件有什么特点？").run()
            self.assertNotIn("这个指标如何计算", str(model.call_args.args[1]["conversation"]))
            self.assertNotEqual(model.call_args.args[1]["title"], first_payload["title"])
            app.switch_page("ui_pages/dashboard.py").run()
            month = sorted(w.approved_frame("owner").month.unique())[-1]
            app.multiselect(key="filter_months_" + w.content_hash[:12]).set_value([month])
            self.button(app, "应用筛选").click().run()
            app.button(key=buttons[0]).click().run()
            app.chat_input[0].set_value("筛选后呢？").run()
            self.assertEqual(model.call_args.args[1]["filters"]["months"], [month])
            self.assertNotIn("这个指标如何计算", str(model.call_args.args[1]["conversation"]))

    def test_knowledge_browser_queries_fields_quality_and_design_without_data(self):
        app = self.app().run()
        app.switch_page("ui_pages/dashboard.py").run()
        for question, title in [("本金未收", "未偿本金（元）字段定义"),
                                ("DPD缺失能填0吗", "DPD缺失与特殊码处理"),
                                ("五页看板设计思路", "五页看板的信息顺序与固定组件")]:
            app.text_input(key="knowledge_question").set_value(question).run()
            app.button(key="search_definition").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(title in m.value for m in app.markdown))
            self.assertTrue(any("来源：" in c.value for c in app.caption))

    def test_deselect_last_field_clears_form_and_context_without_losing_prompt(self):
        import pandas as pd
        app = self.app().run()
        frame = pd.DataFrame({"费用": [10], "渠道": ["甲"]})
        app.file_uploader[0].set_value(("fields.csv", csv_bytes(frame), "text/csv")).run()
        app.bottom.text_area(key="prompt_draft").set_value("保留这条草稿").run()
        revision = app.session_state["draft_revision"]
        key = "field_selection_" + str(revision)
        for rows, cells, expected in [
            ([0], [], ["c0"]), ([], [], []),
            ([0], [(1, "原字段")], ["c0", "c1"]), ([], [(1, "原字段")], ["c1"]),
            ([], [], []), ([1], [], ["c1"]), ([], [], []),
        ]:
            app.session_state[key] = {"selection": {"rows": rows, "columns": [], "cells": cells}}
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["selected_field_sources"], expected)
            self.assertEqual(any("正在针对" in c.value for c in app.bottom.caption), bool(expected))
            self.assertEqual(any(b.label == "提交选中字段纠错" for b in app.button), bool(expected))
            self.assertEqual(app.bottom.text_area(key="prompt_draft").value, "保留这条草稿")
            self.assertEqual(app.session_state["draft_revision"], revision)

    def test_selected_fields_correction_retains_other_fields_and_requires_confirmation(self):
        import pandas as pd
        frame = pd.DataFrame({"费用": ["10", "20"], "项目组": ["甲", "乙"], "说明项": ["a", "b"]})
        app = self.app().run()
        app.file_uploader[0].set_value(("fields.csv", csv_bytes(frame), "text/csv")).run()
        revision = app.session_state["draft_revision"]
        app.session_state["field_selection_" + str(revision)] = {"selection": {"rows": [0, 1], "columns": [], "cells": []}}
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_field_sources"], ["c0", "c1"])
        note_key = "field_correction_note_" + str(revision)
        self.button(app, "提交选中字段纠错").click().run()
        self.assertEqual(app.session_state["draft_revision"], revision)
        app.text_area(key=note_key).set_value("费用为数值，渠道实际是产品类别")
        before = app.session_state["field_draft"]["fields"][2].copy()
        advice = {"summary": "已更新所选字段", "fields": [
            {"source": "c0", "meaning": "数值费用", "kind": "numeric", "target": ""},
            {"source": "c1", "meaning": "产品类别", "kind": "category", "target": ""}], "questions": [], "cell_edits": []}
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json", return_value=advice) as model, \
                patch("provider.request", side_effect=[response(calls=[("prepare_workflow",{"task":"correction"})]),response("已提出修正建议。")]):
            self.button(app, "提交选中字段纠错").click().run()
            self.assertTrue(model.called, str(app.session_state["chat_display"]) + str([w.value for w in app.warning]))
            self.assertEqual(model.call_args.args[1]["selected_sources"], ["c0", "c1"])
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["field_draft"]["fields"][2], before)
        self.assertIsNone(app.session_state["workspace"].candidate)
        self.assertEqual(app.session_state["workspace"].stage, "CORRECTIONS_PENDING")
        self.assertEqual(app.session_state["selected_field_sources"], [])

    def test_selected_correction_rejects_changes_to_unselected_fields(self):
        import pandas as pd
        from risklens.advisor import initial_draft, advise_fields
        frame = pd.DataFrame({"费用": ["10"], "渠道": ["甲"]})
        draft = initial_draft(frame)
        response = {"summary": "修正", "fields": [{"source": "c1", "meaning": "不该改变", "kind": "text", "target": ""}], "cell_edits": []}
        with self.assertRaisesRegex(ValueError, "未选中"):
            advise_fields(frame, draft, "修正费用", lambda *a, **k: response, selected_sources=["c0"])

    def test_selected_fields_are_visible_in_composer_and_sent_with_chat(self):
        import pandas as pd
        app = self.app().run()
        app.file_uploader[0].set_value(("fields.csv", csv_bytes(pd.DataFrame({"费用": [10], "项目组": ["甲"]})), "text/csv")).run()
        revision = app.session_state["draft_revision"]
        app.session_state["field_selection_" + str(revision)] = {"selection": {"rows": [0], "columns": [], "cells": []}}
        app.run()
        self.assertTrue(any("正在针对" in item.value for item in app.bottom.caption))
        self.assertTrue(any("费用" in item.value for item in app.bottom.text))
        app.text_area(key="prompt_draft").set_value("这个字段的单位是元")
        with patch("risklens.ui.configured", return_value=True), patch("provider.request_json", return_value={"summary": "已核对", "fields": [], "cell_edits": []}) as model, \
                patch("provider.request", side_effect=[response(calls=[("prepare_workflow",{"task":"correction"})]),response("已提出修正建议。")]):
            app.button(key="send_prompt").click().run()
            self.assertEqual(model.call_args.args[1]["selected_sources"], ["c0"])
        self.assertFalse(app.exception)
        self.assertTrue(any("选中字段：费用" in m["text"] and "单位是元" in m["text"] for m in app.session_state["chat_display"]))
