"""Conversation-first UI; data and proposals are private session state."""
import secrets
from pathlib import Path
import pandas as pd
import streamlit as st
from . import __version__
from .advisor import initial_draft, advise_fields, proposal_plan, optimize_prompt, demo_frame
from .data import profile, FIELDS, read_upload, sheets, digest
from .workflow import Workspace
from .metrics import capabilities, RATES
from .service import json_gateway, build_analysis, publish_layout, undo_layout
from .exports import snapshot, figure

ASSETS=Path(__file__).resolve().parents[1]/"assets"
STAGES={"CORRECTIONS_PENDING":"待确认字段与修正","REVIEW_PENDING":"待复核修正版","DATA_APPROVED":"数据已批准","DASHBOARD_READY":"看板已生成"}

def init():
    defaults={"workspace":None,"upload_revision":0,"chat_display":[],"chat_attempts":0,
              "prompt_draft":"","prompt_history":[],"draft_revision":0,"selected_skill":"risk_overview",
              "goal":"","loaded_upload":"","file_name":"","needs_understanding":False}
    if "owner" not in st.session_state:st.session_state.owner=secrets.token_urlsafe(24)
    for k,v in defaults.items():
        if k not in st.session_state:st.session_state[k]=v

def current():
    init();return st.session_state.workspace,st.session_state.owner

def reset():
    st.session_state.workspace=None;st.session_state.chat_display=[]
    st.session_state.loaded_upload="";st.session_state.file_name=""
    st.session_state.upload_revision+=1;st.session_state.draft_revision+=1
    st.session_state.needs_understanding=False;st.session_state.goal=""
    st.session_state.prompt_history=[];st.session_state.pending_prompt=""
    for k in ["field_draft","is_demo"]:st.session_state.pop(k,None)

def fail(exc):
    st.error(str(exc) if isinstance(exc,ValueError) else "操作未完成，请检查配置或文件。错误类型："+type(exc).__name__)

def configured():
    from provider import settings
    return bool(settings()["MODEL_API_KEY"])

def requester():
    ws,owner=current()
    if ws is not None:return json_gateway(ws)
    from provider import request_json
    return lambda system,payload,prompt_version="ui-v1":request_json(system,payload,prompt_version,session_id=owner)

def message(role,text,**extra):
    st.session_state.chat_display.append({"id":secrets.token_hex(8),"role":role,"text":text,**extra})

def display_frame(frame):
    from collections import Counter
    labels=frame.attrs.get("column_labels",{})
    names=[labels.get(c,c) for c in frame]
    counts=Counter(names)
    return frame.rename(columns={c:(labels.get(c,c) if counts[labels.get(c,c)]==1 else str(labels.get(c,c))+" · "+c) for c in frame})

def load_dataset(raw,name,source,demo=False):
    st.session_state.workspace=Workspace(raw,st.session_state.owner,source)
    st.session_state.loaded_upload=source;st.session_state.file_name=name
    st.session_state.field_draft=initial_draft(raw);st.session_state.draft_revision+=1
    st.session_state.is_demo=demo;st.session_state.chat_display=[];st.session_state.needs_understanding=True
    message("user",("使用合成体验数据：" if demo else "上传文件：")+name)

def understand_pending():
    if not st.session_state.needs_understanding:return
    st.session_state.needs_understanding=False
    ws,_=current()
    if ws is None:return
    if not configured():
        message("assistant","当前为本地规则体验。已保留所有字段；配置模型后可使用字段语义理解、对话修正和提示词优化。")
        return
    try:
        with st.spinner("正在理解表格字段…"):
            draft=advise_fields(ws.raw,st.session_state.field_draft,"首次理解所有字段，提出分析方向和需确认的问题。",requester())
        st.session_state.field_draft=draft;st.session_state.draft_revision+=1
        message("assistant",draft["summary"])
    except Exception as exc:
        message("assistant","模型字段理解未完成（"+type(exc).__name__+"）。已保留原表和规则候选，可以重试或手动调整。")

def render_history():
    for i,item in enumerate(st.session_state.chat_display):
        with st.chat_message(item["role"]):
            st.markdown(item["text"])
            for j,t in enumerate(item.get("traces",[])):
                if "rows" in t.get("result",{}):render_result(t["result"],t.get("args",{}).get("chart_type","bar"),f"chat_{i}_{j}")
                with st.expander("工具依据 · "+t["tool"]):st.json(t)

