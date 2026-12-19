"""Bounded local retrieval shared by schema advice, chat and panel interpretation."""
from copy import deepcopy
import re

from pydantic import BaseModel, ConfigDict, Field

from .governance import normalized
from .knowledge_catalog import CATEGORIES, catalog, source_refs

STAGE_CATEGORIES = {
    "fields": ("field", "quality", "metric"),
    "chat": tuple(CATEGORIES),
    "panel": ("metric", "dashboard", "quality"),
}


class KnowledgeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(max_length=3000)
    sources: list[str] = Field(min_length=1, max_length=8)


def lexical(question, *, categories=None, page=None, limit=3):
    """Weighted names/aliases; no network, embeddings, model or customer rows."""
    q = normalized(question)[:4000]
    if not q:
        return []
    allowed = set(categories) if categories is not None else set(CATEGORIES)
    if not allowed <= set(CATEGORIES):
        raise ValueError("未知知识类别")
    limit = max(0, min(int(limit), 16))
    thresholds = {int(n) for n in re.findall(r"dpd(1|30|60)(?![0-9])", q)}
    thresholds.update(int(n) for n in re.findall(r"(?<![0-9])(1|30|60)(?:天|\+)", q))

    def relevance(doc):
        if doc["category"] not in allowed or (page and page not in doc["pages"]):
            return 0
        family = re.fullmatch(r"dpd(1|30|60)(?:_balance)?", doc["id"])
        if thresholds and family and int(family.group(1)) not in thresholds:
            return 0
        terms = {normalized(term) for term in doc["terms"] if len(normalized(term)) >= 2}
        matched = [term for term in terms if term in q]
        if not matched:
            return 0
        score = sum(min(len(term), 12) for term in matched)
        if normalized(doc["title"]) in q:
            score += 25
        if q in terms:
            score += 40
        if doc["id"].endswith("_balance"):
            score += 8 if any(t in q for t in ("本金", "余额", "金额")) else -3
        if family:
            score += 12 if thresholds else 0
        if doc["category"] == "field" and doc["source_positions"] and len(max(matched, key=len)) >= 4:
            score += 4
        if doc["id"].startswith("field_source_") and normalized(doc["fields"]) in q:
            score += 12
        return score

    docs, _ = catalog()
    ranked = sorted(((relevance(doc), doc) for doc in docs), key=lambda item: item[0], reverse=True)
    return [deepcopy(doc) for score, doc in ranked if score > 0][:limit]


def search(question, *, categories=None, page=None, limit=3, url=None):
    from .embedding import model
    from .vector_store import nearest
    q = normalized(question)[:4000]
    allowed = set(categories) if categories is not None else set(CATEGORIES)
    if not allowed <= set(CATEGORIES):
        raise ValueError("未知知识类别")
    limit = min(16, max(0,int(limit)))
    if not q or not limit:
        return [], "无问题"
    docs = {d["id"]: d for d in catalog()[0] if d["category"] in allowed
            and (not page or page in d["pages"])}
    # Exact domain keys are deterministic. No keyword/vector rank fusion.
    exact = [d for d in docs.values() if normalized(d["title"]) == q]
    if exact:
        return deepcopy(exact[:limit]), "条目名称精确匹配"
    if any(q in {normalized(term) for term in d["terms"]} for d in docs.values()):
        return lexical(question, categories=allowed, page=page, limit=limit), "精确别名匹配"
    if model() is None:
        return lexical(question, categories=allowed, page=page, limit=limit), "本地关键词与别名检索"
    thresholds = set(re.findall(r"dpd(1|30|60)(?![0-9])", q))
    thresholds.update(re.findall(r"(?<![0-9])(1|30|60)(?:天|[+])", q))
    # Explicit delinquency units are authoritative, including Chinese numerals.
    if re.search("逾期|拖欠|DPD",question,re.I):
        thresholds.update({"三十":"30","六十":"60","一":"1"}[v]
                          for v in re.findall(r"(三十|六十|一)天",q))
    if thresholds and re.search(r"分母|分子|占比|比例|口径|公式|计算|包括|等于", q):
        both = re.search(r"本金|余额|金额", q) and re.search(r"账户|合同数|笔数",q)
        weighted = bool(re.search(r"本金|余额|金额",q))
        keys = ["dpd"+n+suffix for n in sorted(thresholds)
                for suffix in (["","_balance"] if both else ["_balance" if weighted else ""])]
        if any(k in docs for k in keys):
            return [deepcopy(docs[k]) for k in keys if k in docs][:limit], "DPD 阈值与口径精确匹配"
    for key in list(docs):
        family = re.fullmatch(r"dpd(1|30|60)(_balance)?",key)
        if family and thresholds and family[1] not in thresholds:
            del docs[key]
    if not docs:
        return [], "无适用分类"
    ranked, mode = nearest(question, docs.keys(), limit, url)
    matches = [deepcopy(docs[key]) for key, score in ranked if score >= .62]
    if not matches:
        return lexical(question, categories=allowed, page=page, limit=limit), "低置信度 · 本地关键词回退"
    return matches, mode


