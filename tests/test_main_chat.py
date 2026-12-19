"""Model-first routing across all Streamlit conversation surfaces."""
import unittest
from unittest.mock import Mock, patch

from tests.consent_helper import agreed_app

from risklens.main_chat import converse
from risklens.router import route
from risklens.knowledge import retrieve
from risklens.service import build_portfolio
from risklens.workflow import Workspace
from tests.test_router import response
from tests.test_release import raw, ready, plan


class MainChatTests(unittest.TestCase):
    def test_exact_field_names_are_resolved_without_guessing(self):
        from risklens.advisor import initial_draft
        w = Workspace(raw(), "owner")
        model = Mock(side_effect=[response(calls=[
            ("inspect_fields", {"operation":"distinct","sources":["统计账期"]}),
            ("inspect_fields", {"operation":"distinct","sources":["统计"]})]), response("完成。")])
        reply,_ = converse(w,"owner","有几种取值？",draft=initial_draft(w.raw),requester=model)
        self.assertEqual(reply["field_sources"],["c2"])
        self.assertIn("error",reply["traces"][1]["result"])

    def test_review_scope_and_options_expire_with_artifact(self):
        from risklens.skill_view import active_config
        w=ready()
        token=("report",w.artifact_id)
        opts={"chapters":["01","03"],"span":"近三个月","start":"旧月份"}
        session={"task_skill":"report","active_options":(token,opts),
                 "skill_review":(token,opts,"已选范围")}
        info=active_config(session,w)
        self.assertEqual(info["scope"],"已选范围")
        self.assertEqual(info["chapter_count"],2)
        self.assertNotIn("start",info["options"])
        self.assertIn("start",opts)
        session["active_options"]=(("report","old"),opts)
        self.assertIsNone(active_config(session,w))

    def test_filter_claim_needs_tool_but_reading_current_filter_does_not(self):
        w=ready()
        build_portfolio(w,"owner",{"region":["华东"]})
        model=Mock(side_effect=[response("已更新筛选条件。"),
                                response(calls=[("prepare_workflow",{"task":"filter"})]),
                                response("请在界面核对。")])
        _,action=converse(w,"owner","增加一个阶段",entry="filter",filter_draft=w.filters,requester=model)
        self.assertEqual(action,"filter")
        self.assertNotIn("stages",w.filters)
        model=Mock(side_effect=[response(calls=[("list_results",{})]),response("已应用的筛选条件为华东。")])
        reply,action=converse(w,"owner","目前什么范围？",requester=model)
        self.assertIsNone(action)
        self.assertIn("华东",reply["text"])
        self.assertIn("华东",reply["traces"][0]["result"]["dashboard"]["page_facts"])

    def test_no_classifier_or_topic_gate_at_any_stage(self):
        with patch("risklens.router.rule_route", side_effect=AssertionError), \
                patch("risklens.intent_vectors.index", side_effect=AssertionError):
            for stage in ("EMPTY", "CORRECTIONS_PENDING", "REVIEW_PENDING", "DATA_APPROVED", "DASHBOARD_READY"):
                for q in ("介绍SQL窗口函数，再写个例子", "如何运行 Python 脚本？", "DPD30+是什么？", "你好", "改写这句话"):
                    result, via = route(q, stage=stage, online=True)
                    self.assertEqual((result.intent,via), ("OPEN_CHAT","agent"))

    def test_direct_answers_without_local_retrieval_or_reporting_data(self):
        ws = ready()
        build_portfolio(ws,"owner")
        with patch("risklens.knowledge.lookup", side_effect=AssertionError), \
                patch("risklens.main_chat.ResultContext", side_effect=AssertionError):
            for current in (None, Workspace(raw(),"owner"), ws):
                model = Mock(return_value=response("结果是 137，下面写成诗。"))
                reply, action = converse(current,"owner","计算后写成诗",requester=model)
                self.assertIn("137",reply["text"])
                self.assertEqual(reply["traces"],[])
                self.assertIsNone(action)
                self.assertNotIn("account_id",str(model.call_args.args))
                self.assertEqual(model.call_count,1)

    def test_knowledge_is_optional_and_no_hit_can_be_explained(self):
        self.assertIn("dpd30", [d["id"] for d in retrieve("预测时用的DPD30+账户占比定义")])
        model = Mock(side_effect=[response(calls=[("search_knowledge",{"query":"火星天气"})]),
                                  response("本地没有天气数据，可以讨论保险风险。")])
        reply,_=converse(None,"owner","火星天气对航天保险风险的影响",entry="knowledge",requester=model)
        self.assertIn("保险风险",reply["text"])
        self.assertNotIn("knowledge_context",reply)

    def test_forbidden_tools_are_never_dispatched(self):
        w = Workspace(raw(), "owner")
        w.confirm_plan(plan(), "owner")
        with patch("risklens.main_chat.execute_tool", side_effect=AssertionError):
            model=Mock(side_effect=[response(calls=[("query_metrics",{}),("approve",{}),
                                                   ("read_result",{"id":"R01"}),("prepare_workflow",{"task":"report"})]),
                                    response("无法代替你批准，但能说明如何复核。")])
            reply,action=converse(w,"owner","替我确认字段",requester=model)
            self.assertTrue(all("error" in t["result"] for t in reply["traces"]))
            self.assertEqual(w.stage,"REVIEW_PENDING")
            self.assertIsNone(action)
            self.assertIsNone(w.receipt)

    def test_cross_session_block(self):
        with self.assertRaises(ValueError):
            converse(ready(),"other","读取这张表",requester=Mock(side_effect=AssertionError))

    def test_stage_tools_and_history(self):
        w = Workspace(raw(), "owner")
        w.confirm_plan(plan(),"owner")
        model = Mock(return_value=response("可以继续讨论。"))
        converse(w,"owner","上一条换成英文",history=[{"role":"user","content":"解释回归分析"}],requester=model)
        self.assertIn("解释回归分析",str(model.call_args.args))
        offered = {t["function"]["name"] for t in model.call_args.kwargs["tools"]}
        self.assertIn("inspect_fields",offered)
        self.assertNotIn("query_metrics",offered)
        self.assertNotIn("read_result",offered)
        w.approve(w.artifact_id,w.file_hash,"owner",accepted=True)
        converse(w,"owner","换个例子",requester=model)
        self.assertIn("query_metrics",{t["function"]["name"] for t in model.call_args.kwargs["tools"]})

    def test_ui_first_turn_knowledge_and_component_switch(self):
        w = ready()
        build_portfolio(w, "owner")
        self.enterContext(patch("risklens.online_judge.ask",return_value={
            "scores":dict(task=4,tools=4,facts=4,domain=4,quality=4),
            "issues":[],"summary":"已核验组件事实"}))
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), \
                patch("provider.request_json",side_effect=AssertionError), patch("provider.request") as model:
            app = agreed_app(self, 30).run()
            model.return_value = response("自由回答 123。")
            app.text_area(key="prompt_draft").set_value("解释如何运行 Python 脚本")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertIn("自由回答",app.session_state["chat_display"][-1]["text"])
            self.assertIsNone(app.session_state["workspace"])
            app.session_state["workspace"]=w
            app.session_state["owner"]="owner"
            app.switch_page("ui_pages/dashboard.py").run()
            app.text_input(key="knowledge_question").set_value("写一个睡前故事").run()
            app.button(key="search_definition").click().run()
            self.assertFalse(app.exception)
            self.assertIn("睡前故事",str(model.call_args.args))
            self.assertIn("自由回答",app.session_state["knowledge_turns"][-1]["content"])
            model.side_effect = [response(calls=[("read_panel",{})]),response("当前为 4 份。"),response("偏题也能回答 137。")]
            next(b for b in app.button if str(b.key).startswith("interpret_")).click().run()
            self.assertFalse(app.exception)
            app.chat_input[0].set_value("你好，帮我想个生日祝福").run()
            self.assertFalse(app.exception)
            self.assertIn("当前为 4 份",str(model.call_args.args))
            self.assertIn("137",next(iter(app.session_state["panel_interpretations"].values()))["messages"][-1]["content"])
            self.assertNotIn("睡前故事",str(model.call_args.args))
