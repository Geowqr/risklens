"""Report edits must update only current preview annotations and matching exports."""
import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile
from xml.etree import ElementTree

from tests.consent_helper import agreed_app

from risklens.main_chat import converse
from risklens.report_edit import revise, changes_by_month, latest_conflicts
from risklens.service import build_portfolio
from risklens.skill_report import generate, CHAPTERS
from tests.test_release import ready
from tests.test_router import response


def batch(*entries, scope="selected"):
    return {"scope":scope,"edits":[{"id":k,"text":v} for k,v in entries]}


class ReportEditTests(unittest.TestCase):
    def test_opposite_trends_are_separate(self):
        import pandas as pd
        result=changes_by_month([{"观察月":"2026-10","逾期账户率":"9.60%","DPD30+":"5.46%"},
                                 {"观察月":"2026-11","逾期账户率":"10.00%","DPD30+":"4.92%"}])
        self.assertEqual(result[0]["逾期账户率"],"上升")
        self.assertEqual(result[0]["DPD30+"],"下降")
        table=pd.DataFrame({"观察月":["2026-10","2026-11"],"逾期账户率":["9.60%","10.00%"],
                            "DPD30+账户占比":["5.46%","4.92%"]})
        self.assertEqual(latest_conflicts("逾期账户率、DPD30+账户占比在11月均回落",table),["逾期账户率实际上升"])
        self.assertFalse(latest_conflicts("逾期账户率上升，DPD30+账户占比回落。",table))
        self.assertFalse(latest_conflicts("逾期账户率在10月下降。",table))

    def setUp(self):
        self.ws=ready()
        opts=dict(end="2026-11", span="最近一个月",kind="月度报告",use="业务复盘",
                  fmt="Word + HTML",stages=[],dimensions=["channel"],chapters=CHAPTERS[:2])
        self.report=generate(self.ws.candidate, opts, "全部资产")
        self.report.update(artifact=self.ws.artifact_id,scope="全部资产",title="贷后风控分析报告")

    def test_preview_and_exports(self):
        original=self.report["sections"][0][1]
        edits=batch(("R01",original+"\n\n解读：分析 <甲> & 乙"), ("R02","规模说明"),scope="all")
        result=revise(self.report,edits)
        self.assertEqual(result["sections"][0][1].count(original),1)
        self.assertEqual(result["comments"]["R01"],"分析 <甲> & 乙")
        self.assertIs(result["sections"][1][2],self.report["sections"][1][2])
        self.assertIn("分析 &lt;甲&gt; &amp; 乙",result["files"]["贷后风控分析报告.html"].decode())
        doc=ZipFile(BytesIO(result["files"]["贷后风控分析报告.docx"]))
        self.assertIn("分析 <甲> & 乙","".join(ElementTree.fromstring(doc.read("word/document.xml")).itertext()))
        updated=revise(result,batch(("R02","重写说明")))
        self.assertNotIn("规模说明",updated["sections"][1][1])
        self.assertEqual(updated["sections"][0][1],result["sections"][0][1])
        removed=revise(updated,batch(("R02","")))
        self.assertEqual(removed["sections"][1][1],self.report["sections"][1][1])

    def test_reject_incomplete_wrong_section_and_unsupported_values(self):
        for args in (batch(("R01","说明"),scope="all"),batch(("D1.1","解释")),
                     batch(("R01","第一段"),("R01","第二段")),batch(("R01","真实"),("R02","占比 99.99%"))):
            with self.assertRaises(ValueError):
                revise(self.report,args)
            self.assertNotIn("comments",self.report)

    def test_no_edits_outside_preview_or_on_stale_data(self):
        for preview,artifact in [(False,self.ws.artifact_id),(True,"expired")]:
            model=Mock(return_value=response("可以解释。"))
            converse(self.ws,"owner","普通问答",requester=model,focus="report",report_preview=preview,
                     report={**self.report,"artifact":artifact})
            self.assertNotIn("edit_report",[t["function"]["name"] for t in model.call_args.kwargs["tools"]])

    def test_main_chat_writes_to_open_preview_and_undo(self):
        build_portfolio(self.ws,"owner")
        self.enterContext(patch("risklens.online_judge.ask",return_value={
            "scores":dict(task=4,tools=4,facts=4,domain=4,quality=4),
            "issues":[],"summary":"已核验报告章节"}))
        with patch("provider.settings", return_value={"MODEL_API_KEY":"fake"}), patch("provider.request") as model:
            app=agreed_app(self, 30).run()
            state=app.session_state
            state["owner"]="owner"
            state["workspace"]=self.ws
            state["skill_result"]=("report",self.ws.artifact_id)
            state["task_skill"]="report"
            state["skill_outputs"]={"report":self.report}
            app.run()
            model.side_effect=[response(calls=[("read_report",{})]),
                               response(calls=[("edit_report",batch(("R01","解读一"),("R02","解读二"),scope="all"))])]
            app.text_area(key="prompt_draft").set_value("补充各部分的说明")
            with patch("streamlit.spinner",side_effect=AssertionError("main spinner")):
                app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            result=state["skill_outputs"]["report"]
            self.assertEqual(result["comments"],{"R01":"解读一","R02":"解读二"})
            app.button(key="toggle_report").click().run()
            self.assertIn("解读二",[t.value for t in app.text])
            self.assertNotIn("updated_report",state["chat_display"][-1])
            self.assertIn("全部 2 章",state["chat_display"][-1]["text"])
            self.assertNotIn("解读一",state["chat_display"][-1]["text"])
            self.assertFalse(app.button(key="send_prompt").disabled)
            app.button(key="undo_report_edit").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(state["skill_outputs"]["report"]["comments"],{})
            self.assertEqual(state["skill_outputs"]["report"]["files"]["贷后风控分析报告.html"],
                             self.report["files"]["贷后风控分析报告.html"])

    def test_local_formula_chart_and_undo(self):
        with patch("provider.settings", return_value={"MODEL_API_KEY":""}), patch("provider.request") as model:
            app=agreed_app(self, 30).run()
            state=app.session_state
            state["owner"]="owner"
            state["workspace"]=self.ws
            state["skill_result"]=("report",self.ws.artifact_id)
            state["task_skill"]="report"
            state["skill_outputs"]={"report":revise(self.report,batch(("R01","已有解读")))}
            app.run()
            for question in ("把必要的公式补充进报告里","在必要数据部分加入相关的统计图表"):
                app.text_area(key="prompt_draft").set_value(question)
                app.button(key="send_prompt").click().run()
                self.assertFalse(app.exception)
                reply = state["chat_display"][-1]["text"]
                self.assertIn("计算公式" if "公式" in question else "统计图", reply)
                self.assertIn("原解读和表格已保留", reply)
                self.assertIn(reply, [m.value for m in app.markdown])
            report=state["skill_outputs"]["report"]
            self.assertTrue(report.get("plots"),state["chat_display"][-1]["text"])
            self.assertEqual(report["comments"],{"R01":"已有解读"})
            app.button(key="toggle_report").click().run()
            self.assertTrue(any("计算公式" in t.value for t in app.text))
            html=report["files"]["贷后风控分析报告.html"].decode()
            self.assertIn("<figure",html)
            self.assertIn("计算公式",html)
            self.assertTrue(app.get("echarts_chart"))
            app.button(key="undo_report_edit").click().run()
            after=state["skill_outputs"]["report"]["files"]["贷后风控分析报告.html"].decode()
            self.assertNotIn("<figure",after)
            self.assertIn("计算公式",after)
            model.assert_not_called()

    def test_control_markup_is_not_a_tool(self):
        answer,_=converse(self.ws,"owner","请解释报告",requester=Mock(return_value=response(
            '<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="search_knowledge">')),report=self.report,
            report_preview=True,focus="report")
        self.assertNotIn("DSML", answer["text"])
        self.assertNotIn("updated_report",answer)
        self.assertEqual(answer["traces"],[])

    def test_local_additions_are_scoped_and_idempotent(self):
        from risklens.report_additions import requested, enhance
        for q in ("不要添加图表", "如何补充公式？", "如果添加公式", "仅在聊天中添加图表", "给看板添加图表"):
            self.assertFalse(requested(q))
        q = "请给第 02 章添加公式和统计图表"
        result = enhance(self.report, q, requested(q))["updated_report"]
        self.assertEqual(result["features"], {"R02":["chart","formula"]})
        self.assertNotIn("updated_report", enhance(result, q, requested(q)))
        later = revise(result, batch(("R02","补充说明")))
        self.assertIn("<figure", later["files"]["贷后风控分析报告.html"].decode())
        self.assertIn("计算公式", later["sections"][1][1])

    def test_report_navigation_and_live_phrases(self):
        from risklens.report_additions import requested, chapter_ids
        self.assertEqual(requested("请在合适的位置配图并补上计算公式"), {"chart","formula"})
        self.assertEqual(chapter_ids("第01、02章加公式", []), {"R01","R02"})
        self.assertEqual(chapter_ids("第三章绘图", []), {"R03"})
        for q in ("为什么一要求加公式、绘图就出错？", "先别画图", "只在对话中列出公式"):
            self.assertFalse(requested(q))
        with patch("provider.settings", return_value={"MODEL_API_KEY":"fake"}), patch("provider.request") as model:
            app = agreed_app(self, 30).run()
            links = [p.proto.label for p in app.sidebar.get("page_link")]
            self.assertEqual(links[links.index("分析看板")+1], "分析报告")
            app.switch_page("ui_pages/report.py").run()
            self.assertFalse(app.exception)
            self.assertTrue(app.info)
            app.switch_page("ui_pages/home.py").run()
            state = app.session_state
            state["owner"] = "owner"
            state["workspace"] = self.ws
            state["skill_result"] = ("report",self.ws.artifact_id)
            state["task_skill"] = "report"
            state["skill_outputs"] = {"report":revise(self.report,batch(("R01","已有解读")))}
            app.run()
            for question, expected in (("对应内容补充必要公式","计算公式"),("对关键指标绘制统计图。","统计图")):
                app.text_area(key="prompt_draft").set_value(question)
                app.button(key="send_prompt").click().run()
                self.assertFalse(app.exception)
                self.assertIn(expected, state["chat_display"][-1]["text"])
            model.assert_not_called()
            files = state["skill_outputs"]["report"]["files"]
            self.assertEqual(app.button(key="toggle_report").label, "展开")
            self.assertFalse(app.get("echarts_chart"))
            for page in ("report","home"):
                app.switch_page(f"ui_pages/{page}.py").run()
                if page == "home":
                    app.button(key="toggle_report").click().run()
                    self.assertEqual(app.button(key="toggle_report").label, "收起")
                self.assertFalse(app.exception)
                self.assertIn("已有解读",[t.value for t in app.text])
                self.assertTrue(any("计算公式" in t.value for t in app.text))
                self.assertTrue(app.get("echarts_chart"))
                self.assertEqual(state["skill_outputs"]["report"]["files"], files)
            app.button(key="toggle_report").click().run()
            self.assertFalse(app.get("echarts_chart"))

    def test_retry_returns_clean_chinese(self):
        from risklens.chat import unreadable
        for broken in ("&lt;｜｜DSML｜｜ calls&gt;", "<tool_call>", "数据\ufffd", "锟斤拷", "", None):
            self.assertTrue(unreadable(broken))
        normal = "按月末快照统计，跨月不累加余额。"
        model = Mock(side_effect=[response("<｜｜DSML｜｜ calls>"), response(normal)])
        answer,_ = converse(self.ws,"owner","解释资产规模",requester=model,
                            report=self.report,report_preview=True,focus="report")
        self.assertEqual(answer["text"], normal)
        self.assertEqual(model.call_count, 2)
        self.assertFalse(unreadable("占比 = 分子 ÷ 分母 × 100%"))
        with self.assertRaisesRegex(ValueError, "异常字符"):
            revise(self.report,batch(("R01","<｜｜DSML｜｜ calls>")))
