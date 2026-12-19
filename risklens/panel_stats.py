"""Local answers computed from one displayed aggregate. No contract access or model calls."""
import re
from math import isfinite

import pandas as pd

HIGH = r"最高|最大|最差|最严重|第一|居首|领先|最突出|最危险|最糟|最坏"
LOW = r"最低|最小"
RANK = HIGH + "|" + LOW + r"|排名|排行|第几|排第|多少|差距|差多少|相差|高出|低于|高于|比第|对比|比较|趋势|走势"
MONTH = re.compile(r"(?:(20\d{2})\s*[-年./]\s*(1[0-2]|0?[1-9])(?!\d)月?|(?<![\d\-])(?P<short>1[0-2]|0?[1-9])月(?!龄))")
AGE = re.compile(r"MOB\s*(\d+)|第\s*(\d+)\s*个?月龄", re.I)


def mob_numbers(text):
    return [int(a or b) for a, b in AGE.findall(text)]


def vintage_table(payload):
    data = pd.DataFrame(payload["rows"])
    if "放款批次" not in data:
        return None
    cols = [c for c in data if re.fullmatch(r"MOB\d+", c)]
    if not cols or data["放款批次"].duplicated().any():
        return None
    table = data.set_index("放款批次")[cols].apply(pd.to_numeric, errors="coerce")
    table.columns = [int(c[3:]) for c in cols]
    return table.sort_index(axis=1)


def span(ages):
    if len(ages) == 1:
        return f"MOB{ages[0]}"
    if ages[-1] - ages[0] + 1 == len(ages):
        return f"MOB{ages[0]}–MOB{ages[-1]}"
    return "、".join(f"MOB{i}" for i in ages)


def leaders(table, low=False):
    """Only compare cohorts in the same column with at least two observations."""
    usable = table.loc[:, (table.columns > 0) & (table.count() >= 2)]
    ranks = usable.rank(ascending=low, method="min")
    return usable, ranks.eq(1)


def gap_detail(series, low=False):
    ordered = series.dropna().sort_values(ascending=low)
    if len(ordered) < 2 or ordered.iloc[0] == ordered.iloc[1]:
        return ""
    gap = abs(ordered.iloc[0] - ordered.iloc[1]) * 100
    return f"，比第二名{'低' if low else '高'} {gap:.2f} 个百分点"


def winners_summary(table, low=False, detail=False):
    usable, wins = leaders(table, low)
    if usable.empty:
        return "当前没有两个批次能在 MOB1 及以后的同一月龄比较。"
    label = "最低" if low else "最高"
    common = wins.index[wins.all(axis=1)].tolist()
    if common:
        ages = list(usable.columns)
        end = ages[-1]
        tie = "（含并列）" if (wins.sum() > 1).any() else ""
        names = "、".join(common)
        msg = f"{names} 批次在 {span(ages)} 的累计 DPD30+ 均为{label}{tie}。"
        msg += f"MOB{end} 为 {usable.loc[common[0], end]:.2%}{gap_detail(usable[end], low)}。"
        if not detail:
            return msg
    else:
        msg = f"各月龄的{label}批次不同。"
    groups = {}
    for age in usable:
        names = "、".join(wins.index[wins[age]])
        groups.setdefault(names, []).append(age)
    if detail:
        return msg + "\n\n" + "\n".join(
            f"- MOB{i} · {'、'.join(wins.index[wins[i]])} · {usable[i][wins[i]].iloc[0]:.2%}" for i in usable)
    names, ages = max(groups.items(), key=lambda pair: len(pair[1]))
    end = ages[-1]
    value = usable[end][wins[end]].iloc[0]
    others = "，".join(f"{span(aa)} 为 {nn}" for nn, aa in groups.items() if nn != names)
    return (f"{names} 在 {span(ages)} {'并列' if wins[end].sum()>1 else ''}{label}，"
            f"MOB{end} 为 {value:.2%}{gap_detail(usable[end], low)}。其余可比月龄中，{others}。")


