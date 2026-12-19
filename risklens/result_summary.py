"""Read the displayed aggregates without changing filters or generating a report."""
import re
from html import escape

import pandas as pd

from .portfolio import TABS
from .skill_report import CHAPTERS, RATE

NUM = r"(10|0?[1-9]|[一二三四五六七八九十])"
PARTS = re.compile(r"(?<!\d)第?" + NUM + r"(?:(?:章|页|部分)?[-—–~～到至]第?" + NUM + r")?(部分|页|块|章(?:节)?)")
MISSING = "当前看板缺少可用数据，无法判断。"


def number(value):
    return int(value) if value.isdigit() else "一二三四五六七八九十".index(value) + 1


def wants_summary(q, ready):
    if re.search("评分卡|征信报告|不要|不用|取消|修改|调整|只看|仅看|分母|定义|公式|怎么计算|是什么|为什么|如何|扩写|改写|丰富|(?:撰写|写一份|生成|制作|创建|新建)(?!的|好|完).{0,8}(?:报告|看板)", q):
        return False
    if not re.search("总结|概括|解读|分析一下|简单的?分析|逐[页章一]分析|小结|概述|讲讲|概览|梳理|解说|有哪些结论|重点风险|看板分析|报告分析|^(?:请|帮我|给我)*分析(?:这份|当前|这个)?(?:看板|报告)|(?:部分|章节|每页|各页).*分析", q):
        return False
    if "看板" in q or "报告" in q:
        return True
    return ready and bool(PARTS.search(q) or re.search("每[一个]*部分|各个?部分|每一?页|逐[页章]|全部页面|各个?模块|每一?章|各章", q)
                          or re.fullmatch(r"(?:请|帮我|给我|再|简单)*(?:总结|概括|解读|分析)一下[。！!？?]*", q))


def metrics(page):
    values = []
    for panel in page:
        if panel.kind == "kpi":
            v = panel.data.iat[0, 0]
            value = f"{v:.2%}" if panel.unit == "%" else f"{v:,.0f}份" if panel.unit == "份" else f"{v:,.2f} {panel.unit}"
            values.append((panel.title, f"{panel.title} {value}" + ("，" + panel.delta if panel.delta else "")))
    return dict(values)


def segment(page, column):
    for p in page:
        if p.kind != "table" or column not in p.data:
            continue
        data = p.data.dropna(subset=[column]).sort_values(column, ascending=False)
        if data.empty:
            continue
        top = data.iloc[0]
        name = escape(str(top.iloc[0])[:60])
        base = f"，有效合同 {int(top['有效DPD合同数']):,} 份" if "有效DPD合同数" in top else ""
        return f"按{data.columns[0]}分组，{name} 的{column}最高，为 {top[column]:.2%}{base}。"
    return MISSING


def vintage(page):
    for p in page:
        if p.kind != "vintage":
            continue
        for col in reversed(p.data.columns[1:]):
            rows = p.data.dropna(subset=[col]).sort_values(col, ascending=False)
            if len(rows) >= 2:
                hi, lo = rows.iloc[0], rows.iloc[-1]
                return (f"在 {col} 有完整观测的 {len(rows)} 个批次中，累计 DPD30+ 占比"
                        f"从 {lo[col]:.2%}（{lo.iloc[0]}）到 {hi[col]:.2%}（{hi.iloc[0]}）。")
        return "尚无两个批次可在相同 MOB 下比较，空白不计为零。"
    return MISSING


def summarize(ws, owner, question):
    if not ws or ws.stage != "DASHBOARD_READY" or ws.portfolio is None:
        return "请先完成字段确认、复核数据并生成看板，再让我总结看板内容。"
    try:
        ws.approved_frame(owner)
    except ValueError:
        return "当前数据批准已失效，请重新核对数据并生成看板。"
    return dashboard_digest(ws.portfolio, ws.filters, question)


def dashboard_digest(report, filters, question=""):
    """Concise, computed facts for each page, also available to the model."""
    if not any(report.pages):
        return "当前看板暂无可解读的组件，请检查筛选范围和可用字段。"
    overview, groups, moves, recovery, batches = report.pages
    cards = metrics(overview)
    scale = "；".join(v for k, v in cards.items() if k in ("合同数", "未偿本金"))
    quality = "；".join(v for k, v in cards.items() if "占比" in k)
    weighted = "DPD30+本金占比"
    if RATE in cards and weighted in cards:
        values = {p.title: p.data.iat[0, 0] for p in overview if p.kind == "kpi"}
        gap = (values[weighted] - values[RATE]) * 100
        if abs(gap) >= 0.005:
            insight = f"。本金占比较账户占比{'高' if gap > 0 else '低'} {abs(gap):.2f} 个百分点"
            quality += insight
            cards[weighted] += insight
    risk = segment(groups, RATE)
    contribution = segment(groups, "逾期本金贡献率")
    migration = "；".join(metrics(moves).values()) or MISSING
    collection = "；".join(metrics(recovery).values()) or MISSING
    batch = vintage(batches)
    coverage = "缺少有效 DPD 合同数，无法核验覆盖率。"
    for p in overview:
        if p.kind == "table" and "有效DPD合同数" in p.data:
            row = p.data.loc[p.data["观察月"].eq(report.period)].iloc[0]
            if pd.notna(row["有效DPD合同数"]):
                coverage = (f"共 {int(row['合同数']):,} 份合同，{int(row['有效DPD合同数']):,} 份有有效 DPD。"
                            "账户逾期率只用有效合同作分母。")
    header = f"**看板解读 · {report.period}**"
    if any(filters.values()):
        from .dashboard_filters import describe
        header += "（按已应用的筛选条件）" + describe(filters)
    match = PARTS.search(re.sub(r"\s+", "", question))
    if match:
        start, end = number(match[1]), number(match[2] or match[1])
    else:
        start, end = 1, len(TABS)
    if match and match[3] != "页":
        header += "\n\n看板共五页，以下按贷后报告的十个主题整理当前看板数据。"
        titles = [c.split(" ", 1)[1] for c in CHAPTERS]
        titles[3] = "逾期迁移"
        advice = ("建议先核对高逾期组的样本量和本金贡献，再决定复核优先级。"
                  if risk != MISSING else "建议先核对 DPD 覆盖情况和分组字段，再比较客群风险。")
        findings = [cards.get(RATE) or quality or scale, scale, quality, migration, risk,
                    collection, batch, contribution, advice, coverage]
    else:
        titles = TABS
        findings = ["；".join(cards.values()), " ".join(x for x in (risk, contribution) if x != MISSING),
                    migration, collection, batch]
    if start > end or end > len(titles):
        return "看板共五页，请指定第 1–5 页，或按第 01–10 部分解读。"
    return header + "".join(f"\n\n**{i:02} {titles[i-1]}**　{findings[i-1] or MISSING}"
                            for i in range(start, end+1))


