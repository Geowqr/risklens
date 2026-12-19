import json
from typing import TypedDict
from .models import DashboardPlan, Card
from .metrics import capabilities, compute

class SkillSpec(TypedDict):
    title: str
    requires: list[str]
    tools: list[str]
    version: str

SKILLS: dict[str,SkillSpec]={
 "risk_overview":{"title":"风险概览","requires":["dpd30plus_count_rate"],"tools":["inspect_capabilities","query_metrics"],"version":"1"},
 "migration_review":{"title":"迁移复核","requires":["migration_matrix"],"tools":["inspect_capabilities","query_metrics"],"version":"1"},
 "profile_summary":{"title":"画像摘要","requires":["profile_distribution"],"tools":["inspect_capabilities","query_metrics"],"version":"1"},
}
def validate_plan(plan,caps):
    p=DashboardPlan.model_validate(plan)
    if len({c.id for c in p.cards})!=len(p.cards):raise ValueError("组件编号重复")
    for c in p.cards:
        if c.metric not in caps["available"]:raise ValueError("指标不可用："+c.metric)
        generic=c.metric.startswith("generic.")
        if c.group_by not in (["all"] if generic else [])+["month"]+caps["dimensions"]:raise ValueError("分组不可用")
        if generic and c.group_by=="month" and not caps["months"]:raise ValueError("没有月份字段，请用all或实际类别字段")
        if generic and (c.metric=="generic.missing" or c.metric.startswith(("generic.distribution.","generic.histogram."))):
            if c.chart_type not in ["bar","table"] or c.group_by!="all":raise ValueError("分布与缺失概览使用全部记录的柱状图或表")
        if c.chart_type=="kpi" and c.group_by!=("all" if generic else "month"):
            raise ValueError("单值卡不能悄然只显示某个类别；请选择完整范围")
        if c.metric=="migration_matrix" and c.chart_type not in ["heatmap","table"]:raise ValueError("迁移矩阵使用热力图或表")
        if c.metric!="migration_matrix" and c.chart_type=="heatmap":raise ValueError("当前指标不适用热力图")
        if c.metric=="profile_distribution" and c.group_by=="month":raise ValueError("画像需要属性维度")
        if c.metric=="profile_distribution" and c.group_by not in caps["profile_dimensions"]:raise ValueError("画像属性存在冲突或不可用")
        date_field=generic and any(f["field"]==c.group_by and f["kind"]=="date" and f["unique"]>=2 for f in caps.get("fields",[]))
        if c.chart_type=="line" and not date_field and (c.group_by!="month" or len(caps["months"])<2):raise ValueError("折线图需要多期时间分组")
        if c.chart_type=="kpi" and c.metric in ["migration_matrix","profile_distribution","dpd_distribution"]:raise ValueError("分布/矩阵不能作为单一指标卡")
    return p
def default_plan(caps,skill="risk_overview"):
    available=caps["available"];cards=[]
    if skill not in SKILLS:raise ValueError("未知业务Skill")
    # Default route may fall back to profile for a data-only dataset; explicit migration must meet prerequisites.
    if skill=="migration_review" and "migration_matrix" not in available:raise ValueError("缺少迁移能力")
    if skill=="profile_summary" and "profile_distribution" not in available and "generic.records" not in available:raise ValueError("缺少画像维度")
    def add(metric,group="month",chart="bar",span=12):
        if metric in available:cards.append(Card(id=f"c{len(cards)+1}",metric=metric,group_by=group,chart_type=chart,span=span))
    if skill!="profile_summary":
        for k in ["dpd30plus_count_rate","dpd60plus_count_rate","principal_balance"]:add(k,chart="kpi",span=6)
        if len(caps["months"])>1:add("dpd30plus_count_rate",chart="line")
        if "channel" in caps["dimensions"]:add("dpd30plus_count_rate","channel")
        add("migration_matrix",chart="heatmap")
        add("dpd_distribution")
    dim=next((d for d in ["region","age_band","industry","education","channel","vehicle_type"] if d in caps["profile_dimensions"]),None)
    if dim:add("profile_distribution",dim)
    if not cards:
        add("customer_count",chart="kpi");add("account_count",chart="kpi")
    if "generic.records" in available:
        generic_cards=[Card(id="g1",metric="generic.records",group_by="all",chart_type="kpi",span=6),
                       Card(id="g2",metric="generic.missing",group_by="all",chart_type="bar",span=6)]
        for metric in available:
            if metric.startswith(("generic.mean.","generic.distribution.")):
                group="all"
                if metric.startswith("generic.mean.") and caps["dimensions"]:group=caps["dimensions"][-1]
                generic_cards.append(Card(id=f"g{len(generic_cards)+1}",metric=metric,group_by=group,chart_type="bar",span=6))
        cards+=generic_cards[:max(0,8-len(cards))]
    if not cards:raise ValueError("没有可用指标/画像，请映射更多标准字段")
    return validate_plan(DashboardPlan(title=SKILLS[skill]["title"],cards=cards[:8]),caps)
def model_plan(caps,goal,skill,requester):
    if skill not in SKILLS:raise ValueError("未知Skill")
    for req in SKILLS[skill]["requires"]:
        if req not in caps["available"] and not (skill in ["risk_overview","profile_summary"] and "generic.records" in caps["available"]) and not (skill=="risk_overview" and "profile_distribution" in caps["available"]):
            raise ValueError("该Skill缺少条件："+req)
    prompt=("根据已核验能力与目标生成json看板配置。不要给出业务数值，不写代码。"
            "只用available指标和dimensions。最多8个组件，id唯一，span仅6/12。"
            "先整体设计指标选择、说明与半宽全宽排布，再输出title、description和cards。每张卡给explanation说明分析目的，不编造数值结论。"
            "kpi用于单值指标，line仅多月month分组，heatmap仅migration_matrix，画像必须选属性维度。"
            "generic.*为真实原字段分析，不需要标准风控字段；可用all表示全部记录，或dimensions中的原字段。"
            "generic.missing、generic.histogram.*和generic.distribution.*必须bar/table。原字段中kind=date的维度可以分月折线展示通用均值/合计；不得冒称客户口径或指定币种。"
            "schema:"+json.dumps(DashboardPlan.model_json_schema(),ensure_ascii=False))
    payload={"capabilities":caps,"goal":goal[:600],"skill":skill}
    data=requester(prompt,payload,prompt_version="dashboard-v1")
    try:
        return validate_plan(data,caps)
    except ValueError as exc:
        # Exactly one bounded contract-repair request. No invalid plan is published.
        repaired=requester(prompt+"上一版结构未通过校验。只修复结构，不编造新指标或数值。"
                           "generic.missing、generic.distribution.*、generic.histogram.*的group_by必须为all且图型仅bar/table。"
                           "KPI的group_by为all（generic）或month（业务）。",
                           {**payload,"previous_plan":data,"validation_error":str(exc)[:500]},prompt_version="dashboard-repair-v1")
        return validate_plan(repaired,caps)
def execute_plan(workspace,plan,owner,months=None,channel=None,region=None):
    frame=workspace.approved_frame(owner)
    caps=capabilities(frame)
    p=validate_plan(plan,caps)
    results=[]
    for c in p.cards:
        selected=months
        if c.chart_type=="kpi" and caps["months"] and not c.metric.startswith("generic."):selected=[max(months or caps["months"])]
        r=workspace.calculate({"metric":c.metric,"group_by":c.group_by,"chart_type":c.chart_type,
                               "months":selected,"channel":channel,"region":region},owner)
        results.append({"card":c.model_dump(),"result":r})
    return results