def one_age(table, age, target, low):
    if age not in table or table[age].count() == 0:
        return f"MOB{age} 暂无有效观测。"
    values = table[age].dropna().sort_values(ascending=low)
    label = "最低" if low else "最高"
    if target and target not in values:
        return f"{target} 的 MOB{age} 还没有有效观测。"
    if len(values) == 1:
        return f"MOB{age} 只有 {values.index[0]} 一个批次有值（{values.iloc[0]:.2%}），无法排名。"
    top = values[values == values.iloc[0]]
    if target and target not in top:
        rank = int(values.rank(method="min", ascending=low)[target])
        return (f"{target} 在 MOB{age} 为 {values[target]:.2%}，"
                f"从{'低到高' if low else '高到低'}排第 {rank}。{top.index[0]} {label}（{top.iloc[0]:.2%}）。")
    if len(top) == len(values):
        return f"MOB{age} 所有可比批次并列，均为 {values.iloc[0]:.2%}。"
    return (f"MOB{age} {'、'.join(top.index)} {'并列' if len(top)>1 else ''}{label}，"
            f"为 {values.iloc[0]:.2%}{gap_detail(values, low)}。")


def check_cohort(table, target, low=False, detail=False):
    usable, wins = leaders(table, low)
    ages = list(usable.loc[target].dropna().index)
    if not ages:
        return f"{target} 在 MOB1 以后暂时没有可比较的同月龄数据。"
    label = "最低" if low else "最高"
    missed = [i for i in ages if not wins.loc[target, i]]
    tied = [i for i in ages if wins.loc[target, i] and wins[i].sum() > 1]
    if missed:
        msg = f"{target} 并非一直{label}。{one_age(table, missed[0], target, low)}"
    else:
        msg = f"是的，{target} 批次在可比的 {span(ages)} 均为{label}。"
        if tied:
            msg += f"{span(tied)} 为并列{label}。"
        end = ages[-1]
        msg += f"MOB{end} 为 {usable.loc[target, end]:.2%}{gap_detail(usable[end], low)}。"
    if detail:
        msg += "\n\n" + "\n".join("- " + one_age(table, i, target, low) for i in ages)
    return msg


def resolve_months(question, table):
    found = []
    for year, month, short in MONTH.findall(question):
        if short:
            matches = [m for m in table.index if m.endswith(f"-{int(short):02d}")]
            if len(matches) != 1:
                return [], f"请补充 {int(short)} 月的放款年份。"
            key = matches[0]
        else:
            key = f"{year}-{int(month):02d}"
        if key not in table.index:
            return [], f"当前图中没有 {key} 这个放款批次。"
        if key not in found:
            found.append(key)
    return found, None


def vintage_answer(table, q, history, detail):
    if re.search(r"本金|金额|核销|余额|合同数|人数|地区|渠道|自然月|原因|预测|同比|环比|坏账金额", q):
        return None
    low = bool(re.search(LOW, q))
    if low and re.search(HIGH, q):
        return None
    ages = mob_numbers(q)
    targets, error = resolve_months(q, table)
    if error:
        return error
    if not targets and re.search(r"它|这个批次|该批次|那批|比第二|高出|差多少|相差|一直|都是|那.*呢", q):
        for turn in reversed(history[-6:]):
            previous = turn["content"]
            if not ages and mob_numbers(previous) and re.search(r"比第二|高出|差多少|相差", q):
                ages = [mob_numbers(previous)[-1]]
            if MONTH.search(previous):
                targets, _ = resolve_months(previous, table)
                if len(targets) > 1 and turn["role"] == "assistant":
                    targets = targets[:1]
                break
    interval = re.search(r"MOB\s*(\d+)\s*[-~至到–]\s*(?:MOB\s*)?(\d+)", q, re.I)
    if interval:
        start, end = map(int, interval.groups())
        if end < start or end - start > 120:
            return "请确认要比较的起止月龄。"
        ages = list(range(start, end + 1))
    if len(targets) > 2:
        return None
    target = targets[0] if targets else None
    if len(ages) > 1:
        if len(targets) > 1:
            return None
        if interval and start > 0 and all(i in table and table[i].count() >= 2 and
                                          (not target or pd.notna(table.loc[target, i])) for i in ages):
            subset = table[ages]
            return check_cohort(subset, target, low, detail) if target else winners_summary(subset, low, detail)
        if len(ages) <= 8:
            return "\n\n".join(one_age(table, i, target, low) for i in ages)
        return "所选月龄中存在不可比较的列，请缩小月龄范围。"
    if len(targets) == 2:
        a, b = targets
        both = table.loc[targets].dropna(axis=1)
        common = [i for i in both if i > 0]
        if not ages and not common:
            return "这两个批次在 MOB1 以后还没有共同观测。"
        i = ages[0] if ages else common[-1]
        if i not in both:
            return f"两个批次在 MOB{i} 没有完整的共同观测。"
        delta = (both.loc[a, i] - both.loc[b, i])*100
        diff = f"前者{'高' if delta > 0 else '低'} {abs(delta):.2f} 个百分点" if delta else "两者持平"
        return f"MOB{i} 的累计 DPD30+，{a} 为 {both.loc[a,i]:.2%}，{b} 为 {both.loc[b,i]:.2%}，{diff}。"
    if ages:
        result = one_age(table, ages[0], target, low)
    elif target and re.search(r"排名|第几", q) and not re.search(HIGH+"|"+LOW, q):
        usable, _ = leaders(table, low)
        row = usable.loc[target].dropna()
        if row.empty:
            return f"{target} 暂无可比月龄。"
        result = one_age(table, row.index[-1], target, low)
    elif target and re.search(HIGH+"|"+LOW, q):
        result = check_cohort(table, target, low, detail)
    elif target:
        row = table.loc[target].dropna()
        if row.empty:
            return f"{target} 暂无有效观测。"
        result = f"{target} 最近可见的 MOB{row.index[-1]} 累计 DPD30+ 为 {row.iloc[-1]:.2%}。"
        if len(row) > 1 and (detail or re.search("趋势|走势", q)):
            result += "、".join(f"MOB{i} 为 {v:.2%}" for i, v in row.items())+"。"
    elif re.search(HIGH+"|"+LOW+"|排名|排行", q):
        result = winners_summary(table, low, detail)
    else:
        return None
    if "坏账" in q or "不良率" in q:
        result = "按图中的累计 DPD30+ 看，" + result + "这是累计逾期指标，不等同于坏账率或不良率。"
    return result


