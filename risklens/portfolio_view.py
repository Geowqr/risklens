"""Shared figures and formatting for the live dashboard and its offline HTML."""
import html

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from .portfolio import TABS

COLORS = ["#8060C4","#537CBB","#C59747","#BB647E","#48A49D","#8D83A7"]
EMPTY = "当前数据缺少本页所需字段或有效观察记录。"
REQUIREMENTS = (
    "需要合同号和观察月份。",
    "需要渠道、大区、产品、车辆类型或年龄段。",
    "需要期末 DPD，以及期初 DPD 或相邻月份的合同快照。",
    "需要案件分配日期、核后回收字段或可归属的月初欠款回收字段。",
    "需要放款年月、月末 DPD，以及从放款月开始的合同快照。",
)


def formatted(value,unit):
    if pd.isna(value):
        return "—"
    if unit=="%":
        return f"{value:.2%}"
    if isinstance(value,str):
        return value
    return f"{value:,.2f}".removesuffix(".00") + (" "+unit if unit else "")


def display_table(panel):
    # Keep the denominator in panel.data for analysis and coverage checks.
    out = panel.data.drop(columns=["有效DPD合同数"], errors="ignore")
    for c in out:
        if (panel.kind=="vtable" and c.startswith("MOB")) or c.endswith(("占比","率")):
            out[c] = out[c].map(lambda v:formatted(v,"%"))
    return out


def metric_display(value, unit):
    """Keep the main figure short; show the scale explicitly beside it."""
    if pd.isna(value):
        return "—", unit
    if unit == "%":
        return formatted(value, unit), ""
    if unit not in ("份", "", "%") and not isinstance(value, str):
        for divisor, scale in ((1e12, "万亿"), (1e8, "亿"), (1e4, "万")):
            if abs(value) >= divisor:
                return formatted(value / divisor, ""), scale + ("元" if unit == "CNY" else " " + unit)
    return formatted(value, ""), "元" if unit == "CNY" else unit


def age_time_chart(df):
    import numpy as np
    months = sorted(df["观察月"].unique())
    ages = sorted(df["MOB"].unique())
    def matrix(column):
        return df.pivot(index="MOB", columns="观察月", values=column).reindex(index=ages, columns=months)

    rates = matrix("累计DPD30+")
    batches = matrix("批次").fillna("")
    counts = matrix("起始合同数").fillna(0).astype(int)
    fig = go.Figure(go.Heatmap(
        x=months, y=[f"MOB{age}" for age in ages], z=rates.to_numpy(dtype=float),
        customdata=np.stack([batches.to_numpy(), counts.to_numpy()], axis=-1),
        zmin=0, zmax=max(.01, float(rates.max().max())),
        colorscale=[[0, "#b3eade"], [.35, "#59b8bb"], [.7, "#5974be"], [1, "#60399f"]],
        xgap=2, ygap=2, hoverongaps=False, colorbar=dict(tickformat=".1%", thickness=10, len=.9),
        hovertemplate="观察月 %{x} · %{y}<br>放款批次 %{customdata[0]}<br>起始合同 %{customdata[1]:,} 份"
                      "<br>累计 DPD30+ %{z:.2%}<extra></extra>",
    ))
    fig.update_xaxes(type="category", title="观察月", tickangle=-35, nticks=7, showgrid=False, automargin=True)
    fig.update_yaxes(type="category", title="账龄", autorange="reversed", nticks=14, showgrid=False, automargin=True)
    return fig


