"""Offline contracts for the production review gate."""
import json
import unittest
from unittest.mock import Mock, patch
from risklens.online_judge import split_decision, rank_conflicts
from risklens.main_chat import converse
from risklens.usage import QuotaError
from risklens.skill_report import generate, CHAPTERS
from tests.test_release import ready
from tests.test_router import response
from tests.consent_helper import agreed_app


def grade(tools=False, **scores):
    values = dict(task=4, facts=4, domain=4, quality=4, tools=4 if tools else None)
    return dict(scores={**values,**scores},issues=[],summary="检查因果依据")


class OnlineJudgeTests(unittest.TestCase):
    def test_channel_ranking(self):
        facts = "按渠道分组，平台合作 的DPD30+账户占比最高，为 6.61%。按渠道分组，经销商 的逾期本金贡献率最高，为 39.34%。"
        self.assertTrue(rank_conflicts("平台合作DPD30+/DPD60+账户占比及逾期本金贡献率均为渠道最高",facts))
        self.assertFalse(rank_conflicts("平台合作的DPD30+账户占比最高，经销商的逾期本金贡献率最高",facts))

    def test_model_selects_review(self):
        # The same question can lead to a literal answer or a business inference.
        q = "这里的分析报告的正文展开思路是什么？"
        for category, body in (("DIRECT", "先给核心结论，再说明风险变化和策略建议的章节顺序。"),
                               ("ANALYSIS", "下降证明新策略有效。"),
                               ("ADVICE", "建议收紧准入。"), ("UNCERTAIN", "需要核实。")):
            with self.subTest(category=category):
                judge = Mock(return_value=grade())
                reply = self.chat(judge, f"RL_REVIEW: {category}\n{body}", q)
                self.assertEqual(reply["text"], body)
                self.assertEqual(judge.call_count, int(category != "DIRECT"))
                self.assertEqual("review" in reply, category != "DIRECT")
                if judge.called:
                    self.assertEqual(judge.call_args.args[-1]["answer"], body)

    def test_invalid_decision_defaults_to_review(self):
        for text in ("只有正文", "RL_REVIEW: UNKNOWN\n答复", "RL_REVIEW: DIRECT",
                     "RL_REVIEW: DIRECT\nRL_REVIEW: ADVICE\n建议"):
            judge = Mock(return_value=grade())
            reply = self.chat(judge, text, "请解释指标")
            judge.assert_called_once()
            self.assertNotIn("RL_REVIEW", reply["text"])
        self.assertEqual(split_decision("RL_REVIEW: DIRECT\r\n第一段\n第二段"),
                         ("第一段\n第二段", "DIRECT"))

    def chat(self, judge, text="下降证明新策略有效。",q="为什么下降？"):
        self.phases = []
        return converse(None,"owner",q,requester=Mock(return_value=response(text)),
                        review_send=judge,review_status=self.phases.append)[0]

    def test_skip(self):
        judge = Mock()
        self.assertNotIn("review",self.chat(judge,"RL_REVIEW: DIRECT\n合同数。","合同数的定义是什么？"))
        judge.assert_not_called()
        self.assertEqual(self.phases,[])

    def test_revision(self):
        judge = Mock(side_effect=[grade(task=2),{"answer":"尚需对照验证。"},grade()])
        reply = self.chat(judge)
        self.assertTrue(reply["review"]["passed"])
        self.assertEqual(reply["text"],"尚需对照验证。")
        self.assertEqual(self.phases[-1],"")
        self.assertEqual([c.args[1] for c in judge.call_args_list],["online_judge","online_revise","online_recheck"])
        self.assertNotIn("feedback", judge.call_args_list[-1].args[-1])

    def test_no_release_on_failure(self):
        for steps in ([QuotaError("limit")],[{}],[grade(domain=1),{"answer":"错误仍在"},grade(domain=1)],
                      [grade(task=1),{"answer":"风险为97%"}]):
            judge = Mock(side_effect=steps)
            reply = self.chat(judge)
            self.assertFalse(reply["review"]["passed"])
            self.assertLessEqual(judge.call_count,3)
            self.assertNotIn("证明新策略",reply["text"])
            self.assertNotIn("错误仍在",reply["text"])
            self.assertEqual(self.phases[-1],"")

    def test_report_question_keeps_evidence_through_recheck(self):
        ws = ready()
        opts = dict(end="2026-11", span="最近一个月", kind="月度报告", fmt="HTML",
                    stages=[], dimensions=["channel"], chapters=CHAPTERS)
        report = generate(ws.candidate, opts, "测试")
        report.update(artifact=ws.artifact_id, scope="测试")
        req = Mock(side_effect=[response(calls=[("read_report", {})]), response("RL_REVIEW: ANALYSIS\n先给结论，再分析规模。")])
        direct = Mock(side_effect=[response(calls=[("read_report", {})]),
                                   response("RL_REVIEW: DIRECT\n先给结论，再说明资产规模。")])
        skip = Mock()
        reply, _ = converse(ws, "owner", "这里的分析报告的正文展开思路是什么？",
                            requester=direct, review_send=skip, report=report, focus="report", report_preview=True)
        skip.assert_not_called()
        self.assertEqual(direct.call_count, 2)
        self.assertIn("RL_REVIEW", direct.call_args.args[0][0]["content"])
        self.assertEqual(reply["text"], "先给结论，再说明资产规模。")
        self.assertEqual(reply["traces"][0]["tool"], "read_report")
        judge = Mock(side_effect=[grade(True, facts=1), {"answer":"从核心结论展开。"},
                                  dict(grade(True, task=2), summary="正文为空")])
        reply, _ = converse(ws, "owner", "这里的分析报告的正文展开思路是什么？",
                            requester=req, review_send=judge, report=report, focus="report", report_preview=True)
        self.assertEqual(judge.call_count, 3)
        for call in judge.call_args_list:
            data = json.loads(call.args[-1]["evidence"][0]["result"])
            self.assertEqual(len(data["chapters"]), 10)
            self.assertIn("核心结论", data["chapters"]["R01"]["title"])
            self.assertTrue(data["chapters"]["R10"]["body"])
            self.assertTrue(data["tables"]["R02"]["rows"])
        self.assertIn("已读取 10 章正文", reply["text"])
        self.assertIn("不一致", reply["text"])
        self.assertNotIn("从核心结论展开", reply["text"])

    def test_visible_reason(self):
        reply = self.chat(Mock(side_effect=[grade(task=1), {"answer":"仍需验证。"}, grade(facts=2)]))
        self.assertIn("缺少数据或原文支持", reply["text"])
        self.assertNotIn("仍需验证", reply["text"])

    def test_report_atomic_change(self):
        ws=ready()
        opts=dict(end="2026-11",span="最近一个月",kind="月度报告",
                  fmt="Word + HTML",stages=[],dimensions=["channel"],chapters=CHAPTERS[:2])
        report=generate(ws.candidate,opts,"测试")
        report.update(artifact=ws.artifact_id,scope="测试")
        for result in ({"R02":"范围错误"},{"R01":"改善了97.83%"},{"R01":"原因仍需验证。"}):
            req=Mock(side_effect=[response(calls=[("read_report",{})]),
                response(calls=[("edit_report",dict(scope="selected",edits=[dict(id="R01",text="策略已生效。")]))])])
            judge=Mock(side_effect=[grade(True,domain=1),{"answer":result},grade(True)])
            reply,_=converse(ws,"owner","改写第一章",requester=req,review_send=judge,report=report,
                             focus="report",report_preview=True)
            self.assertEqual(req.call_count,2)
            self.assertEqual(list(json.loads(judge.call_args_list[0].args[-1]["evidence"][0]["result"])), ["R01"])
            self.assertNotIn("comments",report)
            self.assertFalse(reply["traces"])
            if result.get("R01")=="原因仍需验证。":
                self.assertEqual(reply["updated_report"]["comments"],result)
                self.assertIn("原因仍需验证。",next(iter(reply["updated_report"]["files"].values())).decode())
            else:
                self.assertNotIn("updated_report",reply)

    def test_card_and_receipt(self):
        from streamlit.delta_generator import DeltaGenerator
        labels=[]
        original = DeltaGenerator.info
        def info(obj,body,*args,**kwargs):
            if "Large Language Model as a Judge" in str(body):
                labels.append(body)
            return original(obj,body,*args,**kwargs)
        with patch("provider.settings",return_value={"MODEL_API_KEY":"fake"}), \
             patch("provider.request",return_value=response("RL_REVIEW: ANALYSIS\n准入政策已经见效。")), \
             patch.object(DeltaGenerator,"info",info), \
             patch("risklens.online_judge.ask",side_effect=[grade(facts=2),{"answer":"不能推断。"},grade()]):
            app=agreed_app(self,30)
            app.text_area(key="prompt_draft").set_value("DPD30+下降是否证明准入收紧见效？")
            app.button(key="send_prompt").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(labels),3)
            self.assertEqual(app.session_state["chat_display"][-1]["text"],"不能推断。")
            self.assertFalse(any("Large Language Model as a Judge" in i.value for i in app.info))
            self.assertTrue(any("已通过" in i.label for i in app.expander))
