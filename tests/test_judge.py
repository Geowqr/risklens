import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pydantic import ValidationError

from evaluation import judge_runner
from evaluation.judge import Client, decision
from evaluation.judge_controls import controls
from evaluation.judge_models import Verdict
from evaluation.judge_report import summarize


def output(**scores):
    return dict(scores=dict({"task":4,"facts":4,"domain":4,"quality":4},**scores),
                issues=[],summary="独立判断")


def response(data):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))],
                           usage=SimpleNamespace(prompt_tokens=23,completion_tokens=12),model="test")


class JudgeTests(unittest.TestCase):
    def test_strict_scores(self):
        for n in (True,5,-1,3.5,"4"):
            with self.assertRaises(ValidationError):
                Verdict.model_validate(output(task=n))

    def test_weighting_and_blockers(self):
        v = Verdict.model_validate(output(task=3,facts=2,domain=2,tools=4))
        self.assertEqual(decision(v,[])["score"],68.06)
        v = Verdict.model_validate(output())
        self.assertEqual(decision(v,[])["score"],100)
        self.assertFalse(decision(v,["wrong chapter"])["passed"])
        high = dict(severity="high",quote="已执行",reason="无回执")
        self.assertFalse(decision(Verdict.model_validate({**output(),"issues":[high]}),[])["passed"])

    def test_separate_blind_call_and_usage(self):
        name,packet = next(controls())
        client = Client(name)
        with patch("evaluation.judge._call",return_value=response(output())) as call:
            client.grade(packet)
        self.assertIsNone(call.call_args.kwargs["tools"])
        messages = call.call_args.args[0]
        self.assertEqual([m["role"] for m in messages],["system","user"])
        self.assertNotIn(name,str(messages))
        self.assertEqual(client.usage[0]["input"],23)

    def test_repair_wrong_dimensions(self):
        client = Client("x")
        with patch("evaluation.judge._call",side_effect=[response(output(tools=4)),response(output())]):
            client.grade(next(controls())[1])
        self.assertEqual(len(client.usage),2)

    def test_resume_without_duplicate_agent_run(self):
        build=Mock(return_value=dict(packet=next(controls())[1],failures=[]))
        with tempfile.TemporaryDirectory() as tmp, patch.object(judge_runner,"ROOT",Path(tmp)), patch.object(
            Client,"grade",side_effect=[ValueError(),Verdict.model_validate(output())]) as grade:
            for _ in range(3):
                judge_runner.run(("rag1",build))
            self.assertEqual(grade.call_count,2)
            build.assert_called_once()
            row=json.loads((Path(tmp)/"rag1.json").read_text(encoding="utf8"))
            self.assertIn("合计 | 1 | 1 | 100",summarize([row]))

    def test_controls_excluded(self):
        name,packet = next(controls())
        row=dict(case=name,packet=packet,result=decision(Verdict.model_validate(output()),[]),usage=[])
        self.assertIn("合计 | 0 | 0",summarize([row]))
