"""Independent chart workspace. Its state is scoped to the approved artifact."""
import re

import streamlit as st

from .chart_tools import TYPES, html_plot, make_plot, mentioned_metrics, run_chart, standalone


def draw(plot, key):
    st.text(plot["title"])
    st.plotly_chart(plot["fig"],key=key,theme=None,width="stretch",
                    alt=f"比较{plot['title']}，共 {len(plot['data'])} 组，详细数值见下表。")


def choices(meta, kind, dim, metrics):
    available = meta["metrics"]
    dims = meta["dimension"]
    group = dim or ("观察月" if len(meta["months"]) > 1 else next(iter(dims[1:]), "观察月"))
    fields = metrics or [c for c in ("客户数","未偿本金") if c in available] or ["合同数"]
    plans = {}
    kinds = [kind] if kind else (["heatmap"] if len(fields)>2 else ["line","bar"])
    for k in kinds:
        p = dict(type=k, dimension=group, y=fields[0])
        name = TYPES[k]
        if k in ("bubble","scatter"):
            axes = list(dict.fromkeys(c for c in [*(metrics or []),"合同数","DPD30+账户占比","未偿本金",*available] if c in available))
            count = 3 if k == "bubble" else 2
            if len(axes) < count or len(metrics) > count:
                continue
            p.update(x=axes[0], y=axes[1])
            if count == 3:
                p["size"] = axes[2]
            detail = " × ".join(axes[:2]) + (" · 面积 "+axes[2] if count == 3 else "")
        else:
            axes = fields if metrics or k in ("line","bar") else fields[:1]
            if k == "pie" and not dim and len(dims)>1:
                p["dimension"] = dims[1]
            if len(axes)>1:
                if k == "heatmap":
                    p["metrics"] = axes[1:]
                elif k in ("line","bar") and len(axes)==2:
                    p["metrics"] = axes[1:]
                    name = "双轴折线图" if k=="line" else "柱线组合图"
                else:
                    continue
            detail = " / ".join(axes)
            if k in ("line","bar") and len(axes)==2:
                detail = "左轴 "+axes[0]+" · 右轴 "+axes[1]
        plans[name+" · "+p["dimension"]+" · "+detail] = p
    if not kind and not metrics and not dim and "vintage" in meta:
        plans["账龄曲线 · 放款批次 × MOB · 累计 DPD30+"] = dict(type="line",dimension="MOB",y="累计DPD30+")
    return plans


def recommendation_reason(params):
    dim, kind = params["dimension"], params["type"]
    if dim == "MOB":
        return "从放款月对齐各批次，比较相同账龄下累计逾期风险的变化。"
    if params.get("metrics") and kind in ("line","bar"):
        left, right = params["y"], params["metrics"][0]
        if kind == "bar":
            return f"用柱高比较{left}，用折线观察{right}，便于区分两个指标。"
        return f"左右轴分别显示{left}和{right}，量级不同时也能对照变化方向。"
    return {
        "line": "按观察月追踪变化，便于识别趋势和转折。" if dim=="观察月" else f"对照各{dim}的指标水平，找出差距较大的组。",
        "bar": f"用柱高比较不同{dim}的数值，便于识别高低差异。",
        "scatter": "比较两个指标的关系，找出偏离整体分布的组。",
        "bubble": "在横纵轴之外，用气泡面积表示第三项指标的大小。",
        "pie": "比较同一时点各组在合计值中的占比。",
        "heatmap": "通过颜色深浅定位数值集中或异常的分组。",
        "area": "用填充面积突出指标水平和变化幅度。",
    }[kind]


