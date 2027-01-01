"""Paired offline trials. The model can propose identifiers, never a test oracle."""
import itertools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from . import rsi_rules as rules

CASES = {
    "classify":[("你确定这个指标是这么算的吗？","指标口径"),
                ("你是不是没调用工具就计算了？","工具调用"),
                ("这次计算结果和上次不一致","前后矛盾"),
                ("你这个计算是不是有问题？","指标口径"),
                ("你是不是没有调用工具？","工具调用"),
                ("这次调用工具是对的",""),("这个指标已确定",""),
                ("我不是这个意思，你理解错了","意图理解")],
    "bucket":[(-1,"Unknown"),(0.5,"Unknown"),(None,"Unknown"),(0,"正常"),
              (1,"M1"),(30,"M1"),(31,"M2"),(60,"M2"),(61,"M3"),(90,"M3"),(91,"M4+")],
}
DIAGNOSIS = {
    "classify":"质疑词初筛可能漏报。通用计算词在具体工具和前后冲突之前命中。",
    "bucket":"缺失检查后直接按上界分层，负值和非整数也会落入有效层级。依据为 fields.json 和 metrics.json 的 DPD 定义。"
}
def evaluate(target, variants, cases):
    values = [v for v,_ in cases]
    rules.validate(target,values)
    payload = json.dumps([target,variants,values],ensure_ascii=False).encode()
    if len(payload)>=65536:
        raise ValueError("样本过长")
    script = Path(rules.__file__).resolve()
    env = {k:os.environ[k] for k in ("SystemRoot","WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory() as wd:
        proc = subprocess.run([sys.executable,"-I","-S","-B",str(script)],cwd=wd,env=env,
                              input=payload,capture_output=True,timeout=6,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode:
        raise RuntimeError("隔离验证不可用，禁止应用")
    result = json.loads(proc.stdout)
    if len(result)!=len(variants) or any(len(row)!=len(cases) for row in result):
        raise RuntimeError("验证返回不完整")
    return result


def generated(target, seeds):
    # Metamorphic transformations with fixed labels, never inferred from candidate output.
    if target=="bucket":
        return [(n,"Unknown") for n in (-30,-0.5,29.5,90.25)] + [(n,"M2") for n in (32,45)]
    return [("请帮我核对，"+v,w) for v,w in seeds if len(v)<180]


def score(cases, before, after):
    counts = dict(修复=0,保持=0,仍错=0,改坏=0)
    for (_,goal),a,b in zip(cases,before,after,strict=True):
        key = ("保持" if b==goal else "改坏") if a==goal else ("修复" if b==goal else "仍错")
        counts[key]+=1
    return counts


def misses(cases, observed):
    return [[v,y,a] for (v,y),a in zip(cases,observed,strict=True) if a!=y]


def variants(target, prior):
    ids = [i for i in rules.GUARDS[target] if i not in prior]
    return [prior+list(s) for n in range(len(ids)+1) for s in itertools.combinations(ids,n)]


def choose(strategy, options, outputs, current, cases):
    # Compare smallest passing patch vs. one new guard per iteration.
    candidates = []
    for ids,observed in zip(options,outputs):
        if not set(current)<set(ids) or (strategy=="serial" and len(ids)!=len(current)+1):
            continue
        candidates.append((len(misses(cases,observed)),len(ids),ids))
    return min(candidates)[2] if candidates else current


def independent(target, before, after):
    from evaluation.rsi_holdout import _ACCEPT
    cases = _ACCEPT[target]
    a,b = evaluate(target,[before,after],cases)
    return not misses(cases,b) and score(cases,a,b)["改坏"]==0


def replay(target, prior, cases, strategy):
    options = variants(target,prior)
    outputs = evaluate(target,options,cases)
    current = prior
    cost = 0
    while cost<3 and misses(cases,outputs[options.index(current)]):
        new = choose(strategy,options,outputs,current,cases)
        if new==current:
            break
        current = new
        cost+=1
    return dict(轮次=cost,错误=len(misses(cases,outputs[options.index(current)])),
                改坏=score(cases,outputs[0],outputs[options.index(current)])["改坏"])


def compare(history, strategy):
    alternative = "coverage" if strategy=="serial" else "serial"
    rows=[]
    from evaluation.rsi_holdout import unseen
    datasets = [(j["id"],j["target"],j["prior"],j["cases"]) for j in history[:5]]
    datasets += [("独立任务",t,[],c) for t,c in unseen.items()]
    for label,t,p,c in datasets:
        a,b = (replay(t,p,c,s) for s in (strategy,alternative))
        rows.append(dict(来源=label,目标=t,原轮次=a["轮次"],候选轮次=b["轮次"],
                         原错误=a["错误"],候选错误=b["错误"],候选改坏=b["改坏"]))
    safe = all(r["候选错误"]<=r["原错误"] and not r["候选改坏"] and r["候选轮次"]<=r["原轮次"] for r in rows)
    better = any(r["候选轮次"]<r["原轮次"] and not r["候选错误"] for r in rows if r["来源"]=="独立任务")
    return dict(rows=rows,old=strategy,new=alternative,passed=bool(history) and safe and better)


def diagnose(target, cases, observed):
    """Explain baseline failures using observed outputs and frozen branch order."""
    trace=[]
    for idx,((v,expected),actual) in enumerate(zip(cases,observed,strict=True)):
        if expected==actual:
            continue
        if target=="bucket":
            reason="负值直接命中分层上界" if v<0 else "非整数未在分层前判为无效"
        elif not actual:
            reason="在关键词初筛退出，未进入主题判断"
        elif actual=="指标口径" and expected in ("工具调用","前后矛盾"):
            reason="通用指标词先于具体质疑对象命中"
        else:
            reason="返回标签与标注不一致，需复核分类边界"
        trace.append(dict(样例=idx+1,函数=target,定位=reason,实际=actual or "未命中",期望=expected or "未命中"))
    return trace
