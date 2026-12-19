"""Read-only tools shared by the main conversation, with no Streamlit dependencies."""
import re

from .field_questions import query_fields
from .knowledge import definition_reply
from .router import SIMPLE_METRIC


def answer_lookup(plan, question, raw, draft, selected, prior_sources=()):
    if not selected and not plan.sources and re.search("这列|这[个些]字段|那它|那这|这一列|^它", question):
        selected = prior_sources
    topic = plan.topic or question
    if raw is not None and len(selected) == 1 and "这" in topic:
        topic = str(raw.columns[int(selected[0][1:])]) + topic
    if plan.intent == "KNOWLEDGE_QUERY":
        return definition_reply(topic)
    if raw is None:
        return {"text": "请先添加数据表或使用体验数据，再查询原表。"}
    result = query_fields(raw, draft, question, selected, plan.operation, plan.sources)
    if plan.need_rag:
        rule = definition_reply(topic)
        result["text"] += "\n\n" + rule["text"]
        result["knowledge_context"] = rule.get("knowledge_context")
    return result


def quick_metric(ws, owner, question):
    """Only handle an exact, unambiguous request for the whole approved table."""
    match = SIMPLE_METRIC.fullmatch(re.sub(r"\s+", "", question))
    if not match:
        return None
    if match["days"]:
        unit = "count" if match["unit"] == "账户" else "balance"
        metric = f"dpd{match['days']}plus_{unit}_rate"
    else:
        metric = {"账户数": "account_count", "客户数": "customer_count", "未偿本金": "principal_balance"}[match["metric"]]
    frame = ws.approved_frame(owner)
    if "month" not in frame or not frame.month.notna().any():
        return {"text": "当前数据没有可用的观察月份，请先核对日期字段。"}
    months = sorted(frame.month.dropna().unique())
    months = months[-3:] if "最近" in question else months[-1:]
    args = {"metric": metric, "months": months, "group_by": "month", "chart_type": "table",
            "region": None, "channel": None}
    from .chat import execute_tool
    result = execute_tool(ws, owner, "query_metrics", args)
    lines = []
    for row in result["rows"]:
        value = row["value"]
        formatted = "未定义" if value is None else (
            f"{value:.2%}" if result["unit"] == "比例" else f"{value:,.2f}".rstrip("0").rstrip("."))
        lines.append(f"{row['group']} 为 {formatted}")
    return {"text": f"全部已批准数据的{result['metric_name']}，" + "，".join(lines) + "。",
            "traces": [{"tool": "query_metrics", "args": args, "result": result}]}


def filter_proposal(ws, owner, question, previous, request=None):
    """Share a revision-bound draft with the dashboard. Only its confirm button publishes."""
    from .dashboard_filters import choices_for, as_lists, propose
    choices = choices_for(ws.approved_frame(owner))
    source = (ws.artifact_id, ws.filter_revision)
    state = previous if previous and previous["source"] == source else {
        "source": source, "draft": as_lists(ws.filters), "history": []}
    state = dict(state, open=True, ready=False)
    cleaned = re.sub(r"^(?:请|帮我|把|将|整个|分析看板|看板|范围|筛选为|筛选到|筛选出|定向)+", "", question.strip())
    cleaned = re.sub(r"^(?:仅显示|只显示|仅展示|只展示|仅呈现|只呈现|限定在|缩小到|缩到|锁定在|切到|仅限于?)", "", cleaned)
    cleaned = re.sub(r"的数据[。！]?$", "", cleaned)
    try:
        draft, reply = propose(cleaned, choices, state["draft"], state["history"])
    except ValueError:
        if request is None:
            raise
        draft, reply = propose(question, choices, state["draft"], state["history"], request)
    state["history"] = (state["history"] + [{"role":"user","content":question},
                                            {"role":"assistant","content":reply}])[-6:]
    if draft is not None:
        state.update(draft=draft, ready=True)
    return state, reply
