"""ContextPacket + bounded model/tool loop, optionally compiled with LangGraph."""
import json, re, time
from .data import redact
from .metrics import REGISTRY, capabilities
from .models import MetricRequest, Card, DashboardPlan
from .planning import validate_plan,execute_plan
from .runtime import event
from .workflow import HAS_LANGGRAPH

TOOL_SPECS={
 "inspect_capabilities":{"version":"1","purpose":"返回已批准数据支持的指标","side_effects":"read"},
 "query_metrics":{"version":"1","purpose":"确定性指标查询","side_effects":"read","requires_review":True},
 "set_dashboard_filters":{"version":"1","purpose":"更新整页筛选并重算","side_effects":"view","requires_review":True},
 "update_chart":{"version":"1","purpose":"换指定看板图形，查询条件不变","side_effects":"view","requires_review":True},
}
TOOLS=[
 {"type":"function","function":{"name":"inspect_capabilities","description":"查看合法指标/维度/月份，不计算风险数值","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"query_metrics","description":"查询指标，继承最近成功条件，显式null可清除渠道/地区。画像必须选属性分组。","parameters":MetricRequest.model_json_schema()}},
 {"type":"function","function":{"name":"set_dashboard_filters","description":"只在用户要求整个看板筛选/清除时调用。省略保留，null清除。","parameters":{"type":"object","properties":{"months":{"type":["array","null"],"items":{"type":"string"}},"channel":{"type":["string","null"]},"region":{"type":["string","null"]}},"additionalProperties":False}}},
 {"type":"function","function":{"name":"update_chart","description":"修改指定图卡的图型，未指定card_id时选择最后一个普通图卡","parameters":{"type":"object","properties":{"card_id":{"type":"string"},"chart_type":{"type":"string","enum":["line","bar","table","kpi","heatmap"]}},"required":["chart_type"],"additionalProperties":False}}}
]
def context_packet(ws,owner):
    context=ws.context(owner);turns=[]
    length=0
    for turn in reversed(ws.messages[-4:]):
        text=json.dumps(turn,ensure_ascii=False)
        if length+len(text)>16000:break
        turns.insert(0,turn);length+=len(text)
    context["recent_complete_turns"]=turns
    context["length_estimate_chars"]=length
    return context
def execute_tool(ws,owner,name,args):
    ws.approved_frame(owner)
    if name=="inspect_capabilities":
        if args:raise ValueError("此工具无参数")
        return capabilities(ws.candidate)
    if name=="query_metrics":
        merged=dict(ws.last_query or {})
        # only successful, validated changes are committed.
        merged.update(args)
        r=ws.calculate(merged,owner);ws.last_query=r["params"];return r
    if name=="set_dashboard_filters":
        if not ws.dashboard_plan:raise ValueError("请先生成看板")
        if set(args)-{"months","channel","region"}:raise ValueError("非法筛选参数")
        filters=dict(ws.filters);filters.update(args)
        results=execute_plan(ws,ws.dashboard_plan,owner,**filters)
        ws.filters=filters;ws.cards=results;ws.filter_revision+=1
        return {"updated":"dashboard","results":[{"metric":v["result"]["metric"],"months":v["result"]["months"],"rows":v["result"]["rows"][:6]} for v in results]}
    if name=="update_chart":
        if set(args)-{"card_id","chart_type"}:raise ValueError("非法图表参数")
        if not ws.dashboard_plan:raise ValueError("请先生成看板")
        p=ws.dashboard_plan.model_copy(deep=True)
        card=next((c for c in p.cards if c.id==args.get("card_id")),None)
        if card is None and "card_id" in args:raise ValueError("图卡不存在")
        if card is None:card=p.cards[-1]
        card.chart_type=args["chart_type"]
        p=validate_plan(p,capabilities(ws.approved_frame(owner)))
        from .service import publish_layout
        publish_layout(ws,p,owner)
        return {"updated":"chart","card_id":card.id,"chart_type":card.chart_type}
    raise ValueError("未注册工具")
def _safe_text(text,traces):
    facts=[t["result"] for t in traces if "error" not in t["result"] and ("rows" in t["result"] or "results" in t["result"])]
    if not facts:
        if any(t["result"].get("updated") for t in traces):return "已按请求更新展示，请查看当前看板。"
        if text and ("？" in text or "?" in text) and not re.search(r"\d",text):return text
        return "本轮未产生新的数值结果；请查看工具依据或明确指标、月份和范围。"
    allowed={0.,1.,30.,31.,60.,61.,90.}
    def scan(v,key=""):
        if isinstance(v,dict):
            for k,x in v.items():
                if k not in ["result_id","data_version","artifact_id","reviewed_at"]:scan(x,k)
        elif isinstance(v,list):
            for x in v:scan(x,key)
        elif isinstance(v,(int,float)):
            allowed.update([float(v),round(float(v),4),round(float(v)*100,2),round(float(v)*100,1)])
        elif isinstance(v,str) and key=="months":
            for n in re.findall(r"\d+",v):allowed.add(float(n))
    for f in facts:scan(f)
    for n in re.findall(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?",text or ""):
        if not any(abs(float(n)-x)<1e-6 for x in allowed):
            return "模型说明含无法与当前工具证据核对的数字，已隐藏该说明。请以工具结果与分子分母为准。"
    return text or "已完成计算，请查看结果与依据。"
def run_chat(ws,owner,question,requester=None):
    ws.approved_frame(owner)
    from provider import request
    requester=requester or (lambda messages,tools=None,timeout=15:request(messages,tools,timeout,session_id=ws.owner))
    packet=context_packet(ws,owner)
    recent=packet.pop("recent_complete_turns")
    messages=[{"role":"system","content":"你是RiskLens。只依据工具结果报告数字，不执行任意代码，不扩大会话数据。"
              "不预测、利润或因果。用户要求整个看板才调用set_dashboard_filters；"
              "仅换图调用update_chart。query_metrics只省略想继承的参数，null清除筛选。"
              "比例0—1解释为百分比，变化与百分点分开。工具失败应说明，不猜补。"
              "仅返回简短、有证据的解释，不要求隐藏思维链。ContextPacket:"+json.dumps(packet,ensure_ascii=False)}]
    for turn in recent:messages.extend(turn)
    start=len(messages)
    messages.append({"role":"user","content":redact(question) if len(question)<100 else re.sub(r"\b\d{11,18}\b","[标识]",question[:1000])})
    state={"model_calls":0,"tool_calls":0,"traces":[],"done":False,"text":"","started":time.monotonic()}
    def model_step(s):
        left=45-(time.monotonic()-s["started"])
        if s["model_calls"]>=4 or left<=0:
            return {**s,"done":True,"text":"达到本轮执行上限，已保留成功结果。"}
        response=requester(messages,tools=TOOLS if s["tool_calls"]<3 else None,timeout=min(15,left))
        msg=response.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        s={**s,"model_calls":s["model_calls"]+1,"calls":msg.tool_calls or []}
        if not msg.tool_calls:s.update(done=True,text=_safe_text(msg.content,s["traces"]))
        return s
    def tool_step(s):
        for tc in s["calls"]:
            try:
                if len(s["calls"])>8:raise ValueError("单批工具请求过多")
                if s["tool_calls"]>=3 or time.monotonic()-s["started"]>45:raise ValueError("工具预算已用尽")
                s["tool_calls"]+=1
                args=json.loads(tc.function.arguments)
                if not isinstance(args,dict):raise ValueError("参数必须为对象")
                result=execute_tool(ws,owner,tc.function.name,args)
                trace={"tool":tc.function.name,"args":args,"result":result}
            except (ValueError,TypeError,KeyError) as exc:
                result={"error":str(exc)[:200]}
                trace={"tool":tc.function.name,"result":result}
            s["traces"].append(trace)
            messages.append({"role":"tool","tool_call_id":tc.id,"content":json.dumps(result,ensure_ascii=False,allow_nan=False)})
        return s
    if HAS_LANGGRAPH:
        from langgraph.graph import StateGraph,START,END
        graph=StateGraph(dict);graph.add_node("model",model_step);graph.add_node("tools",tool_step)
        graph.add_edge(START,"model");graph.add_conditional_edges("model",lambda s:"end" if s["done"] else "tools",{"end":END,"tools":"tools"})
        graph.add_edge("tools","model");state=graph.compile().invoke(state,{"recursion_limit":20})
    else:
        while not state["done"]:
            state=model_step(state)
            if not state["done"]:state=tool_step(state)
    ws.messages.append(messages[start:]);ws.messages=ws.messages[-5:]
    event(ws,"chat",model_calls=state["model_calls"],tool_calls=state["tool_calls"],active_ms=round((time.monotonic()-state["started"])*1000))
    return {"text":state["text"],"traces":state["traces"],"context_version":ws.content_hash[:12]}