def report_detail(n, table):
    """Use the exported table's scope, including its limits and formatted percentages."""
    if table is None or table.empty:
        return ""
    row = table.iloc[-1]
    if n == 2:
        result = f"{row['观察月']} 共 {int(row['合同数']):,} 份合同。"
        if len(table) > 1:
            first = table.iloc[0]
            result += f"较 {first['观察月']} 净变化 {int(row['合同数'] - first['合同数']):+,} 份。"
        if "未偿本金" in row and pd.notna(row["未偿本金"]):
            result += f"未偿本金 {row['未偿本金']:,.2f}。"
        return result
    if n == 3:
        cols = [k for k in (RATE, "DPD30+本金占比", "DPD90+账户占比") if k in row]
        result = str(row["观察月"]) + " " + "，".join(f"{k} {row[k]}" for k in cols) + "。"
        if RATE in table and len(table) > 1:
            rates = pd.to_numeric(table[RATE].str.rstrip("%"), errors="coerce")
            delta = rates.iloc[-1] - rates.iloc[0]
            if pd.notna(delta):
                result += f"按表中展示值，DPD30+ 账户占比较 {table.iloc[0]['观察月']} 变化 {delta:+.2f} 个百分点。"
        return result
    if n == 4:
        m1 = table.loc[table["阶段"].eq("M1")].iloc[0]
        if m1["期初可配对"]:
            return (f"期初 M1 可配对 {m1['期初可配对']} 份，转入 M2 的比例为 "
                    f"{m1['滚动率（转入下一档）']}，恢复正常率为 {m1['恢复正常率']}。")
        return "期初 M1 无可配对合同，无法判断滚动率。"
    if n == 5:
        top = table.loc[table["合同数"].idxmax()]
        return f"表内按合同数排名，{top['维度']}中的「{escape(str(top['分组']))}」居首，共 {top['合同数']:,} 份。"
    if n == 7:
        for col in reversed(table.columns[1:]):
            values = pd.to_numeric(table[col].str.rstrip("%"), errors="coerce").dropna()
            if len(values) >= 2:
                return f"{col} 可比较 {len(values)} 个批次，累计 DPD30+ 从 {values.min():.2f}% 到 {values.max():.2f}%。"
    if n == 10:
        return f"报告列出的 {len(table)} 个字段中，{table['缺失条数'].gt(0).sum()} 个有缺失。"
    return ""


def report_summary(output, match):
    sections = {int(t[:2]): (t, body, table) for t, body, table in output["sections"]}
    wanted = list(sections)
    if match:
        start, end = number(match[1]), number(match[2] or match[1])
        if end < start:
            return "请从小到大指定章节范围，例如第 03–05 章。"
        wanted = range(start, end + 1)
    lines = ["**贷后报告解读**　" + " · ".join(output["scope"].splitlines()[:2])]
    for n in wanted:
        if n in sections:
            title, body, table = sections[n]
            detail = report_detail(n, table)
            lines.append(f"**{title}**　{detail}{body}")
    omitted = [f"{n:02}" for n in wanted if n not in sections]
    if omitted:
        lines.append("本次报告未包含以下章节，已跳过：" + "、".join(omitted) + "。")
    return "\n\n".join(lines)


def answer(ws, owner, question, output, active, last):
    q = re.sub(r"\s+", "", question)
    match = PARTS.search(q)
    dashboard = ws is not None and ws.portfolio is not None and ws.stage == "DASHBOARD_READY"
    report = ws is not None and output and output["artifact"] == ws.artifact_id and ws.receipt
    named_board = "看板" in q or "页" in q
    named_report = "报告" in q or "章" in q
    if named_board and named_report:
        return "希望先解读五页看板，还是贷后报告的章节？"
    if named_board and dashboard:
        return summarize(ws, owner, q)
    if named_report or (report and (not dashboard or active == "report" or last == "report")):
        if not report:
            return "当前数据还没有已生成的报告。请从 Skill 选择贷后风控分析报告并确认生成。"
        try:
            ws.approved_frame(owner)
        except ValueError:
            return "当前报告的数据批准已失效，请重新核对数据。"
        prefix = "当前尚未生成看板，以下解读已生成的贷后报告。\n\n" if named_board else ""
        return prefix + report_summary(output, match)
    return summarize(ws, owner, q)
