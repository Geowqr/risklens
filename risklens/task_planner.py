"""Compile a multi-part DPD request into an ordered, read-only plan."""
import pandas as pd
from .plan_models import PlanRequest, Step
from .risk_tools import TOOLS, DIMENSIONS

NAME = "create_analysis_plan"
SPEC = {"type":"function","function":{
    "name":NAME, "parameters":PlanRequest.model_json_schema(),
    "description":"复杂DPD分析一次提交全部目标。自动比较两期，dimensions 为贡献拆解维度，anomaly 为异常检验，trend_months 为连续月份数（仅环比）。本金用 balance。"
}}


def build(args, months):
    req = PlanRequest.model_validate(args)
    if len(set(req.dimensions)) != len(req.dimensions):
        raise ValueError("分析维度重复")
    if not months:
        raise ValueError("缺少观察月份")
    end = pd.Period(req.end or max(months), freq="M")
    if str(end) not in months:
        raise ValueError("范围内无截止月份")
    if req.period == "custom" and not req.start:
        raise ValueError("自定义区间需要起始月份")
    start = (pd.Period(req.start, freq="M") if req.period == "custom"
             else end - (12 if req.period == "yoy" else 1))
    if start >= end or (req.start and req.start != str(start)):
        raise ValueError("起始月与比较方式不一致")
    if req.trend_months > 2 and req.period != "mom":
        raise ValueError("连续月趋势仅支持环比")
    shared = dict(threshold=req.threshold, basis=req.basis, end=str(end))
    pair = dict(**shared, period=req.period, start=str(start))
    steps = []
    for offset in reversed(range(req.trend_months-1)):
        left, right = str(start-offset), str(end-offset)
        steps.append(Step(f"比较 {left} 与 {right}", "compare_periods",
                          {**pair,"start":left,"end":right}))
    if req.anomaly:
        steps.append(Step(f"用前 {req.window} 个月检验异常","detect_anomaly",
                          dict(**shared,method=req.method,window=req.window)))
    for dim in req.dimensions:
        steps.append(Step(f"拆解{DIMENSIONS[dim]}贡献","risk_contribution",dict(**pair,dimension=dim)))
    if len(steps)<2:
        raise ValueError("单项查询请直接使用风控工具")
    for step in steps:
        TOOLS[step.tool][0].model_validate(step.args)
    return steps
