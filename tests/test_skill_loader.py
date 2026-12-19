import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from risklens import skill_loader
from risklens.chart_planning import recommend, validate_plan
from risklens.chart_tools import run_chart, standalone
from risklens.main_chat import converse
from tests.consent_helper import agreed_app
from tests.test_release import ready
from tests.test_router import response


class SkillTests(unittest.TestCase):
    def test_catalog_lazy_body_and_allowlist(self):
        self.assertEqual(list(skill_loader.catalog()), ["report","card","chart"])
        with self.assertRaises(ValueError):
            skill_loader.instructions("../outside")
        with tempfile.TemporaryDirectory() as tmp, patch.object(skill_loader, "ROOT", Path(tmp).resolve()):
            for key, name in skill_loader.PACKAGES.items():
                folder = skill_loader.ROOT / name
                folder.mkdir()
                (folder/"SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: 示例\nmetadata:\n  title: {key}\n---\n",encoding="utf8")
            self.assertEqual(skill_loader.catalog()["card"]["title"],"card")
            with self.assertRaises(ValueError):
                skill_loader.instructions("card")
            path = skill_loader.ROOT / "credit-scorecard" / "SKILL.md"
            path.write_text(path.read_text(encoding="utf8") + "只读测试",encoding="utf8")
            self.assertIn("只读测试", skill_loader.instructions("card"))
            path.write_text("---\nname: other\n---\n错误",encoding="utf8")
            with self.assertRaises(ValueError):
                skill_loader.catalog()

    def test_context_scoped_per_model_request(self):
        ws = ready()
        for focus in ("report","card",None):
            model = Mock(return_value=response("可先核对分析范围。"))
            converse(ws,"owner","如何选择分析范围？",focus=focus,requester=model)
            system = model.call_args.args[0][0]["content"]
            for key in skill_loader.PACKAGES:
                self.assertEqual(skill_loader.instructions(key) in system, key == focus)
        model = Mock(return_value=response("可以按渠道比较。"))
        run_chart(ws,"owner","推荐图形，先不要画",[],model)
        self.assertIn(skill_loader.instructions("chart"),model.call_args.args[0][0]["content"])
        self.assertFalse(model.call_args.kwargs["tools"])

    def test_provider_payload_dynamic_plan_and_no_identifiers(self):
        ws = ready()
        frame = ws.approved_frame("owner")
        meta, source = standalone(frame)
        params = dict(type="line",dimension="观察月",y="未偿本金",metrics=["DPD30+本金占比"])
        result = {"plans":[{"params":params,"reason":"对照规模与风险率，分开显示金额和百分数。"}]}
        reply = response(json.dumps(result))
        reply.choices[0].finish_reason = "stop"
        with patch("provider._call",return_value=reply) as api:
            plans, reasons = recommend(meta,source,"规模增长是否伴随风险恶化？联系 00000000000",{},"owner")
            messages = api.call_args.args[0]
            self.assertTrue(api.call_args.kwargs["json_mode"])
            self.assertIn(skill_loader.instructions("chart"),messages[0]["content"])
            payload = json.loads(messages[1]["content"])
            self.assertIn("风险恶化",payload["分析目的"])
            self.assertNotIn("00000000000",messages[1]["content"])
            self.assertNotIn("account_id",messages[1]["content"])
            stats = payload["月度汇总"]["指标分布"]
            self.assertEqual(stats["未偿本金"]["最大"],frame.closing_principal_balance.sum())
            self.assertTrue(stats["DPD30+本金占比"]["百分数"])
            self.assertEqual(list(plans.values()),[params])
            self.assertIn("风险率",next(iter(reasons.values())))

    def test_reject_unknown_fields_missing_axes_and_code(self):
        meta,source = standalone(ready().candidate)
        p = dict(type="line",dimension="观察月",y="客户数",metrics=["未偿本金"])
        req = dict(kind="line",dual=True,metrics=["客户数","未偿本金"])
        validate_plan(p,meta,source,req)
        for change in (dict(type="bar"),dict(metrics=[]),dict(code="x"),dict(y="原表明细"),
                       dict(metrics=["合同数"]),dict(dimension="不存在"),dict(metrics=[{}])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_plan({**p,**change},meta,source,req)

    def test_business_question_waits_for_confirmation(self):
        plan = dict(type="line",dimension="观察月",y="未偿本金",metrics=["DPD30+本金占比"])
        reason = "金额和风险率分别使用左右轴。"
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch(
                "provider.request_json",return_value={"plans":[{"params":plan,"reason":reason}]}) as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"],state["workspace"] = "owner",ready()
            app.run()
            app.button(key="pick_chart").click().run()
            self.assertNotIn("skill_option_chart_pick", [r.key for r in app.bottom.radio])
            self.assertNotIn("chart_generate", [b.key for b in app.button])
            q = "我想知道最近几个月资产规模增长是否伴随着风险恶化，应该怎么分析？"
            app.text_area(key="prompt_draft").set_value(q)
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(model.call_args.args[1]["分析目的"],q)
            self.assertFalse(app.get("plotly_chart"))
            pick = app.bottom.radio(key="skill_option_chart_pick")
            self.assertIn(reason,pick.proto.captions)
            self.assertNotIn(reason,state["chat_display"][-1]["text"])
            self.assertNotIn("chart_generate", [b.key for b in app.button])
            pick.set_value(pick.options[0]).run()
            app.button(key="chart_generate").click().run()
            self.assertEqual(state["skill_outputs"]["chart"]["params"],plan)
            model.assert_called_once()

    def test_same_metrics_different_goals_and_no_default_chart_in_format(self):
        from risklens.chart_planning import FORMAT
        self.assertNotIn('"type":', FORMAT)
        meta, source = standalone(ready().candidate)
        requested = {"metrics":["客户数","未偿本金"]}
        relation = dict(type="scatter",dimension="渠道",x="客户数",y="未偿本金")
        comparison = dict(type="bar",dimension="渠道",y="客户数",metrics=["未偿本金"])
        for goal,p in [("观察两项指标的关系",relation),("比较各渠道的客户规模和余额",comparison)]:
            with patch("provider.request_json",return_value={"plans":[{"params":p,"reason":goal}]}) as model:
                plans, _ = recommend(meta,source,goal,requested,"owner")
                self.assertEqual(list(plans.values()),[p])
                payload = model.call_args.args[1]
                self.assertEqual(payload["分析目的"],goal)
                self.assertNotIn("参考方案",payload)

    def test_example_does_not_lock_chart_or_preselect_result(self):
        variants = [
            dict(type="scatter",dimension="渠道",x="客户数",y="未偿本金"),
            dict(type="line",dimension="观察月",y="客户数",metrics=["未偿本金"]),
            dict(type="bar",dimension="渠道",y="客户数",metrics=["未偿本金"]),
        ]
        proposals = {"plans":[{"params":p,"reason":"用于比较两项指标。"} for p in variants]}
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), patch(
                "provider.request_json",return_value=proposals) as model:
            app = agreed_app(self,30).run()
            state = app.session_state
            state["owner"],state["workspace"] = "owner",ready()
            app.run()
            app.button(key="pick_chart").click().run()
            app.text_area(key="prompt_draft").set_value("上次举例用了气泡图，这次想分析客户数和未偿本金，给我几个方案。")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertIsNone(model.call_args.args[1]["用户指定"]["kind"])
            self.assertEqual(len(app.bottom.radio(key="skill_option_chart_pick").options),3)
            self.assertNotIn("chart_generate", [b.key for b in app.button])
            self.assertNotIn("skill_outputs",state)