def chart(panel):
    df = panel.data
    x = df.columns[0]
    fig = go.Figure()
    if panel.kind=="age_time":
        fig = age_time_chart(df)
    elif panel.kind=="heat":
        fig.add_heatmap(x=list(df.columns[1:]),y=df[x].tolist(),z=df.iloc[:,1:].to_numpy(dtype=float),
                        zmin=0,zmax=1,colorscale="Teal",texttemplate="%{z:.1%}",
                        colorbar={"tickformat":".0%"},hovertemplate="%{y} → %{x}：%{z:.2%}<extra></extra>")
        fig.update_yaxes(autorange="reversed")
    elif panel.kind=="vintage":
        for _,row in df.iterrows():
            fig.add_scatter(name=str(row.iloc[0]),x=list(df.columns[1:]),y=row.iloc[1:].tolist(),mode="lines+markers",connectgaps=False)
    elif panel.kind=="rank":
        fig.add_bar(y=df[x],x=df.iloc[:,1],orientation="h",marker_color=COLORS[0])
        fig.update_yaxes(autorange="reversed")
    else:
        for c in df.columns[1:]:
            if panel.kind=="stack":
                fig.add_bar(name=c,x=df[x],y=df[c])
            else:
                fig.add_scatter(name=c,x=df[x],y=df[c],mode="lines+markers",connectgaps=False)
        if panel.kind=="stack":
            fig.update_layout(barmode="stack")
    if panel.unit=="%" and panel.kind not in ("heat", "age_time"):
        axis = fig.update_xaxes if panel.kind=="rank" else fig.update_yaxes
        axis(tickformat=".0%")
    fig.update_layout(colorway=COLORS,height=375,margin=dict(t=20,b=20,r=20,l=20),
                      legend=dict(orientation="h",y=-.18),hovermode="closest",
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    return fig


def filter_chat(ws, owner, choices, apply):
    import streamlit as st
    from .dashboard_filters import propose
    from .service import json_gateway
    from .ui import configured

    state = st.session_state.filter_dialog
    online = configured()
    with st.container(key="filter_conversation", gap="small"):
        st.caption(("在线对话 · 可以直接提问，筛选条件需确认后应用。" if online else
                    "本地筛选 · 未配置模型，可输入月份、阶段和列表中的客群名称。")
                   + " 基于已应用的范围，可连续补充条件。")
        transcript = st.container(gap="xsmall")
        question = st.chat_input("例如，最近三个月，只看华东的 M1 和 M2", key="filter_question", max_chars=500)
        if question and question.strip():
            history = state["history"]
            evidence = None
            try:
                with st.spinner("正在回答…"):
                    workflow = "filter"
                    reply = ""
                    if online:
                        from .main_chat import converse
                        result, workflow = converse(ws, owner, question, history=history, entry="filter", filter_draft=state["draft"])
                        reply = result["text"]
                        evidence = result.get("knowledge_context")
                    if workflow == "filter":
                        state["ready"] = False
                        draft, detail = propose(question, choices, state["draft"],
                                                [{"role":m["role"], "content":m["content"]} for m in history],
                                                json_gateway(ws) if online else None)
                        reply = (reply + "\n\n" + detail).strip()
                        if draft is not None:
                            state.update(draft=draft, ready=True)
            except Exception as exc:
                state["ready"] = False
                reply = str(exc) if type(exc) is ValueError else "本次请求未完成，请重试。"
            history.extend([{"role": "user", "content": question.strip()}, {"role": "assistant", "content": reply, "knowledge_context": evidence}])
            state["history"] = history[-6:]
        with transcript:
            for message in state["history"]:
                with st.chat_message(message["role"]):
                    if message["role"] == "assistant":
                        from .knowledge_view import render_knowledge
                        st.markdown(message["content"])
                        render_knowledge(message.get("knowledge_context"))
                    else:
                        st.text(message["content"])
        if state["ready"]:
            st.button("确认应用到五页看板", key="apply_filter_chat", type="primary",
                      icon=":material/check:", on_click=apply, args=(state["draft"], state["source"]))


def filter_toolbar(ws, owner):
    import streamlit as st
    from .portfolio import DIMENSIONS
    from .dashboard_filters import LABELS, as_lists, choices_for, describe
    from .service import build_portfolio

    frame = ws.approved_frame(owner)
    choices = choices_for(frame)
    namespace = ws.content_hash[:12]
    source = (ws.artifact_id, ws.filter_revision)
    if st.session_state.get("filter_dialog", {}).get("source") != source:
        st.session_state.pop("filter_dialog", None)

    def toggle_chat():
        dialog = st.session_state.setdefault("filter_dialog", dict(
            source=(ws.artifact_id, ws.filter_revision), draft=as_lists(ws.filters),
            history=[], ready=False, open=False))
        dialog["open"] = not dialog["open"]

    def apply(filters, expected):
        if expected != (ws.artifact_id, ws.filter_revision):
            st.session_state.pop("filter_dialog", None)
            return
        try:
            build_portfolio(ws, owner, filters)
        except ValueError as exc:
            st.session_state.filter_error = str(exc)
            return
        st.session_state.pop("filter_dialog", None)
        for key in LABELS:
            st.session_state["filter_" + key + "_" + namespace] = filters.get(key) or []

    def selector(column, key, label, placeholder, **kwargs):
        widget = "filter_" + key + "_" + namespace
        st.session_state.setdefault(widget, as_lists(ws.filters).get(key, []))
        return column.multiselect(label, choices.get(key, []), key=widget, placeholder=placeholder, **kwargs) or None

    with st.container(border=True, key="dashboard_filters", gap="xsmall"):
        with st.expander("**筛选分析范围**", expanded=True):
            with st.form("portfolio_filters_" + namespace, border=False):
                time_tab, segment_tab = st.tabs(["时间与阶段", "客群与渠道"])
                with time_tab:
                    a, b = st.columns(2)
                    selected = {"months": selector(a, "months", "观察月份", "全部月份")}
                    selected["stages"] = selector(
                        b, "stages", "逾期阶段", "全部阶段", disabled="stages" not in choices,
                        help="M1 为 1–30 天，M2 为 31–60 天，M3 为 61–90 天，M4+ 为 91 天及以上。按最新所选月的期末阶段选取合同。")
                with segment_tab:
                    dimensions = [key for key in DIMENSIONS if key in choices]
                    if not dimensions:
                        st.caption("当前数据没有可筛选的客群或渠道。")
                    for start in range(0, len(dimensions), 3):
                        group = dimensions[start:start+3]
                        for col, key in zip(st.columns(len(group)), group):
                            selected[key] = selector(col, key, DIMENSIONS[key], "全部")
                st.caption("不选表示全部。阶段以所选最新月份为准，保留入选合同的历史快照计算迁移与 Vintage。")
                submitted = st.form_submit_button("应用筛选", icon=":material/filter_alt:", type="primary")
        if submitted:
            try:
                with st.spinner("正在更新五页看板…"):
                    build_portfolio(ws, owner, selected)
                st.session_state.pop("filter_dialog", None)
            except ValueError as exc:
                st.error(str(exc))
        if "filter_error" in st.session_state:
            st.error(st.session_state.pop("filter_error"))
        opened = st.session_state.get("filter_dialog", {}).get("open", False)
        with st.container(horizontal=True, vertical_alignment="center", gap="xsmall", key="filter_actions"):
            st.caption("当前范围 · " + describe(ws.filters))
            st.button("收起对话" if opened else "对话筛选", key="toggle_filter_chat",
                      icon=":material/forum:", on_click=toggle_chat)
            st.button("重置筛选", key="reset_dashboard_filters", icon=":material/restart_alt:",
                      type="tertiary", on_click=apply, args=({}, (ws.artifact_id, ws.filter_revision)))
        if opened:
            filter_chat(ws, owner, choices, apply)


def interpret_panel(panel, ws, owner):
    """Send only the exact displayed aggregate, bound to its data version."""
    import streamlit as st
    import hashlib
    import json
    from .service import json_gateway
    from .interpretation import panel_payload, explain_payload, answer_panel_question
    from .ui import configured
    from .main_chat import converse
    import re
    from .knowledge_view import render_knowledge
    from .knowledge_catalog import catalog

    payload = panel_payload(panel, ws, owner, with_knowledge=False)
    identity = hashlib.sha256(json.dumps([catalog()[1], payload], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    cache = st.session_state.setdefault("panel_interpretations", {})
    def online_answer(question, history):
        from .usage_view import new_task
        new_task()
        from .memory import recall
        answer, _ = converse(ws, owner, question, history=history, panel=payload, entry="panel",
                             preferences=recall(st.session_state.get("meter"), question))
        return {"analysis":answer["text"], "route":"agent", "style":"normal", "review":answer.get("review"),
                "sources":re.findall(r"\[知识:([^\]]+)\]",answer["text"]),
                "knowledge_context":answer.get("knowledge_context")}

    def explain():
        if configured():
            return online_answer("解读当前图表。先读取当前组件，说明最值得关注的发现及其依据。", [])
        return explain_payload(panel_payload(panel, ws, owner), json_gateway(ws))

    if identity not in cache:
        with st.spinner("正在解读当前组件…"):
            try:
                result = explain()
            except Exception:
                # A model outage should not disable local queries on an approved aggregate.
                result = {"analysis": "暂时无法生成解读。你仍可询问图中的排名或数值。", "sources": [],
                          "knowledge_context": None, "unavailable": True}
        if len(cache) >= 80:
            cache.pop(next(iter(cache)))
        cache[identity] = result
    entry = cache[identity]
    messages = entry.setdefault("messages", [])

    def citations(turn):
        from .ui import render_review
        render_review(turn.get("review"))
        knowledge = turn.get("knowledge_context")
        if knowledge and turn.get("sources"):
            cited = [doc for doc in knowledge["evidence"] if doc["id"] in turn["sources"]]
            render_knowledge({**knowledge, "evidence": cited}, used_sources=turn["sources"])

    def render_turn(turn):
        with st.chat_message(turn["role"]):
            if turn["role"] == "user":
                st.text(turn["content"])
            else:
                if turn.get("route") == "calculation":
                    st.text(turn["content"])
                else:
                    st.markdown(turn["content"])
                citations(turn)

    st.caption(f"数据范围为当前组件 · 观察月 {payload['observation_month'] or '未指定'} · 数据版本 {ws.content_hash[:12]}")
    transcript = st.container()
    question = st.chat_input("针对这个组件继续提问…", key="panel_question_" + identity, max_chars=2000)
    history_box = transcript.container(key="panel_followup_history", height=380, border=False,
                                      autoscroll=bool(messages or question))
    with history_box:
        st.markdown(entry["analysis"])
        citations(entry)
        if entry.get("unavailable") and st.button("重试解读", key="retry_" + identity):
            refreshed = explain()
            entry.update(refreshed, unavailable=False)
            st.rerun(scope="fragment")
        for turn in messages:
            render_turn(turn)
    if question and question.strip():
        user_turn = {"role": "user", "content": question.strip()}
        context = [{"role": "assistant", "content": entry["analysis"]}, *messages]
        with history_box:
            render_turn(user_turn)
            try:
                with st.spinner("正在分析你的追问…"):
                    if configured():
                        answer = online_answer(question, context)
                    else:
                        answer = answer_panel_question(payload, question, context, json_gateway(ws),
                                                       style=entry.get("style", "normal"))
            except Exception as exc:
                st.error(str(exc) if isinstance(exc, ValueError) else "追问暂未完成，请重试。")
                return
            entry["style"] = answer["style"]
            reply = {"role": "assistant", "content": answer["analysis"], "sources": answer["sources"],
                     "route": answer["route"], "knowledge_context": answer["knowledge_context"],
                     "review":answer.get("review")}
            messages.extend([user_turn, reply])
            del messages[:-60]
            render_turn(reply)


def render_report(report, ws=None, owner=None):
    import streamlit as st

    @st.dialog("智能解读", width="large")
    def show_interpretation(panel):
        st.subheader(panel.title)
        try:
            interpret_panel(panel, ws, owner)
        except Exception as exc:
            st.error(str(exc) if isinstance(exc, ValueError) else "解读暂未完成，请重试。")

    def interpretation_button(panel, key):
        if ws is None:
            return
        with st.container(horizontal_alignment="right"):
            if st.button("智能解读", key="interpret_" + key, icon=":material/auto_awesome:", type="tertiary"):
                show_interpretation(panel)

    with st.container(key="dashboard_surface"):
        tabs = st.tabs(list(TABS), key="portfolio_sections", on_change="rerun")
        for index, (tab, panels) in enumerate(zip(tabs, report.pages)):
            if not tab.open:
                continue
            with tab:
                if not panels:
                    if ws is not None and any(ws.filters.values()) and not any(report.pages):
                        st.info("当前筛选没有匹配的可分析记录，请放宽条件或点击“重置筛选”。")
                    else:
                        st.info(EMPTY + REQUIREMENTS[index])
                    continue
                items = [p for p in panels if p.kind == "kpi"]
                if items:
                    with st.container(key=f"kpi_grid_{index}", gap=None):
                        for pos, panel in enumerate(items):
                            with st.container(border=True, height="stretch", key=f"glass_kpi_{index}_{pos}", gap="xxsmall"):
                                value = panel.data.iat[0, 0]
                                label, unit = metric_display(value, panel.unit)
                                st.metric(panel.title, label, border=False, help="完整数值 " + formatted(value, panel.unit))
                                st.caption("单位：" + unit if unit else "百分比")
                                st.caption(panel.delta or "当前观察月")
                                st.space("stretch")
                                interpretation_button(panel, f"{index}_kpi_{pos}_{panel.title}")
                charts = [(pos, p) for pos, p in enumerate(panels) if p.kind not in ("kpi", "table", "vtable")]
                if charts:
                    with st.container(key=f"chart_grid_{index}", gap=None):
                        for pos, panel in charts:
                            with st.container(border=True, height="stretch", key=f"glass_chart_{index}_{pos}", gap="xsmall"):
                                st.markdown("**" + panel.title + "**")
                                st.plotly_chart(chart(panel), key=f"portfolio_{index}_{pos}", width="stretch",
                                                alt=panel.title + "。" + panel.note, config={"displaylogo": False})
                                st.caption(panel.note)
                                st.space("stretch")
                                interpretation_button(panel, f"{index}_{pos}")
                for pos, panel in enumerate(panels):
                    if panel.kind not in ("table", "vtable"):
                        continue
                    with st.container(border=True, key=f"glass_table_{index}_{pos}"):
                        st.markdown("**" + panel.title + "**")
                        st.caption(panel.note)
                        st.dataframe(display_table(panel), hide_index=True, width="stretch",
                                     height=min(360, 40 + 35 * len(panel.data)), alt=panel.title)
                        interpretation_button(panel, f"{index}_{pos}")


def offline(report, version, artifact):
    panels_html = []
    buttons = []
    for i,(name,panels) in enumerate(zip(TABS,report.pages)):
        buttons.append(f'<button type="button" role="tab" id="tab{i}" aria-controls="page{i}" aria-selected="{str(i==0).lower()}" onclick="showPage({i})">{html.escape(name)}</button>')
        cards = []
        # Keep each row a single card type, as in the interactive dashboard.
        ordered = sorted(enumerate(panels), key=lambda item: (
            0 if item[1].kind == "kpi" else 2 if item[1].kind in ("table", "vtable") else 1))
        row_type = None
        for j,p in ordered:
            cls = "wide"
            if p.kind=="kpi":
                cls = "metric"
                body = '<strong>'+html.escape(formatted(p.data.iat[0,0],p.unit))+'</strong><small>'+html.escape(p.delta)+'</small>'
            elif p.kind in ("table","vtable"):
                body = display_table(p).to_html(index=False,escape=True,na_rep="—",border=0)
            else:
                cls = "chart"
                payload = chart(p).to_json().replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
                body = f'<div class="plot" id="plot{i}_{j}"></div><script type="application/json">{payload}</script>'
            if cls != row_type:
                if row_type:
                    cards.append('</div>')
                cards.append('<div class="grid">')
                row_type = cls
            cards.append(f'<article class="{cls}"><h2>{html.escape(p.title)}</h2><p>{html.escape(p.note)}</p>{body}</article>')
        if row_type:
            cards.append('</div>')
        if not cards:
            cards.append('<p>'+EMPTY+REQUIREMENTS[i]+'</p>')
        panels_html.append(f'<section role="tabpanel" id="page{i}" aria-labelledby="tab{i}" '+('hidden' if i else '')+'>'+"".join(cards)+'</section>')
    css = """*{box-sizing:border-box}body{font:15px system-ui,sans-serif;color:#172f3a;background:#f5f7f7;margin:0}
main{max-width:1380px;margin:auto;padding:26px}nav{display:flex;gap:6px;overflow:auto;border-bottom:1px solid #bdcecc;margin:24px 0}
button{background:transparent;color:#324e55;border:0;padding:14px;white-space:nowrap;cursor:pointer;font:inherit}
button[aria-selected=true]{color:#06625c;border-bottom:3px solid;font-weight:bold}.grid{display:flex;flex-wrap:wrap;gap:16px}
body{background:radial-gradient(ellipse at 10% 5%,#def1ed,transparent 55%),radial-gradient(ellipse at 90% 60%,#e1e9f9,transparent 55%),#f5f7f7}
article{background:linear-gradient(145deg,#ffffffb8,#ffffff60);border:1px solid #ffffffc4;border-radius:22px;padding:20px;overflow:auto;box-shadow:inset 0 1px 0 #fff,0 8px 28px #18464d0d;backdrop-filter:blur(24px) saturate(150%)}article{min-width:0}.wide{flex:1 1 100%}.chart{flex:1 1 calc(50% - 8px)}.metric{min-height:150px;flex:1 1 calc(25% - 12px)}
.grid+.grid{margin-top:16px}
h2{font-size:17px}strong{font-size:26px}small{display:block}p,small{color:#465d65}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px;border-bottom:1px solid #eee}
@media(max-width:920px){.metric{flex-basis:calc(50% - 8px)}}
@media(max-width:800px){main{padding:12px}.chart{flex-basis:100%}}@media(max-width:440px){.metric{flex-basis:100%}}"""
    script = """function showPage(i){document.querySelectorAll('[role=tab]').forEach((b,j)=>b.setAttribute('aria-selected',String(i===j)));
document.querySelectorAll('[role=tabpanel]').forEach((p,j)=>{p.hidden=i!==j;if(j===i)p.querySelectorAll('.plot').forEach(el=>{
if(!el.data){const f=JSON.parse(el.nextElementSibling.textContent);Plotly.newPlot(el,f.data,f.layout,{responsive:true,displaylogo:false})}else Plotly.Plots.resize(el)})})}
showPage(0);"""
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RiskLens 贷后风控看板</title><style>'+css+'</style><script>'+get_plotlyjs()+'</script><main><h1>贷后风控看板</h1><p>观察月 '+html.escape(report.period or "—")+' · 数据版本 '+html.escape(version[:12])+' · 批准文件 '+html.escape(artifact)+'</p><nav role="tablist">'+"".join(buttons)+'</nav>'+"".join(panels_html)+'</main><script>'+script+'</script></html>').encode("utf-8")
