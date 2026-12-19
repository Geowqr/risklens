from .planning import default_plan,model_plan,execute_plan,validate_plan
from .models import DashboardPlan
from .metrics import capabilities
from .runtime import event

def json_gateway(ws):
    from provider import request_json
    def call(system,payload,prompt_version="json-v1"):
        ws.model_calls+=1
        event(ws,"model_request",model_calls=ws.model_calls,prompt_version=prompt_version)
        return request_json(system,payload,prompt_version,session_id=ws.owner)
    return call
def publish_layout(ws,plan,owner,remember=True):
    caps=capabilities(ws.approved_frame(owner))
    plan=validate_plan(plan,caps)
    results=execute_plan(ws,plan,owner,**ws.filters)
    if remember and ws.dashboard_plan:
        ws.layout_history.append({"plan":ws.dashboard_plan.model_dump(),"pinned":list(ws.pinned)})
        ws.layout_history=ws.layout_history[-5:]
    ws.dashboard_plan=plan;ws.cards=results;ws.layout_revision+=1
    return plan
def undo_layout(ws,owner):
    ws.approved_frame(owner)
    if not ws.layout_history:raise ValueError("没有可撤销的布局")
    prior=ws.layout_history[-1]
    plan=publish_layout(ws,prior["plan"],owner,remember=False)
    ws.layout_history.pop();ws.pinned=set(prior["pinned"])
    return plan
def build_analysis(ws,owner,goal,skill,use_model=False,requester=None):
    caps=capabilities(ws.approved_frame(owner))
    if use_model:
        plan=model_plan(caps,goal,skill,requester or json_gateway(ws))
    else:plan=default_plan(caps,skill)
    # Preserve explicitly pinned definitions when regenerating the same dataset.
    pinned=[c for c in (ws.dashboard_plan.cards if ws.dashboard_plan else []) if c.id in ws.pinned]
    keys={(c.metric,c.group_by) for c in pinned}
    cards=[c.model_copy(update={"id":"fixed"+str(i)}) for i,c in enumerate(pinned)]
    cards += [c for c in plan.cards if (c.metric,c.group_by) not in keys]
    if cards:plan=validate_plan(DashboardPlan(title=plan.title,description=plan.description,cards=cards[:8]),caps)
    publish_layout(ws,plan,owner)
    ws.stage="DASHBOARD_READY"
    ws.pinned={c.id for c in plan.cards if c.id.startswith("fixed")}
    ws.plan_source="模型规划" if use_model else "确定性兼容规划（未使用模型）"
    event(ws,"dashboard")
    return plan


def build_portfolio(ws, owner, filters=None):
    """Publish the five pages atomically, using a single verified snapshot."""
    from .portfolio import build_report, DIMENSIONS, BUCKETS
    frame = ws.approved_frame(owner)
    chosen = dict(ws.filters if filters is None else filters)
    if chosen.get("months"):
        valid = set(frame["month"].dropna()) if "month" in frame else set()
        if not set(chosen["months"]) <= valid:
            raise ValueError("筛选月份不存在")
    for key in DIMENSIONS:
        values = chosen.get(key)
        if values is not None:
            values = values if isinstance(values, list) else [values]
            if values and (key not in frame or not set(values) <= set(frame[key].dropna())):
                raise ValueError("筛选值不存在：" + key)
    if not set(chosen.get("stages") or []) <= set(BUCKETS):
        raise ValueError("筛选逾期阶段不存在")
    report = build_report(frame, chosen)
    ws.portfolio = report
    ws.portfolio_html = None
    ws.filters = chosen
    ws.filter_revision += 1
    ws.stage = "DASHBOARD_READY"
    ws.plan_source = "固定五页贷后风控看板"
    event(ws,"dashboard")
    return report
