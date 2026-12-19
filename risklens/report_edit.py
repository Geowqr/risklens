"""Session-local report commentary. Computed text, tables and scope stay immutable."""
import re

from .result_context import clean, numbers_grounded, records
from .skill_report import report_files


def changes_by_month(rows):
    """Give the model a separate comparison for each column, including differing trends."""
    changes = []
    for left, right in zip(rows, rows[1:]):
        change = {"从":left["观察月"],"至":right["观察月"]}
        for col in left:
            if col == "观察月":
                continue
            try:
                a, b = (float(str(row[col]).rstrip("%")) for row in (left,right))
            except ValueError:
                continue
            change[col] = "上升" if b>a else "下降" if b<a else "持平"
        changes.append(change)
    return changes


def latest_conflicts(note, table):
    """Check explicit latest-period claims for named metrics, including grouped claims."""
    if table is None or "观察月" not in table or len(table) < 2:
        return []
    latest = changes_by_month(records(table.tail(2)))[0]
    month = latest.pop("至")
    latest.pop("从")
    if not latest:
        return []
    labels = re.compile("|".join(re.escape(k) for k in sorted(latest,key=len,reverse=True)))
    directions = {"上升":"上升","上行":"上升","增加":"上升","增长":"上升","上涨":"上升",
                  "下降":"下降","回落":"下降","下行":"下降","减少":"下降","降低":"下降","持平":"持平"}
    conflict = set()
    for clause in re.split(r"[，,。；;！\n]",note):
        dates = re.findall(r"(?<!\d)(\d{4}-\d{2}|\d{1,2}\s*月)",clause)
        if dates and dates[-1].replace(" ","") not in (month,month[-2:]+"月",str(int(month[-2:]))+"月"):
            continue
        if re.search(r"若|如果|可能|预计|同比|假设|相比期初|尚未|并未|没有|未见|能否|是否|先升|先降",clause):
            continue
        claims = re.findall("|".join(directions),clause)
        if len(claims)!=1:
            continue
        before = clause.split(claims[0])[0]
        keys = labels.findall(before)
        if len(keys)>1 and not re.search(r"都|均|同向|一同|双双|同步",before):
            continue
        for key in keys:
            if latest[key] != directions[claims[0]]:
                conflict.add(key + "实际" + latest[key])
    return sorted(conflict)


def snapshot(report):
    chapters = {}
    for title, body, table in report.get("base_sections", report["sections"]):
        key = "R" + title[:2]
        item = {"title":title, "body":body, "comment":report.get("comments", {}).get(key, "")}
        if table is not None and not table.empty:
            item["count"] = len(table)
            if "观察月" in table:
                item["rows"] = records(table.iloc[-12:, :16])
                item["逐列变化"] = changes_by_month(item["rows"])
            else:
                item["rows"] = records(table.iloc[:12, :16])
            if len(table) > len(item["rows"]):
                item["提示"] = "仅展示部分行，需要完整比较时使用 read_result 分页。"
        chapters[key] = clean(item)
    return {"scope":clean(report["scope"]), "chapters":chapters}


def rebuild(report, comments):
    from .report_additions import formulas, chart
    plots = {}
    base = report.get("base_sections", report["sections"])
    sections = []
    for title, original, table in base:
        key = "R" + title[:2]
        features = report.get("features", {}).get(key, [])
        if "formula" in features:
            original += "\n\n计算公式\n" + formulas(key, original, table)
        if key in report.get("chart_specs", {}):
            from .chart_tools import make_plot, report_source
            plots[title] = make_plot(report["chart_specs"][key], report_source(report)[1])
        elif "chart" in features and (plot := chart(key, table)) is not None:
            plots[title] = plot
        note = comments.get(key)
        body = original + "\n\n解读\n" + note if note else original
        sections.append((title, body, table))
    word = any(name.endswith(".docx") for name in report["files"])
    files = report_files(report["scope"], sections, word, plots)
    return {**report, "base_sections":base, "sections":sections, "files":files,
            "plots":plots, "comments":comments, "revision":report.get("revision",0)+1}


def revise(report, args):
    """Validate the whole batch before replacing any preview or download."""
    scope, edits = args.get("scope"), args.get("edits")
    if (set(args) != {"scope","edits"} or scope not in ("all","selected")
            or not isinstance(edits,list) or not 1 <= len(edits) <= 10):
        raise ValueError("请指定编辑范围和需要修改的章节。")
    chapters = {"R"+s[0][:2]:s for s in report.get("base_sections", report["sections"])}
    comments = dict(report.get("comments", {}))
    changed, unsupported = [], []
    conflicts = []
    for edit in edits:
        if not isinstance(edit,dict) or set(edit) != {"id","text"}:
            raise ValueError("每处修改都需要 id 和 text。")
        key, note = edit["id"], edit["text"]
        if not isinstance(key,str) or key not in chapters or key in changed:
            raise ValueError("请使用当前报告中的章节编号，每章仅提交一次。")
        if not isinstance(note,str) or len(note)>1500 or (note and not note.strip()):
            raise ValueError("每章解读限 1500 字，删除已有解读请传空字符串。")
        title, original, table = chapters[key]
        if note:
            from .chat import unreadable
            if unreadable(note):
                raise ValueError(f"{key} 解读包含异常字符或工具指令，请改用正常中文重新提交。")
            # The source paragraph is rendered independently of editable commentary.
            note = note.strip().removeprefix(original).strip()
            note = re.sub(r"^(?:\*\*)?(?:解读|补充解读|本章解读)(?:\*\*)?(?:\s*[:：]|\n)\s*", "", note)
            if not note.strip():
                raise ValueError(f"{key} 需要新增解读内容，避免重复原文。")
        evidence = {"scope":report["scope"], "title":title, "body":original}
        if table is not None:
            evidence["rows"] = records(table)
        if not numbers_grounded(note, [evidence], {}):
            unsupported.append(key)
        if mismatches := latest_conflicts(note,table):
            conflicts.append(key+"（"+"、".join(mismatches)+"）")
        if note:
            comments[key] = note.strip()
        else:
            comments.pop(key, None)
        changed.append(key)
    if scope == "all" and set(changed) != set(chapters):
        raise ValueError("全篇修改需一次提交所有已生成章节：" + "、".join(chapters))
    if unsupported or conflicts:
        issues = []
        if unsupported:
            issues.append("、".join(unsupported) + " 含本章无法验证的数值，请改为定性分析。")
        if conflicts:
            issues.append("末两期方向不符："+"、".join(conflicts)+"。")
        raise ValueError("".join(issues)+"请更正并重新提交完整修改。")
    updated = rebuild(report, comments)
    updated["previous_comments"] = report.get("comments", {})
    updated.pop("previous_charts", None)
    updated["previous_features"] = report.get("features", {})
    updated["edited_ids"] = changed
    return updated
