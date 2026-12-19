"""Declarative column operations. Never execute model-supplied code."""
import re
import pandas as pd
import numpy as np
from pydantic import Field

from .models import Transform, Strict
from .field_questions import _date_format

DATES = {"year":"年份", "month":"月份", "day":"日"}
BINARY = {"divide":"÷", "add":"+", "subtract":"−", "multiply":"×"}
ARITY = {**dict.fromkeys(DATES, 1), **dict.fromkeys(BINARY, 2),
         "constant":0, "copy":1, "drop":1}


def date_part(series, op):
    text = series.astype("string").str.strip()
    parts = {}
    index = list(DATES).index(op)
    for s in text.dropna().unique():
        fmt = _date_format(s)
        if fmt and (op != "day" or "DD" in fmt):
            digits = re.sub(r"\D", "", s)
            tokens = re.findall(r"\d+", s)
            parts[s] = int(([digits[:4], digits[4:6], digits[6:8]]
                            if len(tokens[0]) > 4 else tokens)[index])
        elif op == "year" and re.fullmatch(r"[1-9]\d{3}", s):
            parts[s] = int(s)
    result = text.map(parts).astype("Int64")
    if not result.notna().any():
        raise ValueError("所选列没有可提取的日期值，请核对来源字段")
    return result


def apply_steps(out, labels, kinds, changes, steps, reserved):
    for step in steps:
        op, name = step.op, step.name
        if len(step.sources) != ARITY[op]:
            raise ValueError("计算所需的来源列数量不正确")
        keys = []
        for src in step.sources:
            found = [k for k, label in labels.items() if label == src]
            if len(found) != 1:
                raise ValueError(f"来源字段「{src}」不存在或重名")
            keys.append(found[0])
        change = {"原字段":"、".join(step.sources), "标准字段":name, "处理":op}
        if op == "drop":
            if len(labels) <= 1:
                raise ValueError("请至少保留一个数据字段")
            key = keys[0]
            out.drop(columns=key, inplace=True)
            labels.pop(key)
            kinds.pop(key, None)
            changes.append(change)
            continue
        if not name.strip() or name in labels.values() or name in out or name in reserved or name.startswith("source__"):
            raise ValueError("新列名为空、重复或已被系统占用，请换一个名称")
        if re.search(r"^[\s=+@-]|[\r\n]", name):
            raise ValueError("请使用普通文本列名")
        if op in DATES:
            result = date_part(out[keys[0]], op)
        elif op == "copy":
            result = out[keys[0]]
        elif op == "constant":
            result = pd.Series(step.value or pd.NA, index=out.index, dtype="string")
        else:
            a, b = [pd.to_numeric(out[k], errors="coerce").astype("Float64") for k in keys]
            if op == "divide":
                change["分母为零"] = int(b.eq(0).sum())
                b = b.mask(b.eq(0))
            result = getattr(a, op)(b).replace([np.inf, -np.inf], pd.NA)
            if not result.notna().any():
                raise ValueError("两列没有可计算的数值对，请检查字段和分母")
        out[name] = result
        labels[name] = name
        kinds[name] = "numeric" if op in BINARY or op in DATES else "auto"
        change["结果为空"] = int(result.isna().sum())
        changes.append(change)


class Proposal(Strict):
    steps: list[Transform] = Field(default_factory=list, max_length=12)
    question: str = Field(default="", max_length=250)


def names_in(text: str, names: list[str]):
    if not names:
        return []
    pattern = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return list(dict.fromkeys(re.findall(pattern, text)))


def description(step):
    op, src = step["op"], step["sources"]
    if op in BINARY:
        return f" {BINARY[op]} ".join(src)
    if op in DATES:
        return f"从{src[0]}提取{DATES[op]}"
    return "复制"+src[0] if op == "copy" else "固定值或空列"


def request_kind(text):
    if re.search(r"不要(?!问)|不需要(?!问)|不用(?!问)|别删|不想|取消|先不|不删|无需|如何|怎么|为什么|假设|举例|是什么|有哪些|能否|会不会|能不能|是否(?:应该|需要|可以|建议)|有何影响|是多少|吗[?？]?$|[?？]$", text):
        return False
    return bool(re.search(r"提取|抽取|拆出|取出|取年份|复制.{0,20}列|(?:新增|增加|添加|新建|生成|派生|计算|加个?|做).{0,30}(?:列|字段)|删|去掉|移除|做比(?!较)|作比(?!较)|相除|除以|相加|相减|相乘|求和.{0,6}列|[÷×]", text))


def title(op, src):
    if op in DATES:
        return re.sub(r"(年月日?|日期|时间|月份|月)$", "", src[0]) + DATES[op]
    if op in BINARY:
        return BINARY[op].join(src)
    if op == "copy":
        return src[0] + "副本"
    return ""