def panel(ws, owner):
    from .ui import configured
    state = st.session_state
    meta, _ = standalone(ws.approved_frame(owner))
    with st.container(horizontal=True, gap="small"):
        kind = st.selectbox("图表类型",list(TYPES),index=None,placeholder="不限",format_func=TYPES.get,
                            key="skill_option_chart_kind",persist_state="session")
        dim = st.selectbox("分析维度",meta["dimension"],index=None,placeholder="不限",
                           key="skill_option_chart_dim",persist_state="session")
        metrics = st.multiselect("关注指标",meta["metrics"],placeholder="按需筛选",
                                 key="skill_option_chart_metrics",persist_state="session")
    plans = choices(meta, kind, dim, metrics)
    token = (ws.artifact_id, kind, dim, tuple(metrics))
    recommended = state.get("skill_option_chart_recommended")
    matched = recommended and recommended[0] == token
    if matched:
        plans = recommended[1]
    if not plans:
        st.info("当前搭配不适用。双轴图选两项指标，多项同单位指标可选热力图。")
        return
    identity = (token, tuple(plans))
    if state.get("skill_option_chart_identity") != identity:
        state.pop("skill_option_chart_pick", None)
        state.skill_option_chart_identity = identity
    selected = st.radio("模型推荐 · 请选择方案" if matched else "选择绘图方案",
                        list(plans),index=None,key="skill_option_chart_pick",
                        horizontal=bool(matched),
                        captions=[recommendation_reason(p) for p in plans.values()] if matched else None,
                        persist_state="session")
    with st.container(horizontal=True, vertical_alignment="center",gap="small"):
        if st.button("推荐图型和指标",key="chart_recommend",disabled=not configured(),
                     help=None if configured() else "配置大模型 API 后可用，也可直接选择上方方案。"):
            filters = [v for v in (TYPES.get(kind),dim,"、".join(metrics)) if v]
            state.queued_prompt = "，".join([*filters,"请推荐图型和指标，先不要绘制。"])
            state.chart_action = ("recommend",token,choices(meta,kind,dim,metrics))
            st.rerun()
        if st.button("生成统计图",key="chart_generate",type="primary",disabled=not selected):
            state.queued_prompt = "绘制："+selected
            state.chart_action = ("draw",token,plans[selected])
            st.rerun()
        st.caption("选方案后生成，文字要求写在下方主输入框。")


def show_saved(ws):
    saved = st.session_state.get("skill_outputs",{}).get("chart")
    if saved and saved["artifact"] == ws.artifact_id:
        plot = saved["plot"]
        draw(plot,"standalone_chart")
        with st.expander("查看绘图数据"):
            st.dataframe(plot["data"], hide_index=True,alt=plot["title"]+"的分组值")
        st.download_button("下载交互图 HTML",saved["files"]["统计图.html"],"统计图.html",
                           "text/html",on_click="ignore",key="chart_download")


