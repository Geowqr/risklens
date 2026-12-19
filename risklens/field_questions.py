"""Read-only questions about the imported table, before approving any edits."""
import re
from datetime import datetime

from .data import FIELDS


def _columns(raw, draft, question, selected):
    # Prefer explicit names over stale selections, and longer names over substrings.
    names = {f"c{i}": str(col) for i, col in enumerate(raw.columns)}
    hits = []
    rest = question.casefold()
    for source, name in sorted(names.items(), key=lambda pair: -len(pair[1])):
        if name and name.casefold() in rest:
            hits.append(source)
            rest = rest.replace(name.casefold(), " ")
    if hits:
        return hits
    for field in draft["fields"]:
        target = field.get("target")
        if target in FIELDS:
            label, aliases = FIELDS[target]
            if any(s in question for s in (target, label, *aliases)):
                hits.append(field["source"])
    if hits:
        return hits
    if selected:
        return [key for key in selected if key in names]
    if "日期" in question or "时间" in question:
        return [key for key, name in names.items() if re.search("日期|时间|年月|date", name, re.I)]
    return list(names) if len(names) == 1 else []


def _date_format(value):
    match = re.fullmatch(
        r"(?P<date>\d{4}(?:年\d{1,2}月(?:\d{1,2}日)?|(?P<sep>[-./])\d{1,2}(?:(?P=sep)\d{1,2})?|\d{2}(?:\d{2})?))"
        r"(?P<time>[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?", value)
    if not match:
        return None
    date, sep, suffix = match["date"], match["sep"], match["time"]
    if sep:
        parts = date.split(sep)
        label = sep.join(["YYYY", "MM", "DD"][:len(parts)])
    elif "年" in date:
        parts = re.findall(r"\d+", date)
        label = "YYYY年MM月" + ("DD日" if len(parts) == 3 else "")
    else:
        parts = [date[:4], date[4:6]] + ([date[6:]] if len(date) == 8 else [])
        label = "YYYYMMDD" if len(parts) == 3 else "YYYYMM"
    try:
        datetime(*map(int, parts), *([1] if len(parts) == 2 else []))
        if suffix:
            datetime.fromisoformat("2000-01-01" + suffix)
            label += suffix[0] + ("HH:mm:ss" if suffix.count(":") == 2 else "HH:mm")
            if "." in suffix:
                label += ".fff"
        return label
    except ValueError:
        return None


def _format_answer(name, values, is_date):
    if values.empty:
        return f"原表中的「{name}」全为空，无法判断格式。"
    formats = {}
    unknown = 0
    for value, count in values.value_counts().items():
        fmt = _date_format(value) if is_date or not value.isdigit() else None
        if fmt:
            formats.setdefault(fmt, value)
        else:
            unknown += count
    if not formats:
        if is_date:
            return f"原表中的「{name}」没有可识别的日期格式，请核对原始值。"
        kind = "整数" if values.str.fullmatch(r"[+-]?\d+").all() else (
            "数值" if values.str.fullmatch(r"[+-]?\d+(?:\.\d+)?").all() else "文本或混合类型")
        return f"原表中的「{name}」为{kind}。"
    if len(formats) == 1 and not unknown:
        fmt, example = next(iter(formats.items()))
        readable = {"YYYY-MM-DD": "年-月-日", "YYYY-MM": "年-月", "YYYY/MM/DD": "年/月/日"}.get(fmt)
        description = f"{readable}（{fmt}）" if readable else fmt
        return f"原表中的「{name}」格式为{description}，例如 {example}。"
    parts = [f"{fmt}（如 {example}）" for fmt, example in formats.items()]
    if unknown:
        parts.append(f"{unknown:,} 条非空值无法识别为日期")
    return f"原表中的「{name}」格式不统一，" + "、".join(parts) + "。"


def query_fields(raw, draft, question, selected, operation, sources=()):
    """Read a bounded statistic locally. Never export raw column values."""
    if operation == "shape":
        return {"text": f"原表共 {len(raw):,} 行、{len(raw.columns)} 列。"}
    if operation not in ("format", "missing", "distinct"):
        raise ValueError("不支持的原表操作")
    keys = _columns(raw, draft, question, selected)
    explicit = any(str(c).casefold() in question.casefold() for c in raw)
    if sources and not explicit and not selected:
        keys = list(dict.fromkeys(sources))
    if not keys or (len(keys) > 1 and not selected and not explicit and not sources):
        return {"text": "请说出原表中的具体列名，或先勾选要查看的字段。"}
    answers = []
    targets = {f["source"]: f["target"] for f in draft["fields"]}
    for key in keys:
        if key not in targets:
            raise ValueError("所选字段已变化")
        index = int(key[1:])
        name = str(raw.columns[index])
        series = raw.iloc[:, index].dropna().astype(str).str.strip()
        values = series[series.ne("")]
        if operation == "format":
            is_date = (targets[key] in {"month", "origination_month", "snapshot_date", "writeoff_date", "assigned_date"}
                       or re.search(r"日期|时间|年月|月份|date|month", name, re.I))
            answers.append(_format_answer(name, values, is_date))
        elif operation == "missing":
            answers.append(f"原表中的「{name}」有 {len(raw)-len(values):,} 个空值，共 {len(raw):,} 行。")
        else:
            answers.append(f"原表中的「{name}」有 {values.nunique():,} 个不同的非空值。")
    return {"text": "\n\n".join(answers), "field_sources": keys if len(keys) == 1 else []}


def field_reply(raw, draft, text, selected=(), *, pending=True):
    """Compatibility entry point for simple local field inquiries."""
    from .router import rule_route
    from .knowledge import definition_reply
    plan = rule_route(text)
    if plan and plan.intent == "DATA_QUERY":
        return query_fields(raw, draft, text, selected, plan.operation)
    if pending and plan and plan.intent == "KNOWLEDGE_QUERY":
        return definition_reply(text)
    return None