def correction_card(ws,owner):
    if "field_draft" not in st.session_state:st.session_state.field_draft=initial_draft(ws.raw)
    draft=st.session_state.field_draft
    with st.chat_message("assistant"):
        st.subheader("请确认我对这份数据的理解")
        st.caption(f"{len(ws.raw):,}条记录 · {len(ws.raw.columns)}个字段 · 原文件保持只读")
        display=[{"原字段":str(ws.raw.columns[int(f['source'][1:])]),"理解与分析用途":f["meaning"],
                  "候选业务字段":f["target"] or "保留原字段做通用分析"} for f in draft["fields"]]
        st.dataframe(pd.DataFrame(display),hide_index=True,height=min(320,40+len(display)*35),alt="待确认的字段解释；未匹配内部字段的列仍可分析")
        for q in draft.get("questions",[]):st.warning(q)
        if draft.get("cell_edits"):
            st.markdown("**待应用的单元格修正**")
            st.dataframe(pd.DataFrame(draft["cell_edits"]),hide_index=True,alt="待用户确认的单元格变更")
        st.caption("哪里理解有误，可以在下方告诉我。额外字段仍可分析分布、缺失与数值统计。")
        with st.expander("手动调整字段、单位与缺失处理"):
            rev=str(st.session_state.draft_revision)
            rows=[{"source":f["source"],"原字段":str(ws.raw.columns[int(f['source'][1:])]),
                   "target":f["target"] or "保留原字段",**{k:f[k] for k in ["kind","scale","missing","fill_value","special_missing"]}} for f in draft["fields"]]
            with st.form("manual_"+rev):
                edited=st.data_editor(pd.DataFrame(rows),hide_index=True,num_rows="fixed",disabled=["source","原字段"],key="mapping_"+rev,
                    alt="手动调整字段类型、业务匹配、单位与缺失处理",
                    column_config={"source":None,"target":st.column_config.SelectboxColumn("业务匹配（可选）",options=["保留原字段"]+list(FIELDS)),
                    "kind":st.column_config.SelectboxColumn("类型",options=["auto","numeric","category","date","identifier","text"]),
                    "scale":st.column_config.SelectboxColumn("金额倍率",options=[1,10000]),
                    "missing":st.column_config.SelectboxColumn("缺失处理",options=["keep","unknown","exclude","fill"]),
                    "fill_value":st.column_config.TextColumn("有依据的补值"),"special_missing":st.column_config.CheckboxColumn("999/-999视为缺失")})
                date=st.text_input("观察日期（可选；业务分析无月份字段时填写）",value=draft.get("snapshot",""))
                currency=st.text_input("业务金额币种",value=draft.get("currency","CNY"),max_chars=12)
                if st.form_submit_button("更新修正建议"):
                    fields=[]
                    for old,(_,row) in zip(draft["fields"],edited.iterrows()):
                        fields.append({**old,**{k:row[k] for k in ["kind","missing","fill_value","special_missing"]},
                            "target":"" if row["target"]=="保留原字段" else row["target"],"scale":int(row["scale"])})
                    candidate={**draft,"fields":fields,"snapshot":date,"currency":currency}
                    try:
                        proposal_plan(candidate);st.session_state.field_draft=candidate;st.session_state.draft_revision+=1;st.rerun()
                    except Exception as exc:fail(exc)
        with st.container(horizontal=True):
            if st.button("确认字段与修正",key="confirm_fields",type="primary",icon=":material/check:"):
                try:
                    ws.confirm_plan(proposal_plan(draft),owner)
                    message("user","确认当前字段理解和修正方案。")
                    message("assistant","修正版已生成，请检查预览和变更，再确认是否进入分析。")
                    st.rerun()
                except Exception as exc:fail(exc)
            if st.button("标记错误",key="flag_fields",icon=":material/flag:"):
                message("assistant","已标记待修正。请在下方说明字段、行号、当前值和正确值；我会提出新方案，等待你确认。")
                st.rerun()
            if st.button("重新理解字段",key="retry_understanding",disabled=not configured()):
                st.session_state.needs_understanding=True;st.rerun()

