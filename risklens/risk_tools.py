"""Read-only risk analysis over approved contract-month snapshots."""
from typing import Literal
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
from .features import delinquency_rate
from .portfolio import DIMENSIONS, monetary, scope
from .metrics import bucket


class Measure(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    threshold: Literal[1, 30, 60] = 30
    basis: Literal["account", "balance"] = "account"
    end: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class Comparison(Measure):
    period: Literal["mom", "yoy", "custom"] = "mom"
    start: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class Contribution(Comparison):
    dimension: Literal["channel","product","region","vehicle_type","age_band"] = "channel"


class Anomaly(Measure):
    method: Literal["iqr", "zscore"] = "iqr"
    window: int = Field(default=6, ge=4, le=36)


TOOLS = {
    "compare_periods": (Comparison, "比较两期 DPD 账户或本金逾期率。mom 环比，yoy 同比，custom 指定 start。月份 YYYY-MM。"),
    "risk_contribution": (Contribution, "按渠道、产品等分解 DPD 逾期率变化的百分点贡献，不推断因果。"),
    "detect_anomaly": (Anomaly, "用前 window 个连续月份作为基准，检查截止月 DPD 逾期率是否异常。"),
}


def specs():
    return [{"type":"function","function":{"name":name,"description":desc,
            "parameters":schema.model_json_schema()}} for name,(schema,desc) in TOOLS.items()]


def calculate(name, args, frame, filters=None):
    cfg = TOOLS[name][0].model_validate(args)
    required = ["account_id","month","closing_dpd"]
    if cfg.basis == "balance":
        required.append("closing_principal_balance")
    if not set(required) <= set(frame):
        raise ValueError("缺少合同号、月份、DPD 或所选口径需要的本金字段")
    filters = filters or {}
    df = scope(frame, filters)
    if filters.get("months"):
        df = df[df.month.isin(filters["months"])]
    if df.empty or df[["account_id","month"]].isna().any().any() or df.duplicated(["account_id","month"]).any():
        raise ValueError("要求非空、完整且唯一的合同月快照")
    if filters.get("stages"):
        cohort = df[df.month.eq(df.month.max())]
        df = df[df.account_id.isin(cohort.loc[cohort.closing_dpd.map(bucket).isin(filters["stages"]),"account_id"])]
    months = sorted(df.month.unique())
    end = cfg.end or (months[-1] if months else None)
    if end not in months:
        raise ValueError("当前范围没有指定截止月")
    last = pd.Period(end, freq="M")
    if isinstance(cfg, Anomaly):
        requested = [str(last-i) for i in range(cfg.window, -1, -1)]
    else:
        if cfg.period == "custom" and not cfg.start:
            raise ValueError("跨期分析请提供起始月份")
        start = cfg.start if cfg.period == "custom" else str(last-(12 if cfg.period=="yoy" else 1))
        if start >= end or (cfg.start and cfg.start != start):
            raise ValueError("起止月份与所选比较方式不符")
        requested = [start,end]
    if not set(requested) <= set(months):
        raise ValueError("当前筛选下缺少所需月份，不能用其他月份替代或插值")
    df = df[df.month.isin(requested)]
    weighted = cfg.basis == "balance"
    if weighted and (not monetary(df) or df.closing_principal_balance.dropna().lt(0).any()):
        raise ValueError("本金口径要求完整单一币种、非负本金")
    if df.closing_dpd.dropna().lt(0).any():
        raise ValueError("请先核查负逾期天数")

    def measure(g):
        return delinquency_rate(g,cfg.threshold,weighted)

    periods, groups = [], []
    for month in requested:
        g = df[df.month.eq(month)]
        rate = measure(g)
        if rate.value is None or not np.isfinite([rate.value,rate.numerator,rate.denominator]).all():
            raise ValueError(f"{month} 缺少有效分母或数值无效")
        periods.append(dict(month=month,rate=rate.value,numerator=rate.numerator,
                            denominator=rate.denominator,valid=rate.observations,excluded=len(g)-rate.observations))
        groups.append(g)
    result = dict(measure=f"DPD{cfg.threshold}+" + ("本金占比" if weighted else "账户占比"),
                  periods=periods, filters=filters, method=cfg.model_dump(),
                  warning="小样本需复核，统计关联不证明业务因果。")
    if weighted:
        result["currency"] = str(df.currency.iloc[0])
    if isinstance(cfg, Anomaly):
        values = np.array([p["rate"] for p in periods])
        history = values[:-1]
        if cfg.method == "iqr":
            a,b = np.percentile(history,[25,75])
            width = b-a
            low,high = a-1.5*width,b+1.5*width
        else:
            width = history.std()
            low,high = history.mean()-3*width,history.mean()+3*width
        result.update(lower=float(low),upper=float(high),anomaly=(
            bool(values[-1]<low or values[-1]>high) if width>1e-12 else None))
        if cfg.method == "iqr":
            result.update(q1=float(a),q3=float(b),iqr=float(width),multiplier=1.5)
        else:
            result.update(mean=float(history.mean()),std=float(width),multiplier=3)
        if result["anomaly"] is None:
            result["warning"] = "历史离散度为零，无法可靠判别异常"
        return result
    change = (periods[1]["rate"] - periods[0]["rate"])*100
    result.update(change_pp=change,change_display=f"{change:+.2f} 个百分点",relative_change=(
        periods[1]["rate"]/periods[0]["rate"]-1 if periods[0]["rate"] else None))
    if isinstance(cfg, Contribution):
        dim = cfg.dimension
        if dim not in df or df[dim].isna().all() or df[dim].nunique(dropna=False)>30:
            raise ValueError("该分组不可用或超过 30 组")
        by_period = []
        for g,p in zip(groups,periods):
            pieces = {}
            for label,part in g.groupby(g[dim].astype("string").fillna("未知"), sort=True):
                rate = measure(part)
                pieces[str(label)] = dict(share=rate.denominator/p["denominator"], rate=rate.value,
                                          impact=rate.numerator/p["denominator"])
            by_period.append(pieces)
        parts = []
        for key in sorted(set(by_period[0]) | set(by_period[1])):
            a,b = [x.get(key,dict(share=0,rate=None,impact=0)) for x in by_period]
            parts.append(dict(group=key,base=a,current=b,contribution_pp=100*(b["impact"]-a["impact"])))
        if not np.isclose(sum(p["contribution_pp"] for p in parts),change,atol=1e-8):
            raise ValueError("贡献和与总体变化不一致")
        result.update(dimension=DIMENSIONS[dim],parts=sorted(parts,key=lambda p:-abs(p["contribution_pp"])),
                      definition="两期该组逾期分子占全体有效分母之差，单位为百分点。")
    return result


def summary(result):
    """Render only validated aggregates when generated prose cannot be grounded."""
    first,last = result["periods"][0],result["periods"][-1]
    head = f"{result['measure']} · {last['month']} 为 {last['rate']:.2%}"
    if "anomaly" in result:
        label = {True:"超出区间",False:"未超出区间",None:"无法判定"}[result["anomaly"]]
        return (f"{head}。历史区间 {result['lower']:.2%} 至 {result['upper']:.2%}，"
                f"{label}。{result['warning']}")
    text = (f"{head}，{first['month']} 为 {first['rate']:.2%}，"
            f"变化 {result['change_pp']:+.2f} 个百分点。")
    for part in result.get("parts",[]):
        text += f"\n- {part['group']} 贡献 {part['contribution_pp']:+.2f} 个百分点"
    if result.get("parts"):
        text += f"\n- 贡献合计 {result['change_pp']:+.2f} 个百分点（按未舍入值计算）"
    return text + "\n\n" + result["warning"]
