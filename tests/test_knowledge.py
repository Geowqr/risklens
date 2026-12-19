"""Knowledge retrieval gold cases and real entry-point evidence contracts (no model costs)."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import pandas as pd

from risklens.advisor import advise_fields, initial_draft, proposal_plan
from risklens.chat import run_chat, _safe_text
from risklens.data import FIELDS
from risklens.governance import SELECTED
from risklens.interpretation import panel_payload, explain_payload, answer_panel_question
from risklens.knowledge import answer, build_context, retrieve
from risklens.knowledge_catalog import catalog, ROOT
from risklens.portfolio import TABS
from risklens.service import build_portfolio
from risklens.demo_data import demo_frame
from risklens.workflow import Workspace
from tests.test_release import ready


class KnowledgeTests(unittest.TestCase):
    def test_six_categories_cover_fields_and_all_source_positions(self):
        docs, version = catalog()
        self.assertEqual({d["category"] for d in docs}, {"metric", "field", "quality", "dashboard", "strategy", "case"})
        self.assertEqual(len({d["id"] for d in docs}), len(docs))
        field_docs = [d for d in docs if d["category"] == "field"]
        self.assertEqual({p for d in field_docs for p in d["source_positions"]}, set(range(1, 187)))
        self.assertEqual({t for d in field_docs for t in d["targets"]}, set(FIELDS))
        for position, (target, _) in SELECTED.items():
            self.assertTrue(any(position in d["source_positions"] and target in d["targets"] for d in field_docs))
        for doc in docs:
            for source in doc["source"].split("; "):
                self.assertTrue((ROOT / source).is_file(), source)
        self.assertEqual(len(version), 12)

    def test_retrieval_gold_cases_all_four_categories(self):
        cases = [
            ("DPD30+本金占比的分母是什么？", "dpd30_balance"),
            ("普通逾期率", "dpd1"),
            ("恢复正常率", "cure"),
            ("已分案合同承诺率", "promise"),
            ("Vintage批次覆盖率", "coverage"),
            ("本金未收是什么字段", "field_closing_principal_balance"),
            ("当前逾期天数", "field_closing_dpd"),
            ("车型", "field_source_50"),
            ("身份证号字段为何排除", "field_source_57"),
            ("DPD缺失能填0吗", "quality_missing_dpd"),
            ("重复合同月记录怎么处理", "quality_duplicates"),
            ("混合币种怎么处理", "quality_currency"),
            ("五页看板设计思路", "dashboard_layout"),
            ("Vintage页面设计", "dashboard_vintage"),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                self.assertIn(expected, [d["id"] for d in retrieve(question)])
        self.assertEqual(retrieve("DPD30+本金占比")[0]["id"], "dpd30_balance")
        self.assertFalse(any(d["id"].startswith("dpd60") for d in retrieve("DPD30+本金占比")))
        self.assertEqual(retrieve("火星天气"), [])
        self.assertEqual(retrieve("预测明年违约"), [])

    def test_field_entry_receives_rules_without_customer_values(self):
        raw = pd.DataFrame({"合同号": ["private-contract-001"], "本金未收": ["7654321"], "当前逾期天数": ["30"]})
        original = raw.copy(deep=True)
        calls = []
        def model(system, payload, **kwargs):
            calls.append(payload)
            return {"summary": "已核对字段含义，等待确认。", "fields": []}
        result = advise_fields(raw, initial_draft(raw), "理解这些字段", model)
        context = calls[0]["knowledge_context"]
        keys = {d["id"] for d in context["evidence"]}
        self.assertTrue({"field_account_id", "field_closing_principal_balance", "field_closing_dpd", "quality_missing_dpd"} <= keys)
        self.assertNotIn("private-contract-001", json.dumps(context))
        self.assertNotIn("7654321", json.dumps(context))
        self.assertEqual(result["knowledge_context"], context)
        pd.testing.assert_frame_equal(raw, original)

    def test_chat_definition_turn_uses_retrieved_rules_and_discloses_sources(self):
        captured = []
        class Message:
            tool_calls = None
            content = "项目的DPD30+阈值为30天。 [知识:dpd30]"
            def model_dump(self, **kwargs):
                return {"role": "assistant", "content": self.content}
        def model(messages, **kwargs):
            captured.append(json.loads(messages[0]["content"].split("ContextPacket:", 1)[1]))
            return SimpleNamespace(choices=[SimpleNamespace(message=Message())])
        result = run_chat(ready(), "owner", "DPD30+账户占比的分母是什么", model)
        self.assertIn("dpd30", {d["id"] for d in captured[0]["knowledge_context"]["evidence"]})
        self.assertIn("DPD 有效", result["text"])
        self.assertIn("[知识:dpd30]", result["text"])
        self.assertEqual(result["traces"], [])
        self.assertTrue(result["knowledge_context"]["sources"])

    def test_panel_uses_actual_aggregate_and_page_specific_rules(self):
        ws = Workspace(demo_frame(), "owner")
        ws.confirm_plan(proposal_plan(initial_draft(ws.raw)), "owner")
        ws.approve(ws.artifact_id, ws.file_hash, "owner", accepted=True)
        build_portfolio(ws, "owner")
        self.assertTrue(all(ws.portfolio.pages))
        receipt = ws.receipt.model_dump()
        for index, panels in enumerate(ws.portfolio.pages):
            for panel in panels:
                payload = panel_payload(panel, ws, "owner")
                self.assertEqual(payload["rows"], json.loads(panel.data.to_json(orient="records")))
                docs = payload["knowledge_context"]["evidence"]
                self.assertTrue(any(d["category"] == "dashboard" and TABS[index] in d["pages"] for d in docs))
                self.assertEqual(payload["data_version"], ws.content_hash)
        self.assertEqual(receipt, ws.receipt.model_dump())

    def test_sources_are_checked_in_generated_knowledge_and_panel_answers(self):
        with self.assertRaises(ValueError):
            answer("DPD30分母", lambda *a, **k: {"answer": "说明", "sources": ["invented"]})
        ws = ready(); build_portfolio(ws, "owner")
        payload = panel_payload(ws.portfolio.pages[0][0], ws, "owner")
        with self.assertRaises(ValueError):
            explain_payload(payload, lambda *a: {"analysis": "说明", "sources": ["invented"]})
        with self.assertRaises(ValueError):
            explain_payload(payload, lambda *a: {"analysis": "说明"})
        key = payload["knowledge_context"]["evidence"][0]["id"]
        result = explain_payload(payload, lambda *a: {"analysis": "按当前汇总解释。", "sources": [key]})
        self.assertEqual(result["sources"], [key])
        self.assertIn("隐藏", _safe_text("说明 [知识:invented]", [], retrieve("DPD30分母")))

    def test_retrieval_returns_copies_and_bounded_contexts(self):
        hit = retrieve("普通逾期率")[0]
        hit["formula"] = "wrong"
        self.assertNotEqual(retrieve("普通逾期率")[0]["formula"], "wrong")
        context = build_context("理解字段", "fields", field_names=list(FIELDS) * 5)
        self.assertLessEqual(len(context["evidence"]), 32)
        self.assertLessEqual(sum(len(str(d)) for d in context["evidence"]), 24000)

    def test_panel_followup_bounds_context_and_checks_citations(self):
        ws = ready(); build_portfolio(ws, "owner")
        payload = panel_payload(ws.portfolio.pages[0][0], ws, "owner")
        history = [{"role": "user", "content": str(i) * 1000} for i in range(20)]
        captured = []
        def request(system, data, version):
            captured.append(data)
            return {"analysis": "只依据当前组件。", "sources": [data["knowledge_context"]["evidence"][0]["id"]]}
        answer_panel_question(payload, "  解释口径  ", history, request)
        self.assertEqual(captured[0]["question"], "解释口径")
        self.assertEqual(len(captured[0]["conversation"]), 6)
        self.assertTrue(all(len(t["content"]) <= 220 for t in captured[0]["conversation"]))
        self.assertNotIn("conversation", payload)
        self.assertEqual(captured[0]["rows"], payload["rows"])
        for question in (" ", "字" * 2001):
            with self.assertRaises(ValueError):
                answer_panel_question(payload, question, history, request)
        with self.assertRaises(ValueError):
            answer_panel_question(payload, "解释口径", [], lambda *args: {"analysis": "回答", "sources": ["invented"]})


if __name__ == "__main__":
    unittest.main()