def review_card(ws,owner):
    with st.chat_message("assistant"):
        st.subheader("检查这版数据，然后决定是否批准")
        st.dataframe(display_frame(ws.candidate).head(30),hide_index=True,height=280,
                     alt="当前修正版前30条记录，批准仅绑定本版本")
        st.caption(f"输入 {ws.report['input_rows']}条 → 保留 {ws.report['output_rows']}条 · 隔离 {ws.report['excluded_rows']}条 · 版本 {ws.content_hash[:10]}")
        with st.expander("修正清单与质量报告"):
            st.json(ws.report)
            if not ws.excluded.empty:st.dataframe(ws.excluded,hide_index=True,alt="根据确认规则隔离的记录")
        with st.container(horizontal=True):
            if st.button("确认数据，进入分析",key="approve_data",type="primary",icon=":material/verified:"):
                try:
                    ws.approve(ws.artifact_id,ws.file_hash,owner,accepted=True)
                    message("user","复核通过，批准当前版本进入分析。")
                    st.rerun()
                except Exception as exc:fail(exc)
            if st.button("标记错误，退回修改",key="reject_data",icon=":material/edit:"):
                ws.reject(owner);st.session_state.draft_revision+=1
                message("assistant","已退回修改。请在下方说明需要调整的内容。")
                st.rerun()

def dashboard_link():
    if "dashboard_page" in st.session_state:st.page_link(st.session_state.dashboard_page,label="进入分析看板",icon=":material/dashboard:")

def analysis_card(ws,owner):
    with st.chat_message("assistant"):
        caps=capabilities(ws.approved_frame(owner))
        if ws.dashboard_plan:
            st.subheader("看板已就绪");st.caption(ws.plan_source)
            st.markdown(ws.dashboard_plan.description or "看板依据已批准数据生成，可继续对话调整。")
            dashboard_link()
            st.download_button("下载看板 HTML",snapshot(ws,owner),"risklens_dashboard.html","text/html",key="chat_html")
        else:
            st.subheader("数据已确认，是否生成分析看板？")
            st.markdown("我会先整体设计指标、图形、说明与排版，再生成看板。你也可以先在下方补充分析目标。")
            st.caption("当前目标："+(st.session_state.goal or "根据这份数据生成适用指标、分群图和数据限制说明。"))
        with st.expander("可分析的字段、指标和条件"):
            st.write("原字段可继续做通用分析；业务指标仅在对应口径与字段成立时计算。")
            st.json(caps)
        with st.container(horizontal=True):
            if st.button("重新设计看板" if ws.dashboard_plan else "确认生成看板",key="generate_dashboard",type="primary",icon=":material/auto_awesome:"):
                try:
                    with st.spinner("正在设计指标、说明与排版，并生成看板…"):
                        build_analysis(ws,owner,st.session_state.goal or "生成适用的看板并说明限制。",st.session_state.selected_skill,use_model=configured())
                    message("assistant","分析看板已生成。可从左侧“分析看板”或对话入口打开，也可下载 HTML。")
                    st.rerun()
                except Exception as exc:fail(exc)
            if st.button("重新核对数据",key="reopen_corrections"):
                ws.reject(owner);st.session_state.draft_revision+=1
                message("assistant","已返回字段确认，旧批准与看板已失效。")
                st.rerun()

def handle_prompt(text):
    ws,owner=current();message("user",text)
    if ws is None or ws.stage in ["DATA_APPROVED","DASHBOARD_READY"]:st.session_state.goal=text
    if ws is None:
        message("assistant","已记下你的需求。请添加文件，或点击输入栏下方的“使用体验数据”。");return
    if ws.stage in ["CORRECTIONS_PENDING","REVIEW_PENDING"]:
        if not configured():
            message("assistant","对话修正需要模型连接。当前可展开“手动调整字段、单位与缺失处理”修改，原表仍然保留。");return
        try:
            with st.spinner("正在理解说明并更新修正建议…"):
                draft=advise_fields(ws.raw,st.session_state.field_draft,text,requester())
            if ws.stage=="REVIEW_PENDING":ws.reject(owner)
            st.session_state.field_draft=draft;st.session_state.draft_revision+=1
            message("assistant",draft["summary"]+"\n\n请确认更新后的方案，确认前不会应用修正。")
        except Exception as exc:message("assistant","建议更新未完成（"+type(exc).__name__+"），保留上一版方案与数据。请核对说明后重试。")
    elif ws.stage=="DATA_APPROVED":message("assistant","已更新分析目标。请点击“确认生成看板”，我会先整体设计后生成。")
    else:
        if st.session_state.chat_attempts>=20:
            message("assistant","本会话已达到20轮分析问答上限。");return
        try:
            from .chat import run_chat
            st.session_state.chat_attempts+=1
            with st.spinner("正在分析…"):result=run_chat(ws,owner,text)
            message("assistant",result["text"],traces=result["traces"])
        except Exception as exc:message("assistant","本轮分析未完成（"+type(exc).__name__+"），已保留当前看板。")

