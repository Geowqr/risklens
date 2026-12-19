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


def dual_plans(dim):
    return {"plans":[{"params":dict(type=k, dimension=dim, y="客户数", metrics=["未偿本金"]),
                      "reason":"左右轴对照两项指标。" if k=="line" else "用柱高区分客户规模。"}
                     for k in ("line","bar")]}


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
            with patch("provider.request_json",return_value={"plans":[{"params":{k:v for k,v in BUBBLE.items() if k!="color"},"reason":"气泡面积用于补充余额信息。"}]}):
                app.button(key="chart_recommend").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.get("plotly_chart"))
            self.assertNotIn("chart_generate", [b.key for b in app.button])
            pick = app.radio(key="skill_option_chart_pick")
            pick.set_value(pick.options[0]).run()
            app.button(key="chart_generate").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.get("plotly_chart"),state["chat_display"][-1])
            model.return_value=call(**{**BUBBLE,"color":"#AABBCC"})
            app.text_area(key="prompt_draft").set_value("改成浅蓝色")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertIn("bubble",[m for m in model.call_args.args[0] if m["role"]=="user"][-1]["content"])
            self.assertEqual(state["skill_outputs"]["chart"]["params"]["color"],"#AABBCC")


    def test_dual_recommendation_and_selection(self):
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch("provider.request_json",return_value=dual_plans("渠道")) as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"]="owner"
            state["workspace"]=self.ws
            app.run()
            app.button(key="pick_chart").click().run()
            app.multiselect(key="skill_option_chart_metrics").set_value(["客户数","未偿本金"]).run()
            app.button(key="toggle_report").click().run()
            self.assertFalse(app.bottom.radio)
            app.button(key="toggle_report").click().run()
            self.assertEqual(app.bottom.multiselect(key="skill_option_chart_metrics").value,["客户数","未偿本金"])
            app.button(key="chart_recommend").click().run()
            self.assertFalse(app.exception)
            self.assertNotIn("skill_outputs",state)
            self.assertEqual(state["chat_display"][-1]["text"],"已在下方统计绘图卡片中推荐方案，请选择后点击「生成统计图」。")
            radio = app.bottom.radio(key="skill_option_chart_pick")
            self.assertIn("双轴折线图",radio.options[0])
            self.assertIn("左右轴",radio.proto.captions[0])
            self.assertIn("柱高",radio.proto.captions[1])
            for index, kind in enumerate(("scatter","bar")):
                app.text_area(key="prompt_draft").set_value(("第一个方案","第二个方案")[index])
                app.button(key="send_prompt").click().run()
                self.assertFalse(app.exception)
                chart = state["skill_outputs"]["chart"]
                left, right = chart["plot"]["fig"].data
                self.assertEqual((left.type,left.name,right.name,right.yaxis),(kind,"客户数","未偿本金","y2"))
                self.assertIn(b"Plotly.newPlot",chart["files"]["统计图.html"])
            model.assert_called_once()

    def test_vintage_chart(self):
        import pandas as pd
        df = pd.DataFrame(dict(account_id=["A","A","B"], month=["2026-01","2026-02","2026-02"],
                               origination_month=["2026-01","2026-01","2026-02"], closing_dpd=[0,30,0]))
        _, load = standalone(df)
        plot = make_plot(dict(type="line",dimension="MOB",y="累计DPD30+"),load)
        self.assertEqual(len(plot["fig"].data),2)
        self.assertEqual(list(plot["fig"].data[0].x),[0,1])
        self.assertEqual(list(plot["fig"].data[0].y),[0,1])

    def test_demo_chart_flow(self):
        import numpy as np
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch("provider.request_json",return_value=dual_plans("观察月")):
            app = agreed_app(self,60).run()
            state = app.session_state
            for key in ("load_demo","confirm_fields","approve_data","pick_chart"):
                app.button(key=key).click().run()
                self.assertFalse(app.exception)
            frame = state["workspace"].approved_frame(state["owner"])
            self.assertEqual(len(frame),54600)
            app.text_area(key="prompt_draft").set_value("绘制账龄曲线")
            app.button(key="send_prompt").click().run()
            vintage = state["skill_outputs"]["chart"]["plot"]
            self.assertEqual(len(vintage["fig"].data),13)
            self.assertEqual(list(vintage["fig"].data[0].x),list(range(13)))
            cohort = frame[frame.origination_month.eq(frame.month.min())]
            self.assertAlmostEqual(vintage["fig"].data[0].y[-1],
                                   cohort.groupby("account_id").closing_dpd.max().ge(30).mean())
            app.text_area(key="prompt_draft").set_value("指标为客户数、未偿本金，请推荐两种合适的统计图和指标搭配，先不要绘制。")
            app.button(key="send_prompt").click().run()
            self.assertIs(state["skill_outputs"]["chart"]["plot"],vintage)
            grouped = frame.groupby("month")
            for i in (0,1):
                if i:
                    app.button(key="toggle_report").click().run()
                pick = app.bottom.radio(key="skill_option_chart_pick")
                pick.set_value(pick.options[i]).run()
                app.button(key="chart_generate").click().run()
                self.assertFalse(app.exception)
                traces = state["skill_outputs"]["chart"]["plot"]["fig"].data
                np.testing.assert_array_equal(traces[0].y,grouped.customer_id.nunique())
                np.testing.assert_allclose(traces[1].y,grouped.closing_principal_balance.sum())

    def test_retry_retains_both_axes(self):
        args = dict(type="line",dimension="观察月",y="客户数")
        mock = Mock(side_effect=[call(**args),call(**args,metrics=["未偿本金"])])
        reply = run_chart(self.ws,"owner","请绘制客户数、未偿本金双轴折线图",[],mock)
        self.assertIn("error",reply["traces"][0]["result"])
        self.assertIn("receipt",reply["traces"][1]["result"])
        self.assertIn("双轴折线图",reply["text"])
        self.assertEqual(len(reply["chart"]["plot"]["fig"].data),2)