def panel_calculation(payload, question, history, detail=False):
    """Return None for questions that cannot be resolved unambiguously here."""
    if not re.search(RANK+"|多高|几个点", question) and not mob_numbers(question) and not MONTH.search(question):
        return None
    if re.search(r"为什么|为何|建议|(?<!别)(?<!不要)解释|原因|怎么|预测|会不会|同时|如何|分别|连续上涨|涨幅|降幅|变化最大|增幅|哪.*月龄|哪个MOB", question, re.I):
        return None
    table = vintage_table(payload)
    if table is not None:
        return vintage_answer(table, question, history, detail)
    if (payload.get("kind") == "kpi" and re.fullmatch(r"(?:这个指标|当前|现在|本月|数值|的值|这里|值|是|有|为|具体|到底|请问|多少|多高|[\s?？])+", question)
            and re.search("多少|多高", question)):
        v = payload["rows"][0].get("值")
        if isinstance(v, (float, int)) and isfinite(v):
            unit = payload["unit"]
            shown = f"{v:.2%}" if unit == "%" else f"{v:,.2f}".removesuffix(".00") + unit
            return f"{payload['title']}为 {shown}。"
    if payload.get("kind") not in ("line", "rank", "stack") or not re.search(HIGH+"|"+LOW, question):
        return None
    if re.search(r"坏账|核销率|不良率|同比|环比|差距|比上|趋势|走势", question) or MONTH.search(question) or (
        re.search(HIGH, question) and re.search(LOW, question)):
        return None
    frame = pd.DataFrame(payload["rows"])
    axis, *metrics = frame.columns
    matches = [k for k in metrics if k in question or k.replace("账户占比", "") in question]
    if len(metrics) > 1 and len(matches) != 1:
        return "你想比较哪项指标？可以选" + "、".join(metrics) + "。"
    key = matches[0] if matches else metrics[0]
    if any(s.lower() not in key.lower() for s in re.findall(r"dpd\d+|本金|合同数|账户|回收率", question, re.I)):
        return None
    values = pd.to_numeric(frame.set_index(axis)[key], errors="coerce").dropna()
    values = values[values.map(isfinite)]
    if len(values) < 2:
        return "当前有效观测不足两组，无法排名。"
    low = bool(re.search(LOW, question))
    value = values.min() if low else values.max()
    names = "、".join(map(str, values.index[values == value]))
    unit = payload["unit"]
    shown = f"{value:.2%}" if unit == "%" else f"{value:,.2f} {unit}"
    return f"{names} 的{key}{'最低' if low else '最高'}，为 {shown}。"