def composer():
    if "pending_prompt" in st.session_state:st.session_state.prompt_draft=st.session_state.pop("pending_prompt")
    with st.container(border=True,key="task_composer"):
        text=st.text_area("告诉 RiskLens 你想做什么",key="prompt_draft",max_chars=2000,height=110,persist_state="session",
            placeholder="描述分析目标，或告诉我字段理解、数据修正中哪里需要调整…",label_visibility="collapsed")
        with st.container(horizontal=True,vertical_alignment="bottom"):
            with st.popover("添加文件",icon=":material/attach_file:"):
                upload=st.file_uploader("添加 CSV / xlsx",type=["csv","xlsx"],key=f"upload_{st.session_state.upload_revision}")
                encoding=st.selectbox("CSV 编码",["utf-8-sig","gb18030"],key="upload_encoding")
                sheet=None
                if upload and upload.name.lower().endswith(".xlsx"):
                    try:sheet=st.selectbox("工作表",sheets(upload.getvalue()))
                    except Exception as exc:fail(exc)
                if upload:
                    try:
                        source=digest(upload.getvalue()+str(sheet).encode()+encoding.encode())
                        if source!=st.session_state.loaded_upload:
                            raw=read_upload(upload.getvalue(),upload.name,encoding,sheet)
                            load_dataset(raw,upload.name,source);st.rerun()
                    except Exception as exc:fail(exc)
                st.caption("单文件≤10MB、50,000行、100列。请上传脱敏数据。")
            if st.button("优化提示词",key="optimize_prompt",icon=":material/auto_fix_high:",disabled=not text.strip()):
                try:
                    with st.spinner("加载中…"):
                        ws,_=current();result=optimize_prompt(text,requester(),profile(ws.raw)["columns"] if ws else [])
                    st.session_state.prompt_history.append(text);st.session_state.prompt_history=st.session_state.prompt_history[-5:]
                    st.session_state.pending_prompt=result;st.rerun()
                except Exception as exc:fail(exc)
            if st.button("撤销优化",key="undo_prompt",icon=":material/undo:",disabled=not st.session_state.prompt_history):
                st.session_state.pending_prompt=st.session_state.prompt_history.pop();st.rerun()
            if st.button("发送",key="send_prompt",type="primary",icon=":material/arrow_upward:",disabled=not text.strip()):
                handle_prompt(text);st.session_state.pending_prompt="";st.session_state.prompt_history=[];st.rerun()
    with st.container(horizontal=True):
        if st.button("使用体验数据",key="load_demo",icon=":material/experiment:"):
            raw=demo_frame();st.session_state.upload_revision+=1
            load_dataset(raw,"贷后风控体验数据（合成）.csv",digest(raw.to_csv(index=False).encode()),demo=True);st.rerun()
        if st.button("清除本次数据",key="clear_data",icon=":material/delete:",disabled=st.session_state.workspace is None):reset();st.rerun()
        st.caption("体验数据为合成样例 · 数据修正与批准由你确认")

def quick_work():
    st.caption("从常用工作开始")
    items=[("risk_overview","风险概览",":material/monitoring:","逾期表现、趋势与分群"),
           ("migration_review","迁移复核",":material/swap_horiz:","固定客群的状态变化"),
           ("profile_summary","客群画像",":material/donut_small:","客群分布与原字段分析")]
    for col,(skill,title,icon,desc) in zip(st.columns(3),items):
        with col.container(border=True):
            st.markdown(icon+" **"+title+"**");st.caption(desc)
            if st.button("选择"+title,key="skill_"+skill,width="stretch",type="primary" if st.session_state.selected_skill==skill else "secondary"):
                st.session_state.selected_skill=skill;st.session_state.goal="围绕"+title+"设计适用于当前数据的分析看板。";st.rerun()

