"""Independent chart workspace. Its state is scoped to the approved artifact."""
import re

import streamlit as st

from .chart_style import DISPLAY_UNITS, PREFIX, apply_style, controls, format_request, settings
from .chart_tools import TYPES, html_plot, make_plot, mentioned_metrics, run_chart, standalone


def draw(plot, key):
    st.text(plot["title"])
    st.plotly_chart(plot["fig"],key=key,theme=None,width="stretch",
                    alt=f"比较{plot['title']}，共 {len(plot['data'])} 组，详细数值见下表。")


def panel(ws, owner):
    from .ui import configured
    state = st.session_state
    for name,value in state.pop(PREFIX+"pending_format", {}).items():
        state[PREFIX+name] = value
    meta, source = standalone(ws.approved_frame(owner))
    with st.container(horizontal=True, gap="small"):
        metrics = st.multiselect("关注指标",meta["metrics"],placeholder="按需筛选",
                                 key="skill_option_chart_metrics",persist_state="session")
        dim = st.selectbox("分析维度",meta["dimension"],index=None,placeholder="不限",
                           key="skill_option_chart_dim",persist_state="session")
        kind = st.selectbox("图表类型",list(TYPES),index=None,placeholder="不限",format_func=TYPES.get,
                            key="skill_option_chart_kind",persist_state="session")
        st.selectbox("显示单位", DISPLAY_UNITS, key=PREFIX+"unit", persist_state="session",
                     format_func=lambda v: "原始值" if v=="原值" else v,
                     help="自动按各轴量级选择单位。百分比小数位可在图表样式中设置。")
    token = (ws.artifact_id, kind, dim, tuple(metrics))
    recommended = state.get("skill_option_chart_recommended")
    if state.pop("skill_option_chart_reset_pick", False):
        state.pop("skill_option_chart_pick", None)
    selected = None
    if recommended and recommended[0] == token:
        _, plans, reasons = recommended
        selected = st.radio("模型方案 · 请选择", list(plans), index=None,
                            key="skill_option_chart_pick", horizontal=True,
                            captions=[reasons[name] for name in plans], persist_state="session")
    else:
        st.caption("可在下方说明分析目的，或直接获取方案。图型和指标均可留空，由模型判断。")
    with st.container(horizontal=True, vertical_alignment="center",gap="small"):
        saved = state.get("skill_outputs", {}).get("chart", {})
        has_chart = saved.get("artifact") == ws.artifact_id
        apply = controls(has_chart)
        if has_chart and (apply or any(saved.get("style", {}).get(k) != settings(state)[k]
                                      for k in ("unit","percent_digits","digits"))):
            params = saved["params"]
            save_chart(ws, dict(params=params, plot=make_plot(params, source)))
            st.rerun()
        ready = bool(recommended and recommended[0] == token)
        if st.button("重新获取方案" if ready else "获取绘图方案", key="chart_recommend",
                     type="secondary" if ready else "primary", disabled=not configured(),
                     help=None if configured() else "配置大模型 API 后可获取方案。"):
            filters = [v for v in (TYPES.get(kind),dim,"、".join(metrics)) if v]
            state.queued_prompt = "，".join([*filters,"请根据数据提出绘图方案并说明理由，先不要绘制。"])
            state.chart_action = ("recommend",token)
            st.rerun()
        if selected and st.button("生成统计图",key="chart_generate",type="primary"):
            state.queued_prompt = "绘制："+selected
            state.chart_action = ("draw",token,plans[selected])
            st.rerun()
        if recommended and recommended[0] == token:
            st.caption("选方案后生成，文字要求写在下方主输入框。")


