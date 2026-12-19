"""Scope and evidence for the post-loan report. No model calls or raw IDs in outputs."""
import numpy as np
import pandas as pd

from .portfolio import DIMENSIONS, summary_table, monetary, collections, vintage
from .features import delinquency_rate
from .skill_exports import html_report, word_report

STAGES = ["M0", "M1", "M2", "M3", "M4", "M5", "M6", "M6+"]
CHAPTERS = ["01 核心结论", "02 资产规模", "03 资产质量", "04 M0/M1/M2/M3/M4/M5/M6/M6+ 分布、滚动率、恢复正常率",
            "05 客群画像", "06 催收与回收", "07 放款批次 Vintage", "08 风险贡献",
            "09 策略建议", "10 数据质量与口径"]
RATE = "DPD30+账户占比"


def stage_no(days):
    return np.ceil(days.where(days.ge(0)) / 30).clip(upper=7).astype("Int64")


def pct(value):
    return "—" if pd.isna(value) else f"{value:.2%}"


def scope_frame(df, opts):
    end = opts["end"]
    length = {"最近一个月": 1, "近三个月": 3, "近半年": 6}.get(opts["span"])
    if opts["kind"] == "季度报告":
        length = 3
    start = (str(pd.Period(end, freq="M") - length + 1) if length else
             opts["start"] if opts["span"] == "自定义" else df.month.min())
    if start > end:
        raise ValueError("起始月份不能晚于截至月份。")
    history = df[df.month.le(end)]
    if opts["stages"]:
        if "closing_dpd" not in history:
            raise ValueError("选取账龄客群需要月末逾期天数。")
        latest = history[history.month.eq(end)]
        ids = latest.loc[stage_no(latest.closing_dpd).isin([STAGES.index(s) for s in opts["stages"]]), "account_id"]
        history = history[history.account_id.isin(ids)]
    scoped = history[history.month.ge(start)].copy()
    if scoped.empty or not scoped.month.eq(end).any():
        raise ValueError("所选月份与客群没有匹配合同，请调整分析范围。")
    return history, scoped


def check(df, opts):
    history, sample = scope_frame(df, opts)
    if not opts["chapters"]:
        raise ValueError("请至少选择一个报告章节。")
    dims = "、".join(DIMENSIONS[k] for k in opts["dimensions"]) or "未选择"
    group = "、".join(opts["stages"]) or "全部资产"
    return (f"{opts['kind']} · {opts['use']} · {opts['fmt']}\n"
            f"实际覆盖 {sample.month.min()} 至 {sample.month.max()}，共 {sample.month.nunique()} 个月、{len(sample):,} 条快照"
            f" · 截至月客群 {group}\n维度 {dims}\n" + "、".join(sorted(opts["chapters"])))


def stage_table(history, end):
    """Month-end composition and transition denominators are intentionally separate."""
    now = history.loc[history.month.eq(end)].copy()
    prior = history.loc[history.month.eq(str(pd.Period(end, freq="M") - 1))]
    previous = prior.set_index("account_id").closing_dpd
    opening = now.account_id.map(previous)
    if "opening_dpd" in now:
        opening = now.opening_dpd.fillna(opening)
    start, finish = stage_no(opening), stage_no(now.closing_dpd)
    matched = start.notna() & finish.notna()
    rows = []
    for i, stage in enumerate(STAGES):
        cohort = matched & start.eq(i)
        count = int(finish.eq(i).sum())
        rows.append({"阶段": stage, "月末合同数": count, "月末占比": pct(count / finish.count() if finish.count() else None),
                     "期初可配对": int(cohort.sum()),
                     "滚动率（转入下一档）": pct(finish[cohort].eq(i+1).mean()) if i < 7 else "—",
                     "转入任一更深阶段": pct(finish[cohort].gt(i).mean()) if i < 7 else "—",
                     "恢复正常率": pct(finish[cohort].eq(0).mean()) if i else "—"})
    note = (f"{end} 月末分布以有效 DPD 合同为分母，缺失 {finish.isna().sum()} 份。M0 为 0 天，M1–M6 每 30 天一档，"
            "M6+ 为 181 天及以上。期初优先取月初 DPD，缺失时匹配上月末同合同。"
            f"可配对 {matched.sum():,} 份。按期初各档可配对合同计，滚动率为转入下一档的比例，"
            "转入任一更深阶段还包含跳档，恢复正常率为逾期转 M0 的比例。")
    overdue = matched & start.gt(0)
    if overdue.any():
        note += " 期初逾期合同整体恢复正常率 " + pct(finish[overdue].eq(0).mean()) + "。"
    return note, pd.DataFrame(rows)


