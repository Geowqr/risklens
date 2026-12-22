import unittest
from unittest.mock import Mock
from risklens.main_chat import converse
from risklens.task_planner import build, NAME
from tests.test_router import response
from tests.test_v4 import approved

QUESTION = "比较最近三个月DPD30+本金逾期率，判断是否异常，按渠道、产品、大区拆解最新一期环比贡献"
ARGS = dict(basis="balance",trend_months=3,anomaly=True,dimensions=["channel","product","region"])


def replay(ws, args, progress=None):
    client = Mock(side_effect=[response(calls=[(NAME,args)]),response("请查看本轮工具计算结果。")])
    reply,_=converse(ws,"owner",QUESTION,requester=client,progress=progress)
    return reply


class PlannerTests(unittest.TestCase):
    def test_period_and_dimension_guards(self):
        for bad in ({"dimensions":["channel","channel"]},{"tool":"edit_report"},
                    {"dimensions":["all"]},{"trend_months":7},{"period":"custom","anomaly":True},
                    {"anomaly":True,"start":"2024-01"},{}):
            with self.assertRaises(ValueError):
                build(bad,["2026-11"])

    def test_partial_failure_and_progress(self):
        progress=Mock()
        reply=replay(approved(),dict(anomaly=True,dimensions=["channel"]),progress)
        self.assertEqual([r["status"] for r in reply["plan_rows"]],["已完成","失败","已完成"])
        self.assertIn("未完成项",reply["text"])
        self.assertEqual(progress.plan_update.call_count,6)
        self.assertEqual(progress.plan_update.call_args_list[0].args[0][0]["status"],"执行中")

    def test_no_approval(self):
        reply=replay(None,ARGS)
        self.assertNotIn("plan_rows",reply)
        self.assertIn("error",reply["traces"][0]["result"])

    def test_demo_reconciles(self):
        from risklens.workflow import Workspace
        from risklens.demo_data import demo_frame
        from risklens.advisor import initial_draft,proposal_plan
        ws=Workspace(demo_frame(),"owner")
        ws.confirm_plan(proposal_plan(initial_draft(ws.raw)),"owner")
        ws.approve(ws.artifact_id,ws.file_hash,"owner",True)
        reply=replay(ws,ARGS)
        self.assertEqual([r["status"] for r in reply["plan_rows"]],["已完成"]*6)
        for t in reply["traces"][3:6]:
            result=t["result"]
            self.assertAlmostEqual(sum(p["contribution_pp"] for p in result["parts"]),
                                   reply["traces"][1]["result"]["change_pp"])
        self.assertEqual(reply["traces"][2]["result"]["anomaly"],True)

    def test_second_plan_blocked(self):
        client=Mock(side_effect=[response(calls=[(NAME,{"dimensions":["channel"]})]),
                                 response(calls=[(NAME,{"anomaly":True})]),response("已有结果。")])
        reply,_=converse(approved(),"owner",QUESTION,requester=client)
        self.assertEqual(len(reply["plan_rows"]),2)
        self.assertIn("error",reply["traces"][-1]["result"])

    def test_cancel_before_step(self):
        from risklens.turn import running_turn
        from threading import Event
        from streamlit.runtime.scriptrunner import StopException
        from risklens.plan_executor import execute
        event=Event()
        run=Mock()
        with self.assertRaises(StopException),running_turn(event):
            event.set()
            execute(build({"anomaly":True},["2026-11"]),run,lambda rows:None)
        run.assert_not_called()
