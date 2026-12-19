"""Regression cases for panel follow-ups. Network and SDK calls are forbidden."""
import json
import unittest
from unittest.mock import Mock, patch

from risklens.advisor import initial_draft, proposal_plan
from risklens.data import correct
from risklens.demo_data import demo_frame
from risklens.interpretation import answer_panel_question, explain_payload
from risklens.portfolio import vintage


def grid(*rows):
    return {"title": "放款批次累计 DPD30+", "definition": "MOB0 为放款月", "unit": "%",
            "kind": "vintage", "knowledge_context": None, "rows": [
                {"放款批次": m, **{f"MOB{i}": v for i, v in enumerate(values)}} for m, values in rows]}


class PanelV3Tests(unittest.TestCase):
    def setUp(self):
        self.payload = grid(("2026-02", [0, .03, .06, .08]),
                            ("2026-03", [0, .05, .09, None]))
        self.block = Mock(side_effect=AssertionError("unexpected model request"))

    def ask(self, q, history=(), **kw):
        return answer_panel_question(self.payload, q, history, self.block, **kw)["analysis"]

    def test_original_dialogue_on_real_demo(self):
        raw = demo_frame()
        df = correct(raw, proposal_plan(initial_draft(raw)))[0]
        page = []
        vintage(page, df, "2026-11", {})
        self.payload["rows"] = json.loads(page[0].data.to_json(orient="records"))
        with patch("risklens.knowledge.retrieve", side_effect=AssertionError("unnecessary retrieval")):
            intro = explain_payload(self.payload, self.block)["analysis"]
            self.assertIn("MOB1–MOB8", intro)
            self.assertIn("MOB11 为 2025-11", intro)
            history = [{"role": "assistant", "content": intro}]
            for q, expected in [
                ("哪个月份的坏账率最高？", ["累计 DPD30+", "2026-03", "不等同"]),
                ("2026-03的值一直是最高的对吧？", ["是的", "MOB1–MOB8", "31.00%", "9.83 个百分点"]),
                ("你怎么防御性回答这么严重？", ["先说结论"]),
                ("你是傻B吗？", ["核对"]),
                ("比第二名高多少？", ["9.83 个百分点"]),
            ]:
                result = answer_panel_question(self.payload, q, history, self.block)
                for part in expected:
                    self.assertIn(part, result["analysis"])
                self.assertEqual(result["sources"], [])
                self.assertLess(len(result["analysis"]), 155)
                history.extend([{"role":"user","content":q},{"role":"assistant","content":result["analysis"]}])
            self.assertIn("16.50%", self.ask("MOB4和MOB5呢"))
            self.assertIn("21.17%", self.ask("MOB4和MOB5呢"))
            self.assertIn("MOB1–MOB8", self.ask("3月在MOB1-MOB8一直第一吗"))
            self.assertIn("并非一直", self.ask("2025年12月一直最高吗"))

    def test_ties_and_missing_values(self):
        self.assertIn("并列", self.ask("MOB0 谁最高"))
        self.assertIn("无法排名", self.ask("MOB3谁最高"))
        self.assertIn("没有有效观测", self.ask("3月MOB3多少"))
        self.assertIn("暂无有效观测", self.ask("MOB4谁最高"))
        self.payload["rows"][1]["MOB2"] = .06
        self.assertIn("并列", self.ask("2026-03一直最高吗"))

    def test_counterexample_and_lower_bound(self):
        self.payload["rows"][1]["MOB2"] = .055
        reply = self.ask("3月份一直最高吗")
        self.assertIn("并非一直", reply)
        self.assertIn("MOB2", reply)
        self.assertIn("2026-03 最低", self.ask("MOB2谁最低"))
        self.assertIn("0.50 个百分点", self.ask("3月和2月MOB2差多少"))

    def test_no_observed_peers(self):
        self.payload = grid(("2026-02", [0, None]), ("2026-03", [0, .04]))
        self.assertIn("没有可比较", self.ask("2026-03最高吗"))
        self.assertIn("没有两个批次", self.ask("哪个月份最高"))

    def test_month_disambiguation(self):
        self.payload = grid(("2025-03", [0, .04]), ("2026-03", [0, .08]))
        self.assertIn("年份", self.ask("3月份最高吗"))
        self.assertIn("没有 2026-01", self.ask("2026-01最高吗"))

    def test_feedback_memory_and_mixed_request(self):
        a = answer_panel_question(self.payload, "以后简短点", [], self.block)
        self.assertEqual(a["style"], "brief")
        self.assertIn("2026-03", self.ask("简单点，MOB1谁最高？"))
        model = Mock(return_value={"analysis":"需要核对渠道分布。","sources":[]})
        b = answer_panel_question(self.payload, "为什么3月偏高？", [], model, style=a["style"])
        self.assertIn("80字", model.call_args.args[0])
        self.assertEqual(b["route"], "analysis")
        self.assertIn("verified_summary", model.call_args.args[1])
        c = answer_panel_question(self.payload,"请详细展开",[],model,style="brief")
        self.assertEqual(c["style"], "detail")
        self.assertEqual(model.call_args.args[1]["knowledge_context"]["evidence"], [])
        self.assertEqual(answer_panel_question(self.payload,"恢复默认",[],self.block,style="detail")["style"],"normal")

    def test_retrieval_and_grounding(self):
        model = Mock(return_value={"analysis":"月龄。", "sources":["vintage"]})
        a = answer_panel_question(self.payload, "MOB是什么意思", [], model)
        self.assertEqual([d["id"] for d in a["knowledge_context"]["evidence"]], ["vintage"])
        model.return_value = {"analysis":"解释", "sources":["coverage"]}
        b = answer_panel_question(self.payload, "覆盖率怎么算", [], model)
        self.assertEqual(b["sources"], ["coverage"])
        with self.assertRaises(ValueError):
            answer_panel_question(self.payload, "MOB是什么意思", [], model)
        with self.assertRaises(ValueError):
            answer_panel_question(self.payload, "说说这张图", [], model)
        model.return_value = {"analysis":"解释", "sources":[]}
        with self.assertRaises(ValueError):
            answer_panel_question(self.payload, "覆盖率怎么算", [], model)

    def test_other_panels(self):
        self.payload = {"kind":"line","unit":"%","rows":[
            {"观察月":"2026-02","DPD30+账户占比":.04,"DPD60+账户占比":.01},
            {"观察月":"2026-03","DPD30+账户占比":.08,"DPD60+账户占比":.03}]}
        self.assertIn("哪项指标", self.ask("哪个月最高？"))
        self.assertIn("8.00%", self.ask("哪个月DPD30+最高？"))
        self.assertIn("1.00%", self.ask("哪个月DPD60+最低？"))
        self.payload = {"kind":"kpi","title":"合同数","rows":[{"值":600}],"unit":"份"}
        self.assertIn("600份", self.ask("当前是多少？"))

    def test_context_bound_and_no_mutation(self):
        before = json.dumps(self.payload)
        model = Mock(return_value={"analysis":"可以。","sources":[]})
        answer_panel_question(self.payload,"继续", [{"role":"user","content":"甲"*5000}]*15, model)
        packet = model.call_args.args[1]
        self.assertLessEqual(sum(len(t["content"]) for t in packet["conversation"]), 1320)
        self.assertEqual(before,json.dumps(self.payload))