def workspace_page():
    init();understand_pending();ws,owner=current()
    with st.container(horizontal_alignment="center"):
        with st.container(width=1050):
            with st.container(horizontal_alignment="right"):st.caption(":material/contrast: 浅色 / 深色：右上角 ⋮ → Light / Dark")
            if ws is None and not st.session_state.chat_display:
                st.space(40)
                with st.container(horizontal_alignment="center"):st.image(str(ASSETS/"risklens-mark.svg"),width=104,alt="账单、钱币与风险盾牌构成的 RiskLens 标志")
                st.title("今天，想从数据中发现什么？",text_alignment="center")
                st.caption("上传一份表格，与 RiskLens 一起理解数据、核对口径，生成分析看板。",text_alignment="center");st.space(20)
            else:
                st.title("数据分析对话")
                if ws:
                    st.caption(st.session_state.file_name+" · "+STAGES[ws.stage])
                    if st.session_state.get("is_demo"):st.badge("合成体验数据",icon=":material/experiment:",color="blue")
            render_history()
            if ws:
                if ws.stage=="CORRECTIONS_PENDING":correction_card(ws,owner)
                elif ws.stage=="REVIEW_PENDING":review_card(ws,owner)
                else:analysis_card(ws,owner)
            composer();quick_work()

def render_result(r,chart,key):
    if chart=="kpi":
        value=(r["rows"][-1] if r["rows"] else {}).get("value")
        formatted="未定义" if value is None else (f"{value:.1%}" if r["metric"] in RATES else f"{value:,.2f}".rstrip("0").rstrip("."))
        st.metric(r["metric_name"],formatted)
    elif chart=="table":st.dataframe(pd.DataFrame(r["rows"]),hide_index=True,alt=r["metric_name"]+"的计算结果")
    else:
        fig=figure(r,chart)
        if fig:
            st.plotly_chart(fig,key=key,width="stretch",alt=r["metric_name"]+"，依据已批准数据计算",
                config={"toImageButtonOptions":{"format":"png","filename":"risklens_"+r['result_id']},"displaylogo":False})
            st.caption("图表右上角相机按钮可下载 PNG 图片。")
    with st.expander("结果与计算依据"):
        st.dataframe(pd.DataFrame(r["rows"]),hide_index=True,alt=r["metric_name"]+"的结果、分母及覆盖情况");st.caption(r["note"])
        for warning in r["warnings"]:st.warning(warning)
        st.json({k:r[k] for k in ["result_id","params","unit","data_version"]})

