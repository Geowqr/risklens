import unittest
from unittest.mock import patch

import pandas as pd

from risklens.chart_style import apply_style, PALETTES, settings
from risklens.chart_tools import make_plot, standalone, html_plot, TYPES
from tests.consent_helper import agreed_app
from tests.test_chart_tools import dual_plans
from tests.test_release import ready


class ChartStyleTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(dict(
            account_id=["a","b","c"], customer_id=["1","1","2"],
            channel=["甲","乙","丙"], month=["2026-03"]*3, currency=["CNY"]*3,
            closing_principal_balance=[10000,2500000,3200000], closing_dpd=[0,31,5]))
        _, self.source = standalone(self.df)
        self.style = dict(settings({}), theme="液态玻璃", labels="显示")
        self.p = dict(type="bar", dimension="渠道", y="未偿本金")

    def render(self, params, **changes):
        plot = make_plot(params,self.source)
        return apply_style(plot,params,{**self.style,**changes})

    def test_scaled_labels_only_and_percent_axis(self):
        p = dict(self.p,metrics=["DPD30+本金占比"])
        plot = self.render(p,unit="万")
        bar, line = plot["fig"].data
        self.assertEqual(bar.textposition,"outside")
        self.assertEqual(set(bar.text),{"1万","250万","320万"})
        self.assertEqual(set(line.text),{"0.00%","100.00%"})
        self.assertEqual(list(bar.y),list(plot["data"]["未偿本金"]))
        self.assertEqual(set(self.render(p)["fig"].data[0].text),{"0百万","2百万","3百万"})
        self.assertIn("#0D1025",html_plot(plot,False))
        self.assertEqual(self.render(p,labels="隐藏")["fig"].data[0].textposition,"none")

    def test_palettes_and_supported_types(self):
        for theme in [*PALETTES,"自定义"]:
            for kind in TYPES:
                p = dict(self.p,type=kind)
                if kind=="bubble":
                    p.update(x="合同数",size="未偿本金",y="DPD30+账户占比")
                with self.subTest(kind=kind,theme=theme):
                    plot = self.render(p,theme=theme,unit="百万")
                    self.assertIn("Plotly.newPlot",html_plot(plot,False))
        with self.assertRaises(ValueError):
            self.render(self.p,theme="自定义",primary="bad")

    def test_incompatible_dimensions_and_units(self):
        for changes in [dict(type="pie",y="客户数"),dict(type="pie",dimension="观察月"),
                        dict(type="heatmap",metrics=["合同数"]),dict(type="bubble")]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                make_plot({**self.p,**changes},self.source,validate_only=True)

    def test_restyle_without_model_or_new_approval(self):
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch(
                "provider.request_json",return_value=dual_plans("渠道")) as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"], state["workspace"] = "owner", ready()
            app.run()
            app.button(key="pick_chart").click().run()
            app.button(key="chart_recommend").click().run()
            pick = app.radio(key="skill_option_chart_pick")
            pick.set_value(pick.options[1]).run()
            app.selectbox(key="skill_option_chart_theme").select("液态玻璃").run()
            app.radio(key="skill_option_chart_labels").set_value("显示").run()
            app.button(key="chart_generate").click().run()
            self.assertFalse(app.exception)
            before = state["skill_outputs"]["chart"]
            self.assertEqual(before["style"]["theme"],"液态玻璃")
            app.button(key="toggle_report").click().run()
            app.selectbox(key="skill_option_chart_theme").select("自定义").run()
            app.color_picker(key="skill_option_chart_primary").set_value("#009955").run()
            app.selectbox(key="skill_option_chart_unit").select("万").run()
            app.button(key="apply_chart_style").click().run()
            self.assertFalse(app.exception)
            after = state["skill_outputs"]["chart"]
            self.assertEqual(after["params"],before["params"])
            self.assertEqual(after["style"]["primary"].lower(),"#009955")
            self.assertTrue(after["plot"]["data"].equals(before["plot"]["data"]))
            self.assertNotEqual(before["files"],after["files"])
            self.assertEqual(set(after["plot"]["fig"].data[1].text),{"2万"})
            model.assert_called_once()

    def test_format_before_planning_and_after_drawing(self):
        plans = {"plans":[{"params":dict(self.p,metrics=["DPD30+本金占比"]),"reason":"对照本金和风险。"}]}
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch(
                "provider.request_json",return_value=plans) as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"],state["workspace"] = "owner",ready()
            app.run()
            app.button(key="pick_chart").click().run()
            def option(name):
                return app.selectbox(key="skill_option_chart_"+name)
            def send(text):
                app.text_area(key="prompt_draft").set_value(text)
                app.button(key="send_prompt").click().run()
                self.assertFalse(app.exception)
            self.assertEqual((option("percent_digits").value,option("digits").value),(2,0))
            send("金额用万，百分比保留一位小数")
            self.assertNotIn("chart_generate",[b.key for b in app.button])
            app.button(key="chart_recommend").click().run()
            self.assertNotIn("chart_generate",[b.key for b in app.button])
            pick = app.radio(key="skill_option_chart_pick")
            pick.set_value(pick.options[0]).run()
            app.radio(key="skill_option_chart_labels").set_value("显示").run()
            app.button(key="chart_generate").click().run()
            before = state["skill_outputs"]["chart"]
            self.assertEqual(before["style"]["unit"],"万")
            self.assertEqual(before["style"]["percent_digits"],1)
            send("金额用百万，百分比保留三位小数，其他数值保留两位")
            after = state["skill_outputs"]["chart"]
            self.assertEqual(after["style"]["unit"],"百万")
            self.assertEqual(after["style"]["digits"],2)
            self.assertTrue(all(t.endswith(".000%") for t in after["plot"]["fig"].data[1].text))
            self.assertTrue(after["plot"]["data"].equals(before["plot"]["data"]))
            self.assertNotEqual(after["files"],before["files"])
            app.button(key="toggle_report").click().run()
            self.assertEqual(option("percent_digits").value,3)
            self.assertEqual(option("unit").value,"百万")
            option("percent_digits").select(0).run()
            self.assertEqual(state["skill_outputs"]["chart"]["style"]["percent_digits"],0)
            model.assert_called_once()