def retrieve(question, *, categories=None, page=None, limit=3):
    return search(question, categories=categories, page=page, limit=limit)[0]


def lookup(question, *, limit=3, url=None):
    """Retrieve only relevant passages, without adding the whole field dictionary."""
    docs, mode = search(question, limit=limit, url=url)
    return {"stage": "chat", "knowledge_version": catalog()[1], "retrieval": mode,
            "status": "命中" if docs else "无命中", "evidence": docs, "sources": source_refs(docs)}


def definition_reply(question):
    context = lookup(question, limit=1)
    if not context["evidence"]:
        return {"text": "没有找到对应的业务定义。请补充具体字段名或指标名称。"}
    return {"text": context["evidence"][0]["text"], "knowledge_context": context}


def build_context(question, stage, *, field_names=(), page=None):
    """Route by stage and supplement individual field matches within a prompt budget."""
    if stage not in STAGE_CATEGORIES:
        raise ValueError("未知知识检索阶段")
    docs, version = catalog()
    by_id = {doc["id"]: doc for doc in docs}
    selected = []
    seen = set()
    budget = 24000 if stage == "fields" else 18000

    def add(doc):
        nonlocal budget
        if doc["id"] in seen or len(selected) >= (32 if stage == "fields" else 16):
            return
        size = len(str(doc))
        if size > budget:
            return
        budget -= size
        seen.add(doc["id"])
        selected.append(deepcopy(doc))

    for doc in retrieve(question, categories=STAGE_CATEGORIES[stage], limit=1 if stage == "panel" else 4):
        add(doc)
    if stage == "fields":
        for key in ("quality_mapping", "quality_governance", "quality_missing_dpd", "quality_grain"):
            add(by_id[key])
        for name in field_names:
            for doc in lexical(name, categories=("field",), limit=1):
                add(doc)
    elif stage == "panel":
        if page:
            for doc in retrieve(page, categories=("dashboard",), page=page, limit=1):
                add(doc)
    else:
        for category in ("metric", "field", "quality", "dashboard"):
            for doc in retrieve(question, categories=(category,), limit=1):
                add(doc)
    return {"stage": stage, "knowledge_version": version, "retrieval": "按阶段检索与指定规则",
            "status": "命中" if selected else "无命中", "evidence": selected,
            "sources": source_refs(selected)}


def followup_context(question, title, definition, *, enabled):
    """Retrieve on the current question only. Resolve generic 'this metric' locally."""
    hits = []
    if enabled:
        hits = retrieve(question, categories=STAGE_CATEGORIES["panel"], limit=1)
        if not hits or re.search(r"分子|分母|这个指标|本图|该指标", question):
            specific = retrieve(title + " " + definition, categories=STAGE_CATEGORIES["panel"], limit=1)
            hits = specific + hits
    docs = list({d["id"]: d for d in hits}.values())[:2]
    return {"stage": "panel", "knowledge_version": catalog()[1],
            "retrieval": "按追问检索", "evidence": docs, "sources": source_refs(docs)}


def validate_sources(sources, docs):
    allowed = {doc["id"] for doc in docs}
    if not isinstance(sources, list) or not sources or any(not isinstance(key, str) or key not in allowed for key in sources):
        raise ValueError("引用不在检索证据中")
    return list(dict.fromkeys(sources))


def answer(question, requester=None):
    docs = retrieve(question)
    if not docs:
        return {"answer": "受控知识资料没有命中，无法据此回答。", "sources": [], "mode": "无命中"}
    if requester is None:
        return {"answer": "\n".join(doc["text"] for doc in docs), "sources": [doc["id"] for doc in docs],
                "mode": "确定性检索（未生成）"}
    result = KnowledgeAnswer.model_validate(requester(
        "只根据evidence解释本项目指标、字段、数据质量或看板规范，引用source id。"
        "不计算客户数值、不改公式；资料不足时明确说明。返回json {answer,sources}。",
        {"question": question[:500], "evidence": docs}, prompt_version="risklens-knowledge-v2"))
    validate_sources(result.sources, docs)
    return {**result.model_dump(), "mode": "知识检索＋模型生成"}


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="查询RiskLens本地知识，不调用模型。")
    parser.add_argument("question")
    parser.add_argument("--category", choices=tuple(CATEGORIES))
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    hits = retrieve(args.question, categories=[args.category] if args.category else None, limit=args.limit)
    print(json.dumps({"question": args.question, "knowledge_version": catalog()[1], "hits": hits}, ensure_ascii=False, indent=2))
