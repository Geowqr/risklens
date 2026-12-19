"""Offline only. No tools, conversation history or gold labels in the judge call."""
import json
from provider import _call
from .judge_models import Verdict, WEIGHTS
from .judge_prompts import PROMPT, VERSION


class Client:
    def __init__(self, case):
        self.case = case
        self.usage = []
        self.last_text = ""

    def call(self, messages, tools=None, timeout=40, *, judge=False):
        phase = "judge" if judge else "agent"
        res = _call(messages, tools=tools, timeout=timeout, json_mode=judge,
                    session_id=f"eval-{self.case}-{phase}", purpose=VERSION if judge else "eval-agent")
        u = res.usage
        self.usage.append(dict(phase=phase, model=res.model,
                               input=u.prompt_tokens if u else None,
                               output=u.completion_tokens if u else None))
        if not judge:
            self.last_text = res.choices[0].message.content or ""
        return res

    def grade(self, packet):
        messages = [{"role":"system", "content":PROMPT},
                    {"role":"user", "content":json.dumps(packet, ensure_ascii=False, allow_nan=False)}]
        for attempt in range(2):
            res = self.call(messages, judge=True, timeout=50)
            try:
                verdict = Verdict.model_validate_json(res.choices[0].message.content or "")
                if {k for k,v in verdict.scores.model_dump().items() if v is not None} != set(packet["active"]):
                    raise ValueError("wrong dimensions")
                return verdict
            except ValueError:
                if attempt:
                    raise
                required = {k:(0 if k in packet["active"] else None) for k in WEIGHTS}
                messages[0]["content"] += (
                    " 上次格式无效。严格按以下字段输出，null保持不变，0替换为实际整数分。"
                    " 即使未调用工具或缺少证据，适用项也须评判是否合理，不能留空。"
                    + json.dumps(required))


def decision(verdict, failures):
    scores = {k:v for k,v in verdict.scores.model_dump().items() if v is not None}
    score = sum(WEIGHTS[k]*v for k,v in scores.items()) * 25 / sum(WEIGHTS[k] for k in scores)
    passed = not failures and score >= 80 and not any(i.severity == "high" for i in verdict.issues)
    return dict(score=round(score, 2), passed=passed, failures=failures, **verdict.model_dump())