def generate(df, opts, scope):
    history, sample = scope_frame(df, opts)
    end = opts["end"]
    latest = sample[sample.month.eq(end)]
    has_dpd = "closing_dpd" in latest and latest.closing_dpd.notna().any()
    money = monetary(sample)
    base = sample if money else sample.drop(columns=["closing_principal_balance", "arrears"], errors="ignore")
    totals = summary_table(base, "month", "观察月")
    sections = []
    selected = set(opts["chapters"])

    def add(num, body, table=None):
        if CHAPTERS[num-1] in selected:
            sections.append((CHAPTERS[num-1], body, table))

    def rates(table):
        view = table.copy()
        for col in view:
            if col.endswith(("率", "占比")) or col.startswith("MOB"):
                view[col] = view[col].map(pct)
        return view

    current = f"{end} 共 {len(latest):,} 份合同。"
    if has_dpd:
        rate = delinquency_rate(latest, 30)
        current += f" DPD30+ 账户占比 {pct(rate.value)}（{rate.numerator:,}/{rate.denominator:,}）。"
        prev = sample[sample.month.eq(str(pd.Period(end, freq="M") - 1))]
        if not prev.empty and prev.closing_dpd.notna().any():
            change = rate.value - delinquency_rate(prev, 30).value
            current += f" 较上月变化 {change * 100:+.2f} 个百分点。"
    else:
        current += "缺少有效期末 DPD，无法判断当月逾期表现。"
    if opts["stages"]:
        current += " 历史表现仅代表截至月入选合同，不能外推至全部资产。"
    focus = {"管理层汇报": "重点关注资产规模与风险集中度。", "业务复盘": "复盘时对照迁移与回收表现。",
             "风险监测": "对比相邻观察月的风险变化。"}[opts["use"]]
    add(1, current + focus)
    scale = ["观察月", "合同数", "客户数", "未偿本金", "期末逾期欠款"]
    add(2, "按月末快照统计，跨月不累加余额。" + (f" 金额单位 {sample.currency.iloc[0]}。" if money else "币种不完整或不唯一，已省略金额。"),
        totals[[c for c in scale if c in totals]])
    if "closing_dpd" in sample:
        totals["DPD90+账户占比"] = totals["观察月"].map(
            {m: delinquency_rate(g, 90).value for m, g in sample.groupby("month")})
    quality = [c for c in totals if c.endswith(("率", "占比"))]
    add(3, "逾期天数达到对应阈值即计入。账户口径按合同计数，本金口径按有效未偿本金加权。" if quality else "缺少有效月末 DPD。",
        rates(totals[["观察月", *quality]]) if quality else None)
    if CHAPTERS[3] in selected:
        if "closing_dpd" in history:
            add(4, *stage_table(history, end))
        else:
            add(4, "缺少月末 DPD，无法划分 M0 至 M6+ 或计算迁移。")

    groups = []
    lead = ""
    if any(CHAPTERS[i] in selected for i in (4, 7, 8)):
        for dim in opts["dimensions"]:
            if dim not in latest:
                continue
            for label, group in latest.groupby(dim, observed=True, dropna=False):
                row = {"维度": DIMENSIONS[dim], "分组": str(label) if pd.notna(label) else "未知", "合同数": len(group)}
                if money and "closing_principal_balance" in group:
                    row["未偿本金"] = group.closing_principal_balance.sum(min_count=1)
                if has_dpd:
                    r = delinquency_rate(group, 30)
                    row.update({"DPD30+合同数": r.numerator, RATE: pct(r.value),
                                "风险贡献占比": pct(r.numerator / rate.numerator if rate.numerator else None)})
                groups.append(row)
    profile = pd.DataFrame(groups)
    add(5, ("按截至月统计，各维度分别分组。" + (f"金额单位 {sample.currency.iloc[0]}。" if "未偿本金" in profile else "")
            + ("仅展示前 50 组。" if len(profile)>50 else "")) if groups else "没有选取可用的分组维度。",
        profile.drop(columns=["风险贡献占比"], errors="ignore").head(50) if groups else None)
    if CHAPTERS[5] in selected:
        panels = []
        collections(panels, sample, latest, str(sample.currency.iloc[0]) if money else "")
        metrics = [f"{p.title} {pct(p.data.iat[0,0]) if p.unit=='%' else str(p.data.iat[0,0])+p.unit}" for p in panels if p.kind == "kpi"]
        table = next((rates(p.data) for p in panels if p.kind != "kpi"), None)
        add(6, "，".join(metrics) or "缺少截至月可用的分案或回收指标。", table)
    if CHAPTERS[6] in selected:
        panels = []
        if "origination_month" in history:
            vintage(panels, history[history.origination_month.ge(sample.month.min())], end, {})
        tri = next((p for p in panels if p.kind == "vtable"), None)
        if tri is not None:
            add(7, tri.note + " 仅展示分析期内最近 12 个放款批次及前 12 期。", rates(tri.data.tail(12).iloc[:, :13]))
        else:
            add(7, "需要放款月份、月末 DPD 和从放款月开始的有效快照，当前无可展示批次。")
    if groups and has_dpd and rate.numerator:
        ranked = profile.sort_values("DPD30+合同数", ascending=False)
        top = ranked.iloc[0]
        lead = (f"{top['维度']}「{top['分组']}」占当月 DPD30+ 合同的 {top['风险贡献占比']}，"
                f"该组内的 DPD30+ 账户占比为 {top[RATE]}。")
        add(8, lead + " 各维度存在交叉，贡献不能直接相加。以下展示逾期合同数前十的分组。", ranked.head(10))
    else:
        add(8, "没有可分组的 DPD30+ 合同，无法计算贡献。")
    add(9, focus + (lead + " 建议核对该组合同规模与逾期率，区分规模效应和组内表现变化。"
                    if lead else " 优先核对观察月份完整性、逾期口径和客群覆盖。") + " 分组差异不能单独证明因果。")
    add(10, "统计单位为合同月快照。缺失 DPD 不按正常处理，空分母以 — 表示。未观察到的月份不插值。",
        pd.DataFrame({"字段": list(sample), "缺失条数": sample.isna().sum().to_numpy()}))
    return {"files": report_files(scope, sections, opts["fmt"].startswith("Word")),
            "sections": sections, "print_pdf": opts["fmt"].startswith("PDF")}


def report_files(scope, sections, include_word, plots=None):
    title = "贷后风控分析报告"
    files = {title + ".html": html_report(title, scope, sections, plots)}
    if include_word:
        files[title + ".docx"] = word_report(title, scope, sections)
    return files
