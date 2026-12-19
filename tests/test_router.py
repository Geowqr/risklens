"""Offline contract tests for intent routing and the approved-data tool loop."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

from risklens.advisor import initial_draft
from risklens.chat import run_chat
from risklens.conversation import answer_lookup, filter_proposal, quick_metric
from risklens.knowledge import lookup as knowledge_lookup
from risklens.router import route
from risklens.runtime import CallTooSoon, reserve_model_call
from tests.test_release import ready


def response(content=None, calls=()):
    tools = [SimpleNamespace(id=f"id{i}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))
             for i, (name, args) in enumerate(calls)]
    msg = SimpleNamespace(content=content, tool_calls=tools)
    msg.model_dump = lambda **kw: {"role": "assistant", "content": content, "tool_calls": [
        {"type": "function", "id": t.id, "function": vars(t.function)} for t in tools]}
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class RoutingTests(unittest.TestCase):
    def test_report_help_is_read_only_and_contextual(self):
        request = Mock(return_value={"intent": "CLARIFY"})
        for q, active in [("这个报告内容可以更加丰富吗？", False), ("这份报告还能加什么？", True),
                          ("可以再详细一点吗？", True), ("能再丰富一些吗", True)]:
            plan, via = route(q, stage="DATA_APPROVED", report_active=active, request=request)
            self.assertEqual((plan.intent, via), ("REPORT_HELP", "rule"))
        request.assert_not_called()
        for q, expected in [("请生成一份详细的贷后报告", "SKILL_TASK"),
                            ("删除这份报告再丰富内容", "CLARIFY"),
                            ("报告内容可以丰富吗？同时生成评分卡", "CLARIFY")]:
            plan, _ = route(q, stage="DATA_APPROVED", report_active=True, request=request)
            self.assertEqual(plan.intent, expected)
        self.assertNotEqual(route("能再丰富一些吗", stage="EMPTY")[0].intent, "REPORT_HELP")

    def test_router_failure_metadata(self):
        for request, code in [(Mock(side_effect=TimeoutError("private")), "TimeoutError"),
                              (Mock(return_value={"intent": "private"}), "InvalidRoute")]:
            trace = {}
            plan, via = route("刚才那个呢", stage="DATA_APPROVED", request=request, diagnostics=trace)
            self.assertEqual((plan.intent, via, trace["error_code"]), ("CLARIFY", "fallback", code))
            self.assertNotIn("private", str(trace))

    def test_three_tier_regression(self):
        from evaluation.route_check import evaluate
        counts, mismatches, calls, _ = evaluate()
        self.assertEqual(mismatches, [])
        self.assertEqual(counts["model"], calls)
        self.assertTrue(counts["rule"] and counts["vector"] and calls)

    def test_protected_actions_and_buttons_bypass_both_models(self):
        request = Mock()
        with patch("risklens.intent_vectors.index") as vectors:
            for text in ("请将原表删除", "清空本次数据", "替我确认字段", "跳过复核", "运行 Python 脚本"):
                plan, via = route(text, stage="REVIEW_PENDING", request=request)
                self.assertEqual((plan.intent,via), ("CLARIFY","rule"))
            plan, via = route("选中列采用元", stage="CORRECTIONS_PENDING", correction=True, request=request)
            self.assertEqual((plan.intent,via), ("FIELD_CORRECTION","rule"))
            vectors.assert_not_called()
        request.assert_not_called()

    def test_vector_gate_requires_similarity_and_distinct_intent_gap(self):
        from risklens.intent_vectors import Match
        for match, reason in [
            (Match("format", .26, "shape", .21), "low_similarity"),
            (Match("format", .94, "distinct", .01), "close_intents"),
            (Match("ambiguous", .99, "distinct", .41), "ambiguous_intent"),
        ]:
            request = Mock(return_value={"intent":"CLARIFY","clarification":"你要核对哪一列？"})
            with patch("risklens.intent_vectors.index") as vectors:
                vectors.return_value.match.return_value = match
                trace = {}
                plan, via = route("核对那一栏", stage="REVIEW_PENDING", request=request, diagnostics=trace)
                self.assertEqual(trace["route_reason"], reason)
                self.assertEqual((via, plan.clarification), ("model", "你要核对哪一列？"))
                request.assert_called_once()

    def test_vector_index_is_shared_and_private(self):
        from risklens.intent_vectors import index
        data = pd.DataFrame({"报表日期":["2026-11-30"], "内部备注":["private-value"]})
        before = index()
        request = Mock()
        trace = {}
        question = "内部备注这列填齐了吗"
        plan, via = route(question, stage="REVIEW_PENDING", columns=data.columns,
                          request=request, diagnostics=trace)
        self.assertEqual((via, plan.operation), ("vector","missing"))
        answer = answer_lookup(plan, question, data, initial_draft(data), [])
        self.assertIn("0 个空值", answer["text"])
        self.assertIs(before, index())
        self.assertNotIn("内部备注", str(trace))
        self.assertNotIn("private-value", str(answer))
        request.assert_not_called()

    def test_compound_and_offline_questions_do_not_execute_partial_actions(self):
        request = Mock(return_value={"intent":"SKILL_TASK","skill":"report"})
        with patch("risklens.intent_vectors.index") as vectors:
            for q in ("生成贷后报告和评分卡", "先查报表日期格式，再修改字段", "这张表有多少列，日期格式是什么？"):
                plan, via = route(q, stage="REVIEW_PENDING", request=request)
                self.assertEqual((via, plan.intent), ("model","CLARIFY"))
                plan, via = route(q, stage="REVIEW_PENDING")
                self.assertEqual((via, plan.intent), ("offline","CLARIFY"))
            vectors.assert_not_called()
        with patch("risklens.intent_vectors.index", side_effect=FileNotFoundError):
            plan, via = route("这张宽表规模多大", stage="REVIEW_PENDING")
            self.assertEqual((via,plan.intent), ("offline","CLARIFY"))

    def test_fast_paths_do_not_call_model(self):
        request = Mock()
        cases = {
            "GENERAL_CHAT": ["你好", "你能做什么？"],
            "DATA_QUERY": ["报表日期是什么格式？", "这个字段有多少空值", "原表几列", "日期有多少种"],
            "KNOWLEDGE_QUERY": ["什么是滚动率", "DPD30+ 本金占比的分母是什么？", "逾期天数缺失应该怎么处理"],
            "DATA_ANALYSIS": ["最新月DPD30+账户占比", "看看最近三个月的客户数"],
            "FIELD_CORRECTION": ["将第2行的费用修正为12", "这个字段的单位是元"],
            "DASHBOARD_FILTER": ["只看最近三个月", "再限定华东", "重置筛选"],
            "SKILL_TASK": ["生成贷后风控分析报告", "生成贷后评分卡（C卡）"],
        }
        for expected, questions in cases.items():
            for q in questions:
                with self.subTest(question=q):
                    plan, via = route(q, stage="DASHBOARD_READY", request=request)
                    self.assertEqual((plan.intent, via), (expected, "rule"))
        request.assert_not_called()

    def test_ambiguous_field_goes_to_router_only_then_local_tool(self):
        raw = pd.DataFrame({"报表日期":["2026-03-31"], "合同号":["private-contract-18"]})
        request = Mock(return_value={"intent":"DATA_QUERY", "operation":"format",
                                     "sources":["c0"], "need_rag":False})
        q = "它记到日还是只记到月？"
        plan, via = route(q, stage="REVIEW_PENDING", columns=raw.columns, request=request,
                          previous="报表日期有多少空值？")
        self.assertEqual(via, "model")
        payload = str(request.call_args.args[1])
        self.assertNotIn("private-contract-18", payload)
        self.assertNotIn("2026-03-31", payload)
        with patch("risklens.knowledge.retrieve") as retrieve:
            answer = answer_lookup(plan, q, raw, initial_draft(raw), [])
            self.assertIn("YYYY-MM-DD", answer["text"])
            retrieve.assert_not_called()

    def test_unsafe_or_broken_classification_never_defaults_to_an_edit(self):
        for value in [{"intent":"FIELD_CORRECTION"}, {"intent":"EXECUTE"},
                      {"intent":"DATA_QUERY","operation":"missing","sources":["c9"]},
                      {"intent":"DATA_QUERY","operation":"eval"}, {"intent":"DATA_ANALYSIS","code":"x"},
                      {"intent":"DATA_ANALYSIS","need_rag":"false"}, {"intent":"SKILL_TASK","skill":"unknown"}]:
            with self.subTest(value=value):
                plan, _ = route("能再说详细一点吗？", stage="REVIEW_PENDING",
                                columns=["账户"], request=Mock(return_value=value))
                self.assertEqual(plan.intent, "CLARIFY")
        plan, via = route("能把日期改为月份吗？", stage="REVIEW_PENDING", request=Mock(side_effect=TimeoutError))
        self.assertEqual((plan.intent, via), ("CLARIFY", "fallback"))

    def test_knowledge_without_upload(self):
        text = "DPD30+本金占比的分母是什么"
        plan, _ = route(text, stage="EMPTY")
        reply = answer_lookup(plan, text, None, None, [])
        self.assertEqual([doc["id"] for doc in reply["knowledge_context"]["evidence"]], ["dpd30_balance"])

    def test_simple_metric_no_retrieval(self):
        ws = ready()
        with patch("risklens.knowledge.retrieve") as retrieve:
            result = quick_metric(ws, "owner", "最新月份的DPD30+账户占比是多少？")
            self.assertIn("50.00%", result["text"])
            self.assertEqual(result["traces"][0]["result"]["rows"][0]["denominator"], 4)
            self.assertIsNone(quick_metric(ws, "owner", "华东的最新月份DPD30+账户占比"))
            retrieve.assert_not_called()
        ws.reject("owner")
        with self.assertRaises(ValueError):
            quick_metric(ws, "owner", "账户数")

    def test_tools_can_fetch_a_rule_then_compute_without_prefetch(self):
        ws = ready()
        request = Mock(side_effect=[
            response(calls=[("search_knowledge", {"query":"DPD30+账户占比"})]),
            response(calls=[("query_metrics", {"metric":"dpd30plus_count_rate"})]),
            response("DPD30+为50%。[知识:dpd30]")])
        with patch("risklens.knowledge.lookup", wraps=knowledge_lookup) as lookup:
            r = run_chat(ws, "owner", "分析账户逾期情况", request, need_rag=False)
            self.assertEqual(lookup.call_count, 1)
        self.assertIn("50%", r["text"])
        self.assertIn("dpd30", {item["id"] for item in r["knowledge_context"]["evidence"]})
        self.assertEqual([t["tool"] for t in r["traces"]], ["search_knowledge","query_metrics"])

    def test_tool_permission_is_enforced_server_side(self):
        ws = ready()
        before = dict(ws.filters)
        request = Mock(side_effect=[response(calls=[("set_dashboard_filters", {"region":"华东"})]),
                                    response("请确认？")])
        r = run_chat(ws, "owner", "比较各渠道", request, need_rag=False)
        self.assertEqual(ws.filters, before)
        self.assertIn("error", r["traces"][0]["result"])
        self.assertIsNone(r["knowledge_context"])

    def test_prefetch_only_for_requested_topic(self):
        request = Mock(return_value={"intent":"DATA_ANALYSIS","need_rag":True,"topic":"DPD30+账户占比"})
        q = "结合本期数字讲讲口径和趋势"
        plan, via = route(q, stage="DASHBOARD_READY", request=request)
        self.assertEqual(via, "model")
        model = Mock(return_value=response("请指定分组？"))
        result = run_chat(ready(), "owner", q, model, need_rag=plan.need_rag, topic=plan.topic)
        self.assertEqual(result["knowledge_context"]["evidence"][0]["id"], "dpd30")

    def test_filter_stays_draft(self):
        ws = ready()
        rev = ws.filter_revision
        q = "看板只看最近三个月，再限定华东"
        plan, via = route(q, stage="DASHBOARD_READY")
        self.assertEqual((plan.intent, via), ("DASHBOARD_FILTER", "rule"))
        combined, _ = filter_proposal(ws, "owner", q, None)
        self.assertEqual(combined["draft"], {"months":["2026-11"], "region":["华东"]})
        reset, _ = filter_proposal(ws, "owner", "清空筛选条件", combined)
        self.assertEqual(reset["draft"], {})
        state, _ = filter_proposal(ws, "owner", "看板只看最近三个月", None)
        self.assertEqual(state["draft"]["months"], ["2026-11"])
        state, _ = filter_proposal(ws, "owner", "再限定M1", state)
        self.assertEqual(state["draft"]["stages"], ["M1"])
        self.assertEqual(ws.filter_revision, rev)
        self.assertNotIn("stages", ws.filters)

    def test_spacing_router_and_next_call_respects_limits(self):
        with patch("risklens.runtime.claim_call", side_effect=[CallTooSoon(.3), None]) as reserve, \
                patch("risklens.runtime.time.sleep") as sleep:
            self.assertGreater(reserve_model_call("x", 15), 0)
            sleep.assert_called_once_with(.3)
            self.assertEqual(reserve.call_count, 2)
        with patch("risklens.runtime.claim_call", side_effect=ValueError("已达上限")) as reserve:
            with self.assertRaises(ValueError):
                reserve_model_call("x", 15)
            reserve.assert_called_once()
