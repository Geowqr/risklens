"""Request proposals, never execution. Only validated configurations reach the UI."""
import re

import pandas as pd

from .chart_tools import TYPES, make_plot
from .data import redact
from .skill_loader import instructions


FORMAT = """
当前仅推荐，不绘制。依据用户目的、已选条件和月度汇总，自主提出两到三种有实质区别的可行方案。若用户已指定或只有一种可行，可只给一种。
先确定指标与分析维度，再检验图型适配性。条件冲突或必须澄清时返回空 plans 和简短的 clarification 字符串，说明原因并提问。
输出 JSON 对象，plans 数组中的每一项均包含 params 参数对象和 reason 理由字符串。
使用目录中的原名。type、dimension、y 必填。可选 start/end 为目录月份，客群只用单月。
双轴折线用 line、柱线组合用 bar，y 是左轴，metrics 仅填右轴；热力图的 metrics 为同单位附加指标。
其他图省略 metrics。散点和气泡可填数值 x，气泡必填 size。MOB 须遵从目录定义。
各方案保留明确指定的指标。reason 用一句纯文本解释适配性，不编造结论。无适用方案返回空 plans。
"""


def monthly_profile(meta, source):
    """Summarise the existing dashboard definitions, never send individual rows."""
    months = meta["months"][-36:]
    table, _, _ = source(dict(dimension="观察月", start=months[0], end=months[-1]))
    stats = {}
    for name in meta["metrics"]:
        if name not in table:
            continue
        raw = table[name].astype(str)
        values = pd.to_numeric(raw.str.rstrip("%"), errors="coerce").dropna()
        if len(values):
            stats[name] = {
                "有效月数": len(values), "百分数": bool(raw.str.endswith("%").any()),
                "最小": float(values.min()), "中位": float(values.median()), "最大": float(values.max()),
            }
    return {"观察月份": months, "指标分布": stats}


def validate_plan(p, meta, source, requested):
    if not isinstance(p, dict) or not {"type", "dimension", "y"} <= p.keys():
        raise ValueError("方案缺少图型、维度或指标。")
    keys = {"type", "dimension", "x", "y", "metrics", "size", "start", "end"}
    if p.keys() - keys or any(not isinstance(v, str) or not 0 < len(v) <= 100
                              for k, v in p.items() if k != "metrics"):
        raise ValueError("推荐方案含有不支持的参数。")
    extra = p.get("metrics", [])
    if not isinstance(extra, list) or len(extra) > 12 or not all(isinstance(m, str) for m in extra):
        raise ValueError("附加指标格式不正确。")
    kind, dim = p["type"], p["dimension"]
    if requested.get("dual") and (kind not in ("line", "bar") or len(extra) != 1):
        raise ValueError("需要保留指定的双轴配置。")
    if (kind not in TYPES or (requested.get("kind") and requested["kind"] != kind)
            or (requested.get("dim") and requested["dim"] != dim)):
        raise ValueError("推荐方案与指定图型或维度不符。")
    used = {p["y"], *extra}
    if "x" in p and p["x"] != dim:
        used.add(p["x"])
    if "size" in p:
        used.add(p["size"])
    available = {"累计DPD30+"} if dim == "MOB" and "vintage" in meta else set(meta["metrics"])
    if not used <= available or not set(requested.get("metrics") or []) <= used:
        raise ValueError("推荐方案包含不可用指标或遗漏了指定指标。")
    make_plot(p, source, validate_only=True)


def label(p):
    kind, dim, y = p["type"], p["dimension"], p["y"]
    if dim == "MOB":
        title = "账龄曲线 · 放款批次 × MOB · 累计 DPD30+"
    elif p.get("metrics") and kind in ("line", "bar"):
        name = "双轴折线图" if kind == "line" else "柱线组合图"
        title = f"{name} · {dim} · 左轴 {y} · 右轴 {p['metrics'][0]}"
    else:
        axes = ([p["x"]] if p.get("x", dim) != dim else []) + [y, *p.get("metrics", [])]
        title = f"{TYPES[kind]} · {dim} · " + " × ".join(axes)
        if p.get("size"):
            title += " · 面积 " + p["size"]
    period = list(dict.fromkeys(p[k] for k in ("start", "end") if k in p))
    return title + (" · " + " 至 ".join(period) if period else "")


def recommend(meta, source, question, requested, owner):
    from provider import request_json
    from .turn import checkpoint

    payload = {"分析目的": redact(question, limit=1500), "用户指定": requested,
               "目录": meta, "支持图型（无优先级）": TYPES,
               "月度汇总": monthly_profile(meta, source)}
    result = request_json(instructions("chart") + FORMAT, payload, "chart-plan-v2", session_id=owner)
    checkpoint()
    if not isinstance(result, dict):
        raise ValueError("模型推荐格式无效。")
    items = result.get("plans")
    if not isinstance(items, list):
        raise ValueError("未收到有效绘图方案。")
    plans, reasons = {}, {}
    error = "模型未选出可用方案，请调整条件。"
    question = result.get("clarification")
    if not items and isinstance(question, str) and question.strip() and not re.search(r"[<>\[\]`]|https?://", question):
        error = redact(" ".join(question.split()), limit=180)
    for item in items[:3]:
        if not isinstance(item, dict):
            continue
        p = item.get("params")
        try:
            validate_plan(p, meta, source, requested)
        except ValueError as exc:
            error = str(exc)
            continue
        name = label(p)
        reason = item.get("reason")
        if isinstance(reason, str) and reason.strip() and not re.search(r"[<>\[\]`]|https?://", reason):
            plans[name] = p
            reasons[name] = redact(" ".join(reason.split()), limit=120)
    if not plans:
        raise ValueError(error)
    return plans, reasons