def dashboard_page():
    init();st.title("分析看板");ws,owner=current()
    if ws is None:st.info("请先在对话工作台添加数据并确认。");return
    try:ws.approved_frame(owner)
    except ValueError as exc:st.info(str(exc));return
    if not ws.dashboard_plan:st.info("请先在对话工作台确认生成看板。");return
    st.subheader(ws.dashboard_plan.title);st.caption(f"已批准版本 {ws.content_hash[:10]} · {ws.plan_source}")
    if ws.dashboard_plan.description:st.markdown(ws.dashboard_plan.description)
    with st.container(horizontal=True):
        if st.button("撤销上次布局",key="undo_layout",disabled=not ws.layout_history,icon=":material/undo:"):
            try:undo_layout(ws,owner);st.rerun()
            except Exception as exc:fail(exc)
        st.download_button("下载看板 HTML",snapshot(ws,owner),"risklens_dashboard.html","text/html",key="dashboard_html")
        st.page_link(st.session_state.home_page,label="返回对话调整",icon=":material/chat:")
    slots=[];position=0
    while position<len(ws.cards):
        if ws.cards[position]["card"]["span"]==6 and position+1<len(ws.cards) and ws.cards[position+1]["card"]["span"]==6:
            slots.extend(st.columns(2));position+=2
        elif ws.cards[position]["card"]["span"]==6:
            slots.append(st.columns(2)[0]);position+=1
        else:slots.append(st.container());position+=1
    for i,item in enumerate(ws.cards):
        card=item["card"]
        with slots[i],st.container(border=True):
            st.markdown("#### "+item["result"]["metric_name"])
            with st.container(horizontal=True):
                pinned=st.checkbox("固定",value=card["id"] in ws.pinned,key=f"pin_{card['id']}_{ws.layout_revision}")
                if pinned:ws.pinned.add(card["id"])
                else:ws.pinned.discard(card["id"])
                action=st.menu_button("更多",["上移","下移","移除"],key="tools_"+card["id"],icon=":material/more_horiz:")
                if action:
                    try:
                        p=ws.dashboard_plan.model_copy(deep=True)
                        if action=="移除":
                            if len(p.cards)<=1:raise ValueError("至少保留一张图卡")
                            p.cards.pop(i)
                        else:
                            target=i+(-1 if action=="上移" else 1)
                            if target<0 or target>=len(p.cards):raise ValueError("已经位于边界")
                            p.cards[i],p.cards[target]=p.cards[target],p.cards[i]
                        publish_layout(ws,p,owner)
                        if action=="移除":ws.pinned.discard(card["id"])
                        st.rerun()
                    except Exception as exc:fail(exc)
                choices=["kpi","bar","line","table","heatmap"]
                chart=st.selectbox("图型",choices,index=choices.index(card["chart_type"]),key=f"chart_{card['id']}_{ws.layout_revision}",
                    format_func=lambda x:{"kpi":"指标卡","bar":"柱状图","line":"折线图","table":"表格","heatmap":"热力图"}[x])
                if chart!=card["chart_type"]:
                    try:
                        p=ws.dashboard_plan.model_copy(deep=True);p.cards[i].chart_type=chart;publish_layout(ws,p,owner);st.rerun()
                    except Exception as exc:fail(exc)
            if card.get("explanation"):st.caption(card["explanation"])
            render_result(item["result"],card["chart_type"],"card_"+card["id"])
    st.subheader("继续与分析助手对话");render_history();composer();knowledge_panel()

def knowledge_panel():
    with st.expander("指标口径检索"):
        question=st.text_input("查询口径",key="knowledge_question")
        if st.button("检索口径",key="search_definition"):
            try:
                from .knowledge import answer
                with st.spinner("正在检索…"):result=answer(question,requester() if configured() else None)
                st.markdown(result["answer"]);st.caption("来源："+", ".join(result["sources"]))
            except Exception as exc:fail(exc)

def data_page():
    st.title("数据工作台");ws,_=current()
    if ws is None:st.info("请在对话工作台添加文件或使用体验数据。");return
    st.caption("此处查看完整数据；确认、复核与修正在对话中完成。")
    st.dataframe(ws.raw,hide_index=True,alt="本会话上传的完整原表，只读")
    if ws.candidate is not None:
        st.subheader("当前修正版")
        st.dataframe(display_frame(ws.candidate),hide_index=True,alt="应用已确认修正的完整表格")
    st.page_link(st.session_state.home_page,label="返回对话确认",icon=":material/chat:")

def files_page():
    init();st.title("文件与证据");ws,owner=current()
    if ws is None:st.info("尚未添加数据。");return
    ws._owner(owner);st.caption(st.session_state.file_name+" · "+STAGES[ws.stage])
    if ws.report:
        with st.expander("字段修正与质量报告",expanded=True):st.json(ws.report)
    if ws.receipt:st.caption("批准版本："+ws.receipt.content_hash[:12]+" · "+ws.receipt.approved_at)
    if ws.dashboard_plan:
        st.subheader("看板 HTML")
        st.download_button("下载看板 HTML",snapshot(ws,owner),"risklens_dashboard.html","text/html",key="evidence_html")
        with st.expander("预览离线看板"):
            st.iframe(snapshot(ws,owner).decode("utf-8"),height=700,alt="可离线保存的分析看板 HTML 预览")
    with st.expander("运行轨迹与技术状态"):
        st.caption(f"v{__version__} · {ws.engine} · 当前任务模型请求 {ws.model_calls}")
        st.dataframe(pd.DataFrame(ws.events),hide_index=True,alt="当前任务的处理阶段与模型调用元数据")