def respond(ws, owner, text, progress=None):
    from provider import request
    from .ui import message, configured
    from .usage import QuotaError
    action = st.session_state.pop("chart_action", None)
    saved = st.session_state.get("skill_outputs",{}).get("chart",{})
    current = saved.get("params") if saved.get("artifact")==ws.artifact_id else None
    history = [{"role":m["role"],"content":m["text"]} for m in st.session_state.chat_display[:-1]
               if m.get("chart_version")==ws.artifact_id]
    st.session_state.chat_display[-1]["chart_version"] = ws.artifact_id
    preferred = {k:st.session_state.get("skill_option_chart_"+k) for k in ("kind","dim","metrics")}
    try:
        from .turn import checkpoint
        state = st.session_state
        token = (ws.artifact_id, preferred["kind"], preferred["dim"], tuple(preferred["metrics"] or []))
        if action and action[1] != token:
            raise ValueError("数据或选项已更改，请重新选择方案")
        recommended = state.get("skill_option_chart_recommended")
        selection = re.fullmatch(r"(?:请|画|绘制|选择|采用|就用|用|按)*第?([一二三123])个?方案[，, ]*(?:绘制出来|绘制|画出来|画图)?[。！]?", text.strip())
        if (not action and re.search(r"推荐|可以[绘制画]+什么图|适合[绘制画]*什么图|能画什么图", text)
                and not re.search(r"并绘制|直接画|并生成|按.*推荐.*(?:画|绘制|生成)|[（(]推荐[）)]|不推荐|不要推荐", text)):
            meta, _ = standalone(ws.approved_frame(owner))
            metrics = list(dict.fromkeys(mentioned_metrics(meta, text))) or preferred["metrics"]
            dim = next((d for d in meta["dimension"] if d in text), preferred["dim"])
            kind = next((k for k,v in TYPES.items() if v in text), preferred["kind"])
            action = ("recommend", token, choices(meta,kind,dim,metrics))
        if action and action[0] == "recommend":
            meta, source = standalone(ws.approved_frame(owner))
            candidates = action[2]
            valid = {}
            reason = ""
            for name, params in candidates.items():
                try:
                    make_plot(params, source, validate_only=True)
                    valid[name] = params
                except ValueError as exc:
                    reason = str(exc)
            if not valid:
                raise ValueError(reason or "没有适用方案")
            if not configured():
                raise ValueError("请配置大模型 API 或直接选择卡片方案")
            from provider import request_json
            if progress:
                progress("正在核对绘图方案")
            result = request_json('只在候选中选择至多两种适合的方案并按推荐度排序。返回 {"ids":[0,1]}，编号从0开始，不适用返回空数组。',
                                  {"候选":list(valid),"月份数":len(meta["months"])}, "chart-plan-v1",session_id=owner)
            checkpoint()
            ids = result.get("ids") if isinstance(result,dict) else None
            if not isinstance(ids,list) or not 1 <= len(ids) <= 2 or any(type(i)!=int or not 0<=i<len(valid) for i in ids):
                raise ValueError("模型未选出可用方案，请调整筛选或直接选择卡片内的方案")
            plans = {list(valid)[i]:valid[list(valid)[i]] for i in ids}
            state.skill_option_chart_recommended = (token, plans)
            state.report_open = True
            reply = {"text":"已在下方统计绘图卡片中推荐方案，请选择后点击「生成统计图」。"}
        elif action or (selection and recommended) or re.fullmatch(r"(?:请|帮我|请帮我)?(?:绘制|画|生成)(?:一张|一下)?账龄曲线[。！]?",text.strip()):
            if action:
                params = action[2]
            elif selection:
                index = "一二三123".index(selection[1]) % 3
                if recommended[0]!=token or index>=len(recommended[1]):
                    raise ValueError("请重新选择当前卡片中的方案")
                params = list(recommended[1].values())[index]
            else:
                params = dict(type="line",dimension="MOB",y="累计DPD30+")
            _, source = standalone(ws.approved_frame(owner))
            plot = make_plot(params,source)
            receipt = "已绘制 "+plot["title"]
            reply = dict(text=receipt,chart=dict(plot=plot,params=params),
                         traces=[dict(tool="create_chart",args=params,result=dict(receipt=receipt))])
        else:
            if not configured():
                raise ValueError("请配置大模型 API 或直接选择卡片方案")
            reply = run_chart(ws,owner,text,history,
                              lambda messages,tools,timeout:request(messages,tools,timeout,session_id=owner),
                              current=current,preferred=preferred,progress=progress)
        result = reply.pop("chart",None)
        if result:
            title = result["plot"]["title"]
            page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>统计图</title>' + html_plot(result["plot"]) + "</html>"
            result.update(artifact=ws.artifact_id,title="统计绘图",scope=title,files={"统计图.html":page.encode()})
            checkpoint()
            state.report_open = False
            st.session_state.setdefault("skill_outputs",{})["chart"] = result
        message("assistant",chart_version=ws.artifact_id,**reply)
    except (QuotaError,ValueError) as exc:
        message("assistant",str(exc)+"。原图保持不变。")
    except Exception as exc:
        message("assistant",f"绘图请求未完成（{type(exc).__name__}），原图保持不变。")
