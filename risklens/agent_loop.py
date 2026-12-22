"""ContextPacket + bounded model/tool loop, optionally compiled with LangGraph."""
import json, re, time
from .data import redact
from .result_context import READ_RESULT, INSTRUCTIONS
from .metrics import REGISTRY, capabilities
from .models import MetricRequest, Card, DashboardPlan
from .dashboard_planning import validate_plan,execute_plan
from .runtime import event
from .workflow import HAS_LANGGRAPH

UNREADABLE_REPLY = "这次回复的文字显示异常，请重新提问。"


def unreadable(text):
    """Detect leaked control tags and damaged Unicode without hiding ordinary formulas."""
    from html import unescape
    if not isinstance(text, str) or not text.strip():
        return True
    return bool(re.search(
        r"[\ufffd\ud800-\udfff\x00-\x08\x0b\x0c\x0e-\x1f]|(?:锟斤拷|ï¿½)"
        r"|[|｜]+\s*DSML|<\s*/?\s*(?:tool_calls?\b|function_call\b|invoke\s+name\s*=)"
        r"|<\s*[|｜]+\s*(?:tool|function)[_ ](?:call|calls|response)"
        r'|^\s*\{\s*"tool_calls?"\s*:', unescape(text), re.I))


TOOL_SPECS={
 "read_result":{"version":"1","purpose":"读取本会话的看板组件或报告章节","side_effects":"read"},
 "search_knowledge":{"version":"1","purpose":"按需检索业务定义或数据质量规则","side_effects":"read"},
 "inspect_capabilities":{"version":"1","purpose":"返回已批准数据支持的指标","side_effects":"read"},
 "query_metrics":{"version":"1","purpose":"确定性指标查询","side_effects":"read","requires_review":True},
 "set_dashboard_filters":{"version":"1","purpose":"更新整页筛选并重算","side_effects":"view","requires_review":True},
 "update_chart":{"version":"1","purpose":"换指定看板图形，查询条件不变","side_effects":"view","requires_review":True},
}
TOOLS=[READ_RESULT,
 {"type":"function","function":{"name":"search_knowledge","description":"需要额外的项目指标口径或质量规则时检索。不能查客户数据，不要重复检索已有定义。","parameters":{"type":"object","properties":{"query":{"type":"string","maxLength":200}},"required":["query"],"additionalProperties":False}}},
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
    if name=="search_knowledge":
        from .knowledge import lookup
        if set(args)!={"query"} or not isinstance(args["query"],str) or not 0<len(args["query"].strip())<=200:
            raise ValueError("请提供明确的检索关键词")
        return lookup(args["query"])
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
        if ws.portfolio is not None:
            from .service import build_portfolio
            if set(args)-{"months","channel","region"}:
                raise ValueError("非法筛选参数")
            build_portfolio(ws,owner,{**ws.filters,**args})
            return {"updated":"dashboard","filters":ws.filters}
        if not ws.dashboard_plan:raise ValueError("请先生成看板")
        if set(args)-{"months","channel","region"}:raise ValueError("非法筛选参数")
        filters=dict(ws.filters);filters.update(args)
        results=execute_plan(ws,ws.dashboard_plan,owner,**filters)
        ws.filters=filters;ws.cards=results;ws.filter_revision+=1
        return {"updated":"dashboard","results":[{"metric":v["result"]["metric"],"months":v["result"]["months"],"rows":v["result"]["rows"][:6]} for v in results]}
    if name=="update_chart":
        if ws.portfolio is not None:raise ValueError("五页看板的组件类型固定，可按月份、地区或渠道筛选")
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
def _safe_text(text,traces,knowledge_docs=(),*,require_data=False,results=None):
    citations=re.findall(r"\[知识:([a-z0-9_]+)\]",text or "")
    allowed_sources={doc["id"] for doc in knowledge_docs}
    if any(key not in allowed_sources for key in citations):
        return "模型说明引用了本轮未检索到的知识，已隐藏该说明。请查看检索依据。"
    scanned_text=re.sub(r"\[知识:[a-z0-9_]+\]","",text or "")
    facts=[t["result"] for t in traces if "error" not in t["result"] and ("rows" in t["result"] or "results" in t["result"])]
    if results is not None:
        facts.append(results.packet)
        facts.extend(t["result"] for t in traces if t["tool"] == "read_result" and "error" not in t["result"])
        from .result_context import numbers_grounded
        if not numbers_grounded(scanned_text, facts, results.catalog):
            return "模型说明含无法与当前工具证据核对的数字，已隐藏该说明。"
        return text or "请补充希望分析的对象或范围。"
    if not facts:
        if not require_data and knowledge_docs and all(t.get("tool")=="search_knowledge" for t in traces):
            # Definition-only turns work without fabricating a customer-data tool call.
            # Return the retrieved rule verbatim when no numerical tool evidence exists.
            return "本轮未计算客户数据，以下为检索到的项目规则：\n\n"+"\n\n".join(
                doc["title"]+"："+doc["text"]+" [知识:"+doc["id"]+"]" for doc in knowledge_docs[:3])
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
    for n in re.findall(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?",scanned_text):
        if not any(abs(float(n)-x)<1e-6 for x in allowed):
            return "模型说明含无法与当前工具证据核对的数字，已隐藏该说明。请以工具结果与分子分母为准。"
    return text or "已完成计算，请查看结果与依据。"
def run_chat(ws,owner,question,requester=None,*,need_rag=None,topic="",results=None):
    ws.approved_frame(owner)
    if results is not None:
        results.validate(ws)
    from provider import request
    requester=requester or (lambda messages,tools=None,timeout=15:request(messages,tools,timeout,session_id=ws.owner))
    from .knowledge import lookup
    from .router import DEFINITION
    require_data = need_rag is not None
    if need_rag is None:
        need_rag=bool(DEFINITION.search(question))
    knowledge=lookup(topic or question) if need_rag else {"evidence":[],"sources":[]}
    # Dashboard filters go through a separate, user-confirmed draft in the UI.
    allowed={"inspect_capabilities","query_metrics","search_knowledge"}
    if results is not None:
        allowed.add("read_result")
    elif ws.portfolio is None and ws.dashboard_plan and re.search(r"换成|换图|改成.*图",question):
        allowed.add("update_chart")
    tools=[tool for tool in TOOLS if tool["function"]["name"] in allowed]
    packet=context_packet(ws,owner)
    packet["knowledge_context"] = knowledge
    packet["metric_definitions"] = [d for d in knowledge["evidence"] if d["category"]=="metric"]
    recent=packet.pop("recent_complete_turns")
    messages=[{"role":"system","content":"你是RiskLens。只依据工具结果报告数字，不执行任意代码，不扩大会话数据。"
              "不预测、利润或因果。只执行本轮开放的工具，不修改全局筛选。"
              "query_metrics只省略想继承的参数，null清除筛选。"
              "仅当解释业务定义缺少依据时调用search_knowledge。单纯查数直接调用query_metrics。"
              "比例0—1解释为百分比，变化与百分点分开。工具失败应说明，不猜补。"
               "knowledge_context包含项目规则；解释定义时引用[知识:条目ID]，只能引用本轮命中ID。"
               "知识不提供本次客户数值，实际数值仍须调用query_metrics；无命中应说明资料不足。"
              "仅返回简短、有证据的解释，不要求隐藏思维链。ContextPacket:"+json.dumps(packet,ensure_ascii=False)}]
    if results is not None:
        # Keep untrusted result labels outside system instructions. Past tool
        # data can become stale when a filter changes or a report is regenerated.
        messages = [{"role":"system","content":INSTRUCTIONS + "引用知识时用[知识:条目ID]。"}]
        for turn in recent:
            for item in turn:
                if item.get("role") in ("user", "assistant") and item.get("content") and not item.get("tool_calls"):
                    messages.append({"role":item["role"], "content":redact(item["content"], limit=1800)})
        messages.append({"role":"user","content":json.dumps({"current_results":results.packet,
                        "available_metrics":packet["capabilities"], "last_query":packet["confirmed_query"]}, ensure_ascii=False)})
    else:
        for turn in recent:messages.extend(turn)
    start=len(messages)
    messages.append({"role":"user","content":redact(question,limit=2000)})
    def dispatch(name,args):
        if name == "read_result":
            return results.read(args)
        return execute_tool(ws,owner,name,args)

    def check(text,traces,docs):
        return _safe_text(text,traces,docs,require_data=require_data,results=results)

    state=tool_loop(messages,tools,requester,dispatch,check,knowledge,repair=results is not None)
    saved = messages[start:]
    if results is not None:
        saved = [saved[0], {"role":"assistant", "content":state["text"]}]
    ws.messages.append(saved);ws.messages=ws.messages[-5:]
    event(ws,"chat",model_calls=state["model_calls"],tool_calls=state["tool_calls"],
          knowledge_hits=len(knowledge["evidence"]),active_ms=state["active_ms"])
    return {"text":state["text"],"traces":state["traces"],"context_version":ws.content_hash[:12],
            "knowledge_context":knowledge if knowledge["evidence"] else None}


def tool_loop(messages, tools, requester, dispatch, check, knowledge, *, repair=False,
              max_calls=4, max_tools=3, seconds=45, timeout=15, verify_action=None, finish_on=None, progress=None, react=False, plan_months=None):
    """Use the advertised tools as the server-side allowlist. Reserve a final answer turn."""
    started=time.monotonic()
    allowed={spec["function"]["name"] for spec in tools}
    state={"model_calls":0,"tool_calls":0,"traces":[],"done":False,"text":"","started":started}
    notify = progress or (lambda label: None)
    seen = set()
    def model_step(s):
        if finish_on and s.get("completed_tool") == finish_on:
            return {**s,"done":True,"text":s["traces"][-1]["result"]["receipt"]}
        left=seconds-(time.monotonic()-s["started"])
        if s["model_calls"]>=max_calls or left<=0:
            return {**s,"done":True,"text":"达到本轮执行上限，已保留成功结果。"}
        notify("分析需求" if not s["model_calls"] else "核对工具结果并决定下一步")
        response=requester(messages,tools=tools if s["tool_calls"]<max_tools and s["model_calls"]+1<max_calls else None,timeout=min(timeout,left))
        msg=response.choices[0].message
        usage = getattr(response, "usage", None)
        if usage is not None:
            s["tokens"] = s.get("tokens",0) + (getattr(usage,"total_tokens",0) or 0)
        messages.append(msg.model_dump(exclude_none=True))
        s={**s,"model_calls":s["model_calls"]+1,"calls":msg.tool_calls or []}
        if not msg.tool_calls:
            if unreadable(msg.content):
                # Never execute model control markup from ordinary response text.
                messages.pop()
                if (not s.get("format_retry") and s["model_calls"] < max_calls
                        and time.monotonic()-started < seconds-7):
                    s["format_retry"] = True
                    messages.append({"role":"user","content":
                        "请重新回答原问题，使用清晰的中文。需要工具时仅使用正式工具调用，"
                        "不要输出内部标签、调用参数或控制字符。没有成功回执时不能声称已修改。"})
                    return s
                s.update(done=True, text=UNREADABLE_REPLY +
                         ("本轮未写入报告。" if finish_on == "edit_report" else ""))
                return s
            if react:
                notify("核验分析证据")
            checked = check(msg.content, s["traces"], knowledge["evidence"])
            issue = verify_action(checked) if verify_action else None
            feedback = issue[0] if issue else None
            if repair and checked.startswith("模型说明含无法"):
                feedback = ("请核对数值和单位，只用本轮工具证据的原始值，不换算金额。删除历史数值、未核实的数字及用户没问的补充比较。"
                            "保持原问题要求的格式和篇幅，直接回答，不提核对过程。")
            if (feedback and not s.get("retried") and s["model_calls"] < max_calls
                    and time.monotonic()-s["started"] < seconds-7):
                messages.append({"role":"user","content":feedback})
                s["retried"] = True
            else:
                s.update(done=True,text=issue[1] if issue else checked)
        return s
    def run_plan(s,args):
        nonlocal max_tools, max_calls, seconds
        from .task_planner import build
        from .plan_executor import execute
        if plan_months is None or s.get("plan_rows") or len(s["calls"]) != 1:
            raise ValueError("仅允许在分析入口单独提交一份计划")
        steps = build(args,plan_months)
        if any(step.tool not in allowed for step in steps):
            raise ValueError("本轮未授权计划中的工具")
        if s["tool_calls"]+len(steps)>14:
            raise ValueError("计划超过剩余工具预算，请缩小分析范围")
        max_tools, max_calls, seconds = 14, 8, 125

        def run(name,params):
            if time.monotonic()-started >= seconds:
                raise ValueError("本轮已超时")
            s["tool_calls"] += 1
            return dispatch(name,params)

        def publish(rows):
            s["plan_rows"] = rows
            callback = getattr(progress,"plan_update",None)
            if callable(callback):
                callback(rows)

        rows, records = execute(steps,run,publish)
        s["traces"].extend(records)
        return {"steps":records,"completed":sum(r["status"]=="已完成" for r in rows)}

    def tool_step(s):
        if not s["calls"]:
            return s
        if len(s["calls"]) > max_tools or s["model_calls"] >= max_calls or (react and s.get("tokens",0) >= 48000):
            return {**s, "done":True, "text":"已达到本轮调用或 Token 上限，请缩小分析范围。"}
        for tc in s["calls"]:
            try:
                if time.monotonic()-started >= seconds: raise ValueError("本轮已超时")
                if s["tool_calls"]>=max_tools or time.monotonic()-s["started"]>seconds:raise ValueError("工具预算已用尽")
                s["tool_calls"]+=1
                if tc.function.name not in allowed:raise ValueError("本轮未开放此工具")
                if finish_on and tc.function.name == finish_on and len(s["calls"]) != 1:
                    raise ValueError("请先完成读取，再单独提交一次完整的修改。")
                args=json.loads(tc.function.arguments)
                if not isinstance(args,dict):raise ValueError("参数必须为对象")
                key = (tc.function.name,json.dumps(args,sort_keys=True,ensure_ascii=False))
                if react and key in seen:
                    raise ValueError("已取得相同工具结果，请复用本轮证据或更换条件")
                notify("执行工具 · " + tc.function.name)
                result=(run_plan(s,args) if tc.function.name=="create_analysis_plan"
                        else dispatch(tc.function.name,args))
                if react:
                    seen.add(key)
                if finish_on and tc.function.name == finish_on:
                    s["completed_tool"] = finish_on
                if tc.function.name=="search_knowledge":
                    previous=knowledge["evidence"]
                    docs={d["id"]:d for d in previous+result["evidence"]}
                    from .knowledge_catalog import source_refs
                    knowledge.update(result, evidence=list(docs.values()), sources=source_refs(docs.values()),
                                     status="命中" if docs else "无命中")
                trace={"tool":tc.function.name,"args":args,"result":result}
                if tc.function.name=="create_analysis_plan":
                    trace["result"]={"completed":result["completed"],"total":len(result["steps"])}
            except (ValueError,TypeError,KeyError,IndexError) as exc:
                result={"error":str(exc)[:200]}
                trace={"tool":tc.function.name,"result":result}
            if tc.function.name in allowed:
                notify(("工具未执行成功 · " if "error" in result else "工具完成 · ") + tc.function.name)
            s["traces"].append(trace)
            messages.append({"role":"tool","tool_call_id":tc.id,"content":json.dumps(result,ensure_ascii=False,allow_nan=False)})
        return s
    def observe(s):
        if s["done"]:
            return s
        if react and s.get("tokens",0) >= 48000:
            return {**s,"done":True,"text":"已达到本轮 Token 上限，未继续推断。"}
        if s["calls"] and react:
            s["observations"] = sum("error" not in t["result"] for t in s["traces"])
        return s

    if HAS_LANGGRAPH:
        from langgraph.graph import StateGraph,START,END  # ty: ignore[import-not-found]
        graph=StateGraph(dict);graph.add_node("model",model_step);graph.add_node("tools",tool_step)
        graph.add_edge(START,"model");graph.add_conditional_edges("model",lambda s:"end" if s["done"] else "tools",{"end":END,"tools":"tools"})
        graph.add_node("observe",observe)
        graph.add_edge("tools","observe")
        graph.add_conditional_edges("observe",lambda s:"end" if s["done"] else "model",{"end":END,"model":"model"})
        state=graph.compile().invoke(state,{"recursion_limit":max_calls*3+5})
    else:
        while not state["done"]:
            state=model_step(state)
            if not state["done"]:state=observe(tool_step(state))
    state["active_ms"]=round((time.monotonic()-started)*1000)
    return state
