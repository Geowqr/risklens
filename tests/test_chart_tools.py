import unittest
from unittest.mock import Mock, patch

from risklens.chart_tools import TYPES, make_plot, standalone, run_chart
from risklens.main_chat import converse
from risklens.skill_report import generate, CHAPTERS
from tests.test_release import ready
from tests.test_router import response
from tests.consent_helper import agreed_app


BUBBLE = dict(type="bubble",dimension="渠道",x="合同数",y="DPD30+账户占比",size="未偿本金",color="#008877")


def call(**args):
    return response(calls=[("create_chart",args)])


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.ws = ready()

    def test_types(self):
        _, load = standalone(self.ws.candidate)
        for kind in TYPES:
            args = BUBBLE if kind=="bubble" else dict(type=kind,dimension="渠道",y="合同数")
            plot = make_plot(args,load)
            self.assertEqual(len(plot["data"]),2)
            if kind=="bubble":
                self.assertEqual(list(plot["fig"].data[0].y),[0,100])
                self.assertEqual(list(plot["fig"].data[0].marker.size),[20000,20000])
        for change in (dict(color="bad"),dict(y="虚构值"),dict(dimension="电话"),dict(start="2000-01")):
            with self.assertRaises(ValueError):
                make_plot({**BUBBLE,**change},load)

    def test_report_and_rejection(self):
        options = dict(end="2026-11",span="最近一个月",kind="月度报告",use="业务复盘",
                       fmt="HTML",stages=[],dimensions=["channel"],chapters=CHAPTERS[:5])
        report = generate(self.ws.candidate,options,"测试")
        report.update(artifact=self.ws.artifact_id,scope="测试")
        def turn(model):
            return converse(self.ws,"owner","客群画像绘制气泡图",report=report,focus="report",
                            report_preview=True,requester=model)[0]
        mock = Mock(return_value=call(**BUBBLE,chapter="R05"))
        updated = turn(mock)["updated_report"]
        self.assertEqual([t["function"]["name"] for t in mock.call_args.kwargs["tools"]],["create_chart"])
        self.assertEqual(updated["sections"],report["sections"])
        self.assertIn(b"Plotly.newPlot",next(iter(updated["files"].values())))
        wrong = Mock(side_effect=[call(**BUBBLE,chapter="R02"),response(calls=[("edit_report",{})]),response("已绘制")])
        failed = turn(wrong)
        self.assertNotIn("updated_report",failed)
        self.assertIn("保持不变",failed["text"])

    def test_recommend(self):
        mock = Mock(return_value=response("可以选择柱状图比较渠道。"))
        reply = run_chart(self.ws,"owner","先推荐，不要绘制",[],mock)
        self.assertNotIn("chart",reply)
        self.assertFalse(mock.call_args.kwargs["tools"])

    def test_report_image_followup(self):
        options = dict(end="2026-11",span="最近一个月",kind="月度报告",use="业务复盘",
                       fmt="HTML",stages=[],dimensions=["channel"],chapters=CHAPTERS[:5])
        report = generate(self.ws.candidate,options,"测试")
        report.update(artifact=self.ws.artifact_id,scope="测试")
        scatter = dict(type="scatter",chapter="R05",dimension="渠道",x="DPD30+账户占比",y="合同数")
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}),patch("provider.request") as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"]="owner"
            state["workspace"]=self.ws
            state["task_skill"]="report"
            state["skill_result"]=("report",self.ws.artifact_id)
            state["skill_outputs"]={"report":report}
            app.run()
            for q in ("散点图（推荐）：横轴为组内 DPD30+ 账户占比，纵轴为合同数","把图片插入报告"):
                model.side_effect=[response("没有工具"),call(**scatter)]
                app.text_area(key="prompt_draft").set_value(q)
                app.button(key="send_prompt").click().run()
                self.assertFalse(app.exception)
                self.assertTrue(state["report_open"])
                self.assertTrue(app.get("plotly_chart"))
                self.assertEqual(state["skill_outputs"]["report"]["chart_specs"]["R05"],scatter)

    def test_skill_ui(self):
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}),patch("provider.request") as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"]="owner"
            state["workspace"]=self.ws
            app.run()
            app.button(key="pick_chart").click().run()
            self.assertFalse(app.exception)
            app.selectbox(key="skill_option_chart_kind").select("bubble").run()
            model.return_value=response("可选气泡图。")
            app.button(key="chart_recommend").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("plotly_chart"))
            model.return_value=call(**BUBBLE)
            app.button(key="chart_generate").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.get("plotly_chart"),state["chat_display"][-1])
            model.return_value=call(**{**BUBBLE,"color":"#AABBCC"})
            app.text_area(key="prompt_draft").set_value("改成浅蓝色")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertIn("#008877",[m for m in model.call_args.args[0] if m["role"]=="user"][-1]["content"])
            self.assertEqual(state["skill_outputs"]["chart"]["params"]["color"],"#AABBCC")