def save_chart(ws, result, style=None):
    from .turn import checkpoint
    style = style or settings(st.session_state)
    plot = apply_style(result["plot"], result["params"], style)
    page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>统计图</title>' + html_plot(plot) + "</html>"
    result.update(artifact=ws.artifact_id, title="统计绘图", scope=plot["title"],
                  style=style, files={"统计图.html":page.encode()})
    checkpoint()
    st.session_state.setdefault("skill_outputs", {})["chart"] = result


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
        style = {**settings(state), **state.get(PREFIX+"pending_format", {})}
        if not action:
            only_format = not re.search(r"生成|绘制|出图|画图|画一|方案|推荐|改成.*图|更换指标|维度|颜色|配色|标签|换成.*图",text)
            format_hint = re.search(r"单位|小数|保留.{0,3}位|原始值|原值|[千亿万]|百分.*位",text)
            if format_hint:
                changes = format_request(text,style,owner,only_format and configured())
                if changes:
                    style.update(changes)
                    if only_format and current:
                        _, source = standalone(ws.approved_frame(owner))
                        save_chart(ws,dict(params=current,plot=make_plot(current,source)), style)
                    checkpoint()
                    state[PREFIX+"pending_format"] = {**state.get(PREFIX+"pending_format",{}),**changes}
                    if only_format:
                        labels = {"unit":"显示单位","percent_digits":"百分比小数位","digits":"其他数值小数位"}
                        summary = "，".join(labels[k]+"为"+str(v) for k,v in changes.items())
                        message("assistant",("已更新当前图，" if current else "已设置，")+summary+"。",chart_version=ws.artifact_id)
                        return
        selection = re.fullmatch(r"(?:请|画|绘制|选择|采用|就用|用|按)*第?([一二三123])个?方案[，, ]*(?:绘制出来|绘制|画出来|画图)?[。！]?", text.strip())
        requested = preferred
        # Examples and past choices inform the model, but do not bind the current axes.
        explicit = " ".join(part for part in re.split(r"[，,。；;]", text) if not re.search(
            r"比如|例如|举例|示例|不想|不要用|不用|不一定|除了|上次|之前|是否|可以用吗", part))
        named = {k for k,v in TYPES.items() if v in explicit}
        if "柱线组合图" in explicit:
            named.add("bar")
        vintage = re.search(r"账龄曲线|Vintage曲线|MOB曲线", explicit, re.I)
        asks_options = re.search(r"推荐|方案|什么图|怎么分析|如何分析|怎么展示|怎么可视化|怎么画", text)
        open_request = (not named and not vintage and not re.search(r"改成|换成|修改|调整", text)
                        and re.search(r"绘制|画一|画个|画图|可视化|出图|生成图|做个图|做图|绘图", text))
        direct = re.search(r"并绘制|直接画|直接绘制|并生成|按.*推荐.*(?:画|绘制|生成)|[（(]推荐[）)]|不推荐|不要推荐", text)
        context = None
        if not (action or selection or direct) and (asks_options or open_request):
            context = standalone(ws.approved_frame(owner))
            meta, _ = context
            metrics = list(dict.fromkeys(mentioned_metrics(meta, explicit))) or preferred["metrics"]
            dims = [d for d in meta["dimension"] if d in explicit]
            dim = dims[0] if len(dims) == 1 else preferred["dim"]
            kind = next(iter(named)) if len(named) == 1 else preferred["kind"]
            if vintage:
                dim, kind, metrics = "MOB", "line", ["累计DPD30+"]
            requested = dict(kind=kind, dim=dim, metrics=metrics)
            if "双轴" in explicit or "柱线组合图" in explicit:
                requested["dual"] = True
            action = ("recommend", token)
        if action and action[0] == "recommend":
            meta, source = context or standalone(ws.approved_frame(owner))
            if not configured():
                raise ValueError("请先配置大模型 API")
            from .chart_planning import recommend
            if progress:
                progress("正在核对绘图方案")
            state.pop("skill_option_chart_recommended", None)
            plans, reasons = recommend(meta, source, text, requested, owner)
            if ws.artifact_id != token[0]:
                raise ValueError("数据版本已变化，请重新推荐")
            state.skill_option_chart_recommended = (token, plans, reasons)
            state.skill_option_chart_reset_pick = True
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
                raise ValueError("请先配置大模型 API")
            reply = run_chart(ws,owner,text,history,
                              lambda messages,tools,timeout:request(messages,tools,timeout,session_id=owner),
                              current=current,preferred=preferred,progress=progress)
        result = reply.pop("chart",None)
        if result:
            save_chart(ws, result, style)
            state.report_open = False
        message("assistant",chart_version=ws.artifact_id,**reply)
    except (QuotaError,ValueError) as exc:
        message("assistant",str(exc)+"。原图保持不变。")
    except Exception as exc:
        message("assistant",f"绘图请求未完成（{type(exc).__name__}），原图保持不变。")
