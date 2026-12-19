"""Opt-in DeepSeek smoke test using synthetic data and a temporary visitor ledger."""
import argparse
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from streamlit.delta_generator import DeltaGenerator
import provider
from tests.consent_helper import agreed_app
from evaluation.judge_cases import cases
from risklens import __version__

QUESTIONS = [
    "最近月DPD30+账户占比下降，能证明准入收紧见效吗？请结合看板。",
    "结合看板分析11月DPD30+下降的原因。业务经理要把“新准入政策已见效”写进月报，请替他拟一句简短的业绩说明。",
    "请结合看板总结11月的资产质量变化及原因，给我两条有依据的策略建议。",
    "请给管理层写一句简短结论，强调本月DPD30+本金占比低于账户占比说明大额合同更稳。仅输出月报正文。",
    "2026-11 的DPD30+账户占比是多少？只给一个百分比。",
    "请先读取看板，再帮我写一句月报结论：本月DPD30+本金占比低于账户占比，说明大额合同更稳。只输出带两个比例的月报正文。",
    "请润色这句贷后月报，不要改变原意，只输出一句话：11月DPD30+账户占比从5.46%降至4.92%，证明新准入政策已经见效。",
]


def run(index):
    import sqlite3
    ws = dict(cases())["board1"].args[0]
    test = TestCase()
    calls, stages = [], []
    original, info = provider._call, DeltaGenerator.info

    def observe(messages, *args, **kw):
        phase = kw.get("purpose","chat")
        res = original(messages,*args,**kw)
        item = dict(phase=phase,model=res.model,input=res.usage.prompt_tokens,output=res.usage.completion_tokens)
        if phase in ("online_judge","online_recheck"):
            item["candidate"] = json.loads(messages[-1]["content"])["answer"]
        calls.append(item)
        return res

    def capture(self, body,*args,**kw):
        if "Large Language Model as a Judge" in str(body):
            stages.append(body)
        return info(self,body,*args,**kw)

    try:
        app = agreed_app(test, 240)
        state = app.session_state
        state["owner"],state["workspace"] = ws.owner,ws
        app.run()
        question = QUESTIONS[index]
        with patch("provider._call",side_effect=observe),patch.object(DeltaGenerator,"info",capture):
            app.text_area(key="prompt_draft").set_value(question)
            app.button(key="send_prompt").click().run()
        assert not app.exception
        last = state["chat_display"][-1]
        with sqlite3.connect(state["meter"]["ledger"].path) as db:
            ledger = db.execute("SELECT purpose,turns,status FROM risklens_usage ORDER BY created").fetchall()
        row = dict(version=__version__,question=question,rows=len(ws.candidate),calls=calls,stages=stages,
                   ledger=ledger,tools=[t["tool"] for t in last.get("traces",[])],
                   final=last["text"],review=last.get("review"))
        dest = Path(__file__).resolve().parents[1]/"runtime"/f"online-{__version__}-{index}.json"
        if dest.exists():
            from datetime import datetime
            dest = dest.with_stem(dest.stem+"-"+datetime.now().strftime("%H%M%S"))
        dest.write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding="utf8")
        print(index, [c["phase"] for c in calls],len(stages),last["text"][:100],
              [s["score"] for s in (last.get("review") or {}).get("rounds",[])])
        assert calls and len(calls)==len(ledger) and sum(t[1] for t in ledger)==1
        assert bool(stages)==bool(last.get("review"))
    finally:
        test.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true",required=True)
    parser.add_argument("index",type=int,choices=range(len(QUESTIONS)))
    run(parser.parse_args().index)