def propose(text, names, selected, requester=None, answer="", pending=None):
    """Resolve straightforward requests locally. Only business ambiguity needs a reply."""
    pending = pending or {}
    if pending.get("ask") == "formula" and answer:
        text += "，" + answer
    match = re.search(r"(?:命名为?|取名为?|列名(?:为|是)|叫做?|名称为)[「“‘'\x22 ]*([\w]+)", text)
    name = match[1] if match else ""
    expr = text.replace(match[0], "") if match else text
    if not name:
        quoted = re.search(r"(?:新增|添加|增加|新建)(?:一)?列[「“‘'\x22]([^」”’'\x22]+)", expr)
        if quoted:
            name = quoted[1]
            expr = expr.replace(quoted[0], "新增一列")
    refs = names_in(expr, names) or list(selected)
    if answer and pending.get("ask") == "sources":
        chosen = names_in(answer, names)
        if len(chosen) == 1 and len(refs) == 2 and chosen[0] in refs and "哪一列作分母" in pending["question"]:
            other = next(n for n in refs if n != chosen[0])
            chosen = [chosen[0], other] if "分子" in answer else [other, chosen[0]]
        refs = chosen
    if pending.get("ask") == "name":
        name = answer.strip(" 「」“”")
    op = next((k for k, pat in [
        ("drop",r"删[除掉去]?|去掉|移除"), ("copy",r"复制|拷贝"),
        ("constant",r"空列|固定值|全部为|全为|统一填|默认值|都填"),
        ("divide",r"做比(?!较)|作比(?!较)|相除|除以|÷|比值|比率|/|分子|分母"),
        ("multiply",r"相乘|乘以|×|\*"), ("add",r"相加|加上|求和|\+"), ("subtract",r"相减|减去|差值|\s-\s"),
        ("year",r"年份|提取年|取出年|年度"), ("month",r"月份|提取月"), ("day",r"提取日(?:$|，|份)|日号")
    ] if re.search(pat, expr)), None)
    if op == "constant":
        refs = []
    if op in DATES and not refs:
        candidates = [n for n in names if re.search(r"日期|年月|时间|date|month", n, re.I)]
        matches = [n for n in candidates if title(op, [n]) in text]
        if len(matches or candidates) == 1:
            refs = matches or candidates
    if op == "drop" and not refs and not re.search("列|字段", text):
        return None
    if op == "drop" and re.search("行|记录|重复值|空值|缺失值|空白|数据集", text):
        return None
    if op == "drop" and re.search("保留|除了|其余|之外|以外|新增|提取|计算|除以|增加", text):
        raise ValueError("请单独说明要删除的字段，避免误删其他列")
    if op == "drop" and not answer and not names_in(expr, names) and not re.fullmatch(
            r"(请|帮我|把|将|我想|我要|删除|删掉|移除|去掉|删|这些|这|此|选中|已选|的|字段|一|两|个|列|[，。！\s])+", expr):
        refs = []
    if not op and not re.search("列|字段", text):
        return None
    def ask(kind, question):
        return {"ask":kind, "question":question, "text":text, "selected":refs, "op":op}
    if pending.get("ask") == "name":
        refs = pending["selected"]
    if op and (len(refs) < ARITY[op] or op != "drop" and len(refs) > ARITY[op]):
        return ask("sources", "请按计算顺序填写两个字段名（做比时分子在前、分母在后）。"
                   if op in BINARY else "要处理哪个字段？请输入完整字段名。")
    if op == "divide" and len(refs) == 2 and pending.get("ask") != "sources":
        if re.search(re.escape(refs[0])+r"(?:作|做|是|为)?分母|分母(?:是|为)?"+re.escape(refs[0]), text):
            refs.reverse()
        elif not re.search("除以|÷|/|分子|分母", text):
            return ask("sources", "哪一列作分母？选择公式或输入回答。")
    complex_request = re.search(r"百分|%|保留\d|四舍五入|最前|第一列|插入|如果|条件|同时|然后|再删|并删|并新建|分别|分组", text)
    if not op or complex_request:
        if requester:
            plan = Proposal.model_validate(requester(
                "只生成可预览的逐行字段操作。按顺序返回steps，sources用提供的完整列名或上一步新增列名。"
                "仅按明确指令drop删除列。除法分子在前。新增列默认末尾，保留来源，自动命名。"
                "不要询问格式、列数、默认命名或是否保留。仅业务歧义返回question。"
                "不能实现的操作返回空steps，不虚构操作。禁止代码。结构为"+str(Proposal.model_json_schema()),
                {"columns":names,"selected":selected,"request":text,"answer":answer},
                prompt_version="column-transform-v1"))
            if plan.question:
                return ask("model", plan.question)
            if not plan.steps:
                raise ValueError("暂不支持这项计算，未更改草稿")
            for step in plan.steps:
                if step.op == "drop" and (not re.search("删|去掉|移除", text) or not set(step.sources) <= set(refs)):
                    raise ValueError("删除范围不明确，已保留原列")
            return [s.model_dump() for s in plan.steps]
        if not op:
            return ask("formula", "新列如何计算？请填写来源字段和公式，或说明新列的固定值。")
        raise ValueError("请将复杂计算拆成单步提交，当前草稿未改变")
    if op == "drop":
        return [{"op":"drop","sources":[ref]} for ref in refs]
    if op == "constant" and not name:
        named = re.search(r"(?:新增|添加|增加|新建)(?:一)?列[ ]*([\w]+)(?:，|,|$)", text)
        name = named[1] if named else "新增字段"
    name = name or title(op, refs)
    if not name or name in names:
        return ask("name", "请为新列填写一个未被占用的名称。")
    value = ""
    if op == "constant" and "空列" not in text:
        v = re.search(r"(?:固定值|全部|全为|统一填|默认值|都填)[为是填 ]*([^，。,\s]+)", text)
        if not v:
            return ask("formula", "新列要填入什么值？")
        value = v[1]
    return [{"op":op,"sources":refs,"name":name,"value":value}]
