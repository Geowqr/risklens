"""Conversation-first UI; data and proposals are private session state."""
from base64 import b64encode
import secrets
from threading import Event
from .turn import checkpoint, running_turn
import re
import html
from pathlib import Path
import streamlit as st
from . import __version__

ASSETS=Path(__file__).resolve().parents[1]/"assets"
STAGES={"CORRECTIONS_PENDING":"待确认字段与修正","REVIEW_PENDING":"待复核修正版","DATA_APPROVED":"数据已批准","DASHBOARD_READY":"看板已生成"}

def brand_mark(size=42):
    mark = b64encode((ASSETS / "risklens-mark.svg").read_bytes()).decode("ascii")
    st.html(f'<div class="rl-mark" role="img" aria-label="RiskLens" '
            f'style="width:{size}px;height:{size}px;mask-image:url(data:image/svg+xml;base64,{mark})"></div>',
            width=size)


def init():
    defaults={"workspace":None,"upload_revision":0,"chat_display":[],
              "prompt_draft":"","prompt_history":[],"draft_revision":0,"selected_skill":"risk_overview",
              "goal":"","loaded_upload":"","file_name":"","needs_understanding":False}
    if "owner" not in st.session_state:st.session_state.owner=secrets.token_urlsafe(24)
    for k,v in defaults.items():
        if k not in st.session_state:st.session_state[k]=v

def current():
    init();return st.session_state.workspace,st.session_state.owner

def reset():
    from .skill_view import clear_tasks
    clear_tasks()
    st.session_state.pop("semantic_offer", None)
    st.session_state.pop("memory_session", None)
    st.session_state.pop("memory_offer", None)
    st.session_state.workspace=None;st.session_state.chat_display=[]
    st.session_state.loaded_upload="";st.session_state.file_name=""
    st.session_state.upload_revision+=1;st.session_state.draft_revision+=1
    st.session_state.needs_understanding=False;st.session_state.goal=""
    st.session_state.prompt_history=[];st.session_state.pending_prompt=""
    st.session_state.selected_field_sources=[]
    st.session_state.pop("knowledge_turns",None)
    st.session_state.pop("knowledge_answer",None)
    st.session_state.pop("panel_interpretations",None)
    st.session_state.pop("filter_dialog", None)
    for k in ["field_draft","is_demo","column_preview","selected_derived","clarification_pages"]:st.session_state.pop(k,None)

def fail(exc):
    st.error(str(exc) if isinstance(exc,ValueError) else "操作未完成，请检查配置或文件。错误类型："+type(exc).__name__)

def configured():
    from provider import settings
    return bool(settings()["MODEL_API_KEY"])

def requester():
    from .service import json_gateway
    ws,owner=current()
    if ws is not None:return json_gateway(ws)
    from provider import request_json
    return lambda system,payload,prompt_version="ui-v1":request_json(system,payload,prompt_version,session_id=owner)

def message(role,text,**extra):
    checkpoint()
    from .agent_loop import UNREADABLE_REPLY, unreadable
    if role == "assistant" and unreadable(text):
        text = UNREADABLE_REPLY
    if not extra.get("memory_command") and st.session_state.get("meter", {}).get("admin"):
        extra["developer_only"] = True
    item = {"id":secrets.token_hex(8),"role":role,"text":text,**extra}
    st.session_state.chat_display.append(item)
    from .console import message as record
    record(st.session_state.get("meter"), item, st.session_state.chat_display[0]["id"])

def display_frame(frame):
    from collections import Counter
    labels=frame.attrs.get("column_labels",{})
    names=[labels.get(c,c) for c in frame]
    counts=Counter(names)
    return frame.rename(columns={c:(labels.get(c,c) if counts[labels.get(c,c)]==1 else str(labels.get(c,c))+" · "+c) for c in frame})

def load_dataset(raw,name,source,demo=False):
    from .advisor import initial_draft
    from .workflow import Workspace
    from .skill_view import clear_tasks
    clear_tasks(keep_selection=True)
    st.session_state.pop("panel_interpretations", None)
    st.session_state.pop("knowledge_turns", None)
    st.session_state.pop("knowledge_answer", None)
    st.session_state.pop("filter_dialog", None)
    if st.session_state.workspace is not None:
        st.session_state.chat_display = []
    st.session_state.workspace=Workspace(raw,st.session_state.owner,source)
    st.session_state.pop("column_preview", None)
    st.session_state.selected_derived=[]
    st.session_state.loaded_upload=source;st.session_state.file_name=name
    st.session_state.selected_field_sources=[]
    st.session_state.field_draft=initial_draft(raw);st.session_state.draft_revision+=1
    st.session_state.is_demo=demo;st.session_state.needs_understanding=True
    message("user",("使用合成体验数据：" if demo else "上传文件：")+name)

def understand_pending():
    from .advisor import advise_fields
    if not st.session_state.needs_understanding:return
    st.session_state.needs_understanding=False
    ws,_=current()
    if ws is None:return
    if st.session_state.is_demo:
        message("assistant","本地规则体验已载入 54,600 条合成合同月快照。请核对字段，也可以直接问“报表日期是什么格式？”")
        return
    if st.session_state.get("task_skill"):
        message("assistant","已使用本地字段字典预匹配。请核对数据，随后可确认生成选项。")
        return
    if not configured():
        message("assistant","已在本地预匹配字段。可以直接问我字段格式、空值数或业务定义。对话修正需连接模型。")
        return
    try:
        with st.spinner("正在理解表格字段…"):
            draft=advise_fields(ws.raw,st.session_state.field_draft,"首次理解所有字段，提出分析方向和需确认的问题。",requester())
        st.session_state.field_draft=draft;st.session_state.draft_revision+=1
        message("assistant",draft["summary"])
    except Exception as exc:
        message("assistant","模型字段理解未完成（"+type(exc).__name__+"）。已保留原表和规则候选，可以重试或手动调整。")

def conversation_title():
    if st.session_state.file_name:
        return st.session_state.file_name
    for item in st.session_state.chat_display:
        if item["role"] == "user":
            return " ".join(item["text"].split())[:64]
    return "数据分析对话"


def _rate_chart(trend, metric):
    """Show up to twelve consecutive observations without filling gaps."""
    import pandas as pd
    recent = trend.tail(12)
    months = pd.PeriodIndex(recent["观察月"], freq="M")
    rates = recent[metric]
    if len(rates) < 2 or rates.isna().any() or any(b != a + 1 for a, b in zip(months, months[1:])):
        return ""
    peak = rates.max() or 1
    bars = "".join(
        f'<i style="height:{rate / peak:.2%}" title="{month} · {rate:.2%}"></i>'
        for month, rate in zip(months, rates)
    )
    return (f'<span class="bar-trend" role="img" aria-label="{months[0]} 至 {months[-1]} 账户占比趋势">'
            + bars + '</span>')


def status_summary(ws, dashboard=False, *, activity=None):
    """Use only the current dashboard aggregates, including the applied filters."""
    report = ws.portfolio if ws is not None else None
    parts = []
    if activity is not None:
        parts.append(activity)
    elif report is not None:
        if report.period:
            parts.append(f'<span class="bar-period">观察月 {html.escape(str(report.period))}</span>')
        metric = "DPD30+账户占比"
        value = next((p.data.iat[0, 0] for p in report.pages[0]
                      if p.kind == "kpi" and p.title == metric), None)
        trend = next((p.data for p in report.pages[0]
                      if p.kind == "line" and metric in p.data), None)
        import pandas as pd
        if pd.notna(value):
            chart = _rate_chart(trend, metric) if trend is not None else ""
            parts.append(f'<span class="bar-metric">{chart}DPD30+ 账户占比 <b>{value:.2%}</b></span>')
    if ws is None:
        label = "待生成看板" if dashboard else "贷后风控助手"
    elif report is not None and not any(report.pages):
        label = "暂无可展示数据"
    elif dashboard and report is not None:
        label = "已筛选" if any(ws.filters.values()) else "全部数据"
    else:
        label = STAGES[ws.stage]
    steps = ""
    if ws is not None and report is None:
        stage = list(STAGES).index(ws.stage)
        steps = '<span class="bar-steps" aria-hidden="true">' + "".join(
            '<i class="filled"></i>' if i <= stage else '<i></i>' for i in range(len(STAGES))
        ) + '</span>'
    parts.append(f'<span class="bar-state">{steps}{html.escape(label)}</span>')
    return '<div class="bar-summary">' + "".join(parts) + '</div>'


def render_review(review):
    if not review:
        return
    label = "已通过" if review["passed"] else "未通过" if not review.get("error") else "未完成"
    with st.expander("AI 审核记录 · "+label):
        st.caption(review["reason"] + (" · 自动修订 1 次" if review["revised"] else " · 未修订"))
        for index, result in enumerate(review["rounds"]):
            st.text(("复审" if index else "初审")+f" {result['score']:g} / 100")
            st.text(result["summary"])
            for reason in result["failures"]:
                st.caption(reason)
        if review.get("error"):
            st.text(review["error"])


def render_history():
    from .agent_loop import UNREADABLE_REPLY, unreadable
    for i,item in enumerate(st.session_state.chat_display):
        role = "user" if item["role"] == "user" else "assistant"
        avatar = ":material/person:" if role == "user" else str(ASSETS / "risklens-mark.svg")
        with st.container(key=f"chat_row_{role}_{i}", gap="xxsmall"):
            with st.chat_message(role, avatar=avatar):
                if item.get("local_extension"):
                    st.text(item["text"])
                elif role == "user":
                    st.text(item["text"])
                    if st.session_state.get("meter",{}).get("owner_email"):
                        from .rsi_view import mark
                        mark(item)
                else:
                    st.markdown(UNREADABLE_REPLY if unreadable(item["text"]) else item["text"])
                    if item.get("plan_rows"):
                        from .plan_view import show_plan
                        show_plan(item["plan_rows"])
                    render_review(item.get("review"))
                    for j,t in enumerate(item.get("traces",[])):
                        if t["tool"] == "search_knowledge" and "error" not in t["result"]:
                            st.caption("search_knowledge · " + t["result"].get("status","已完成"))
                            continue
                        if "rows" in t.get("result",{}):render_result(t["result"],t.get("args",{}).get("chart_type","bar"),f"chat_{i}_{j}")
                        status = "未完成" if "error" in t["result"] else "已完成"
                        if t["tool"] == "create_chart" and "error" in t["result"]:
                            recovered = any(a["tool"] == "create_chart" and "receipt" in a["result"]
                                            for a in item["traces"][j+1:])
                            status = "本次尝试失败，后续已成功" if recovered else "绘图失败"
                        with st.expander("工具依据 · "+t["tool"]+" · "+status):
                            st.json(t)
                    if item.get("knowledge_context"):
                        from .knowledge_view import render_knowledge
                        refs = re.findall(r"\[知识:([^\]]+)\]",item["text"])
                        render_knowledge(item["knowledge_context"], refs)

def field_correction_form(ws, selected):
    # Keep the table's following captions at stable Streamlit positions on deselection.
    extra = st.session_state.get("selected_derived", [])
    if not selected and not extra:
        return
    names = [str(ws.raw.columns[int(source[1:])]) for source in selected] + extra
    st.html('<div class="selected-fields" translate="no"><strong>已选中待纠错字段</strong>'
            '<span class="notranslate">' + html.escape("、".join(names)) + '</span></div>')
    with st.form("field_correction_" + str(st.session_state.draft_revision)):
        note = st.text_area(
            "说明这些字段哪里有误、应该如何修正",
            placeholder="例如，从放款年月提取年份，或新增一列计算逾期合计 ÷ 本金未收。",
            key="field_correction_note_" + str(st.session_state.draft_revision), max_chars=2000,
        )
        submit = st.form_submit_button("提交选中字段纠错", icon=":material/edit_note:", type="primary")
    if submit:
        if not note.strip():
            st.caption("请填写修正要求后再提交。")
        else:
            handle_prompt(note, selected_sources=selected, correction=True)
            st.rerun()
    st.caption("也可继续在底部对话框补充说明，当前选中字段会随消息一起提交。")


def correction_card(ws, owner, actions):
    import pandas as pd
    from .advisor import initial_draft, proposal_plan
    from .transform_view import show_preview, clarification
    if "field_draft" not in st.session_state:st.session_state.field_draft=initial_draft(ws.raw)
    draft=st.session_state.field_draft
    with st.expander("字段理解与修正建议", icon=":material/table_view:", expanded=True):
        names = list(ws.raw.columns)
        if draft.get("transforms"):
            try:
                names = show_preview(ws, owner, draft)
            except ValueError as exc:
                st.error(str(exc))
                if st.button("撤销字段变更"):
                    draft.update(transforms=[], undo_sizes=[])
                    st.session_state.draft_revision += 1
                    st.rerun()
                return
        else:
            st.caption(f"{len(ws.raw):,} 条记录 · {len(names)} 个字段 · 原文件保持只读")
        fields = {ws.raw.columns[int(f["source"][1:])]:f for f in draft["fields"]}
        derived = {s["name"]:s for s in draft.get("transforms",[]) if s["op"] != "drop"}
        display = []
        for name in names:
            if name in derived:
                step = derived[name]
                from .transforms import description
                display.append({"修正后字段":name,"理解与分析用途":description(step),"候选业务字段":"新增字段"})
            else:
                f = fields[name]
                display.append({"修正后字段":name,"理解与分析用途":f["meaning"],
                                "候选业务字段":f["target"] or "通用分析"})
        st.caption("勾选字段或框选单元格，在下方说明如何修正。再次勾选可取消选择。")
        selection = st.dataframe(
            pd.DataFrame(display), hide_index=True, height=min(420, 40 + len(display) * 35),
            key="field_selection_" + str(st.session_state.draft_revision),
            on_select="rerun", selection_mode=["multi-row", "multi-cell"],
            alt="完整字段及其解释，可选择有误字段或框选单元格提交纠错",
        )
        indices = set(selection.selection.rows)
        indices.update(row for row, column in selection.selection.cells)
        selected = [fields[n]["source"] for i,n in enumerate(names) if i in indices and n not in derived]
        st.session_state.selected_derived = [n for i,n in enumerate(names) if i in indices and n in derived]
        st.session_state.selected_field_sources = selected
        with st.container(key="field_correction_slot", gap="small"):
            field_correction_form(ws, selected)
        if ws.raw.attrs.get("omitted_columns"):
            st.caption(f"已按业务数据字典排除 {ws.raw.attrs['omitted_columns']} 个源字段。")
        if "报表日期" in names:
            st.caption("报表日期按自然月末取快照；其他日期将计入隔离记录。")
        if draft.get("cell_edits"):
            st.markdown("**待应用的单元格修正**")
            st.dataframe(pd.DataFrame(draft["cell_edits"]),hide_index=True,alt="待用户确认的单元格变更")
        st.caption("哪里理解有误，可以在下方告诉我。额外字段仍可分析分布、缺失与数值统计。")
    with actions:
        if clarification(ws, owner, draft):
            return
        st.markdown("**请确认字段与修正方案**", text_alignment="center")
        with st.container(horizontal=True, horizontal_alignment="center", gap="xsmall"):
            if st.button("确认字段与修正",key="confirm_fields",type="primary",icon=":material/check:"):
                try:
                    ws.confirm_plan(proposal_plan(draft),owner)
                    message("user","确认当前字段理解和修正方案。")
                    message("assistant","修正版已生成，请检查预览和变更，再确认是否进入分析。")
                    st.rerun()
                except Exception as exc:fail(exc)
            with st.popover("调整字段", icon=":material/tune:"):
                with st.container(width=680):
                    st.markdown("**手动调整字段、单位与缺失处理**")
                    edit_field_draft(ws, draft)
            with st.popover("更多", icon=":material/more_horiz:"):
                if st.button("重新理解字段",key="retry_understanding",disabled=not configured()):
                    st.session_state.needs_understanding=True;st.rerun()


def edit_field_draft(ws, draft):
    import pandas as pd
    from .advisor import proposal_plan
    from .data import FIELDS
    rev=str(st.session_state.draft_revision)
    rows=[{"source":f["source"],"原字段":str(ws.raw.columns[int(f['source'][1:])]),
           "target":f["target"] or "保留原字段",**{k:f[k] for k in ["kind","scale","missing","fill_value"]}} for f in draft["fields"]]
    with st.form("manual_"+rev):
        edited=st.data_editor(pd.DataFrame(rows),hide_index=True,num_rows="fixed",disabled=["source","原字段"],key="mapping_"+rev,
            alt="手动调整字段类型、业务匹配、单位与缺失处理",
            column_config={"source":None,"target":st.column_config.SelectboxColumn("业务匹配（可选）",options=["保留原字段"]+list(FIELDS)),
            "kind":st.column_config.SelectboxColumn("类型",options=["auto","numeric","category","date","identifier","text"]),
            "scale":st.column_config.SelectboxColumn("金额倍率",options=[1,10000]),
            "missing":st.column_config.SelectboxColumn("缺失处理",options=["keep","unknown","exclude","fill"]),
            "fill_value":st.column_config.TextColumn("有依据的补值")})
        date=st.text_input("观察日期（可选；业务分析无月份字段时填写）",value=draft.get("snapshot",""))
        currency=st.text_input("业务金额币种",value=draft.get("currency","CNY"),max_chars=12)
        if st.form_submit_button("更新修正建议"):
            fields=[]
            for old,(_,row) in zip(draft["fields"],edited.iterrows()):
                fields.append({**old,**{k:row[k] for k in ["kind","missing","fill_value"]},
                    "target":"" if row["target"]=="保留原字段" else row["target"],"scale":int(row["scale"])})
            candidate={**draft,"fields":fields,"snapshot":date,"currency":currency}
            try:
                proposal_plan(candidate);st.session_state.field_draft=candidate;st.session_state.draft_revision+=1;st.rerun()
            except Exception as exc:fail(exc)


def review_card(ws, owner, actions):
    with st.expander("修正版预览", icon=":material/table_view:", expanded=True):
        st.dataframe(display_frame(ws.candidate).head(30),hide_index=True,height=280,
                     alt="当前修正版前30条记录，批准仅绑定本版本")
        st.caption(f"输入 {ws.report['input_rows']}条 → 保留 {ws.report['output_rows']}条 · 隔离 {ws.report['excluded_rows']}条 · 版本 {ws.content_hash[:10]}")
        with st.expander("修正清单与质量报告"):
            st.json(ws.report)
            if not ws.excluded.empty:st.dataframe(ws.excluded,hide_index=True,alt="根据确认规则隔离的记录")
    with actions:
        st.markdown("**请复核修正版，决定是否进入分析**")
        with st.container(horizontal=True, gap="xsmall"):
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

def analysis_card(ws, owner, actions, update):
    from .service import build_portfolio
    from .exports import snapshot
    with actions:
        if ws.portfolio is not None:
            st.subheader("看板已就绪");st.caption(ws.plan_source)

            dashboard_link()
            st.download_button("下载看板 HTML",snapshot(ws,owner),"risklens_dashboard.html","text/html",key="chat_html")
        else:
            st.markdown("**数据已批准，是否生成分析看板？**")
            st.caption("资产质量总览、客群与渠道、逾期迁移、催收与回收、放款批次")
        with st.container(horizontal=True):
            if st.button("重新生成看板" if ws.portfolio is not None else "确认生成看板",key="generate_dashboard",type="primary",icon=":material/auto_awesome:"):
                try:
                    update("chart", "正在计算看板")
                    with st.spinner("正在计算五页看板…"):
                        build_portfolio(ws,owner)
                        st.session_state.last_result = "dashboard"
                    message("assistant","分析看板已生成。可从左侧“分析看板”或对话入口打开，也可下载 HTML。")
                    st.rerun()
                except Exception as exc:
                    update("error", "看板生成失败")
                    fail(exc)
            if st.button("重新核对数据",key="reopen_corrections"):
                ws.reject(owner);st.session_state.draft_revision+=1
                from .skill_view import clear_tasks
                clear_tasks()
                message("assistant","已返回字段确认，旧批准与看板已失效。")
                st.rerun()

def prepare_memory_offer(user, note):
    from .semantic_memory import propose
    from .usage import QuotaError
    from .usage_view import new_task
    if not user["ledger"].url:
        return "当前未连接语义记忆数据库，仍可保存固定偏好。"
    try:
        draft, result = propose(user, note, before_call=new_task)
    except QuotaError as error:
        return str(error) + " 未保存记忆。"
    except Exception:
        return "语义记忆提取未完成，未保存。可稍后重试或使用固定偏好。"
    if draft:
        st.session_state.semantic_offer = (user["visitor"], draft)
    return result


def semantic_offer(pending):
    from .semantic_memory import save
    user = st.session_state.get("meter") or {}
    offer = st.session_state.get("semantic_offer")
    if pending or not offer or not user.get("google") or user["visitor"] != offer[0]:
        return
    st.write(offer[1])
    st.caption("确认后保存文字和向量，回答相关问题时可能提供给模型。请勿保存个人信息或业务数据。")
    with st.container(horizontal=True):
        yes = st.button("确认记忆", key="note_yes")
        no = st.button("暂不保存", key="note_no")
    if yes or no:
        if yes:
            try:
                save(user, offer[1])
            except Exception:
                st.warning("未能保存，请检查记忆授权、20 条上限和语义服务。")
                return
            message("assistant", "已保存这条分析习惯，可在记忆管理中删除。", memory_command=True)
        else:
            message("assistant", "未保存这条分析习惯。", memory_command=True)
        st.session_state.pop("semantic_offer", None)
        st.rerun()


def memory_offer(pending):
    from .memory import suggest
    from .usage import QuotaError
    offer = st.session_state.get("memory_offer")
    user = st.session_state.get("meter") or {}
    if not offer or not user.get("google") or offer[0] != user["visitor"] or pending:
        return
    _, value, session = offer
    st.caption(f"你在 3 个不同对话中都提到了「{value}」。要保存为分析偏好吗？")
    with st.container(horizontal=True, gap="small"):
        accept = st.button("记住此偏好", key="memory_accept")
        decline = st.button("暂不需要", key="memory_decline")
    if accept or decline:
        try:
            valid = suggest(user, value, session, decision=accept)
        except QuotaError:
            st.warning("暂时无法核验记忆授权，未保存偏好。")
            return
        st.session_state.pop("memory_offer", None)
        if valid and accept:
            message("assistant", f"已记住「{value}」。可在侧栏「记忆管理」调整。", memory_command=True)
        elif not valid:
            st.toast("建议已失效，未修改偏好。")
        st.rerun()


def handle_prompt(text, selected_sources=None, *, correction=False, answering=False, review_status=None, progress=None):
    from .advisor import advise_fields
    from .memory import command, recall
    if not correction and not answering:
        if text.startswith(("/skill ","/workflow ","/skills")):
            from .research import invoke
            output = invoke(text)
            if output is not None:
                message("user",text,local_extension=True)
                message("assistant",output,local_extension=True)
                return
        st.session_state.pop("memory_offer", None)
        st.session_state.pop("semantic_offer", None)
        result = command(text, st.session_state.get("meter"), on_candidate=prepare_memory_offer)
        if result is not None:
            message("assistant", result, memory_command=True)
            return
    from .conversation import answer_lookup, filter_proposal, quick_metric
    from .router import protected_action, route
    from .runtime import event
    from .skill_view import choose, report_advice

    ws, owner = current()
    stage = ws.stage if ws else "EMPTY"
    if selected_sources is None and stage == "CORRECTIONS_PENDING":
        selected_sources = st.session_state.get("selected_field_sources", [])
    selected_sources = selected_sources or []
    last = st.session_state.chat_display[-1] if st.session_state.chat_display else {}
    previous = next((m["text"] for m in reversed(st.session_state.chat_display)
                     if m["role"] == "user" and not m["text"].startswith(("上传文件：", "使用合成体验数据："))), "")
    context = ""
    names = []
    if ws is not None and stage in ("CORRECTIONS_PENDING","REVIEW_PENDING"):
        names = [str(ws.raw.columns[int(source[1:])]) for source in selected_sources]
        if stage == "CORRECTIONS_PENDING":
            names += st.session_state.get("selected_derived", [])
    if names:
        context = "选中字段：" + "、".join(names) + "\n\n"
    history = [{"role":m["role"],"content":m["text"]} for m in st.session_state.chat_display[-14:]
               if m.get("conversation")]
    message("user", context + text, conversation=True)
    from .scope import REFUSAL, unrelated
    from .usage_view import new_task
    if not answering and unrelated(text, ws.raw.columns if ws is not None else (), previous):
        message("assistant", REFUSAL)
        return
    if not answering and not correction:
        from .memory import habit, suggest
        from .usage import QuotaError
        user = st.session_state.get("meter") or {}
        if user.get("google") and (value := habit(text)):
            session = st.session_state.setdefault("memory_session", secrets.token_hex(16))
            try:
                if suggest(user, value, session):
                    st.session_state.memory_offer = (user["visitor"], value, session)
            except QuotaError:
                pass  # Optional suggestions must never block analysis.
    new_task(answering)
    if ws and stage in ("DATA_APPROVED","DASHBOARD_READY") and st.session_state.get("task_skill") == "chart":
        from .chart_view import respond
        respond(ws, owner, text, progress=progress)
        return
    if ws is not None and stage in ("CORRECTIONS_PENDING","REVIEW_PENDING") and not answering:
        from .transform_view import change
        if change(ws, owner, text, names):
            return
    online = configured()
    diagnostics = {}
    report = st.session_state.get("skill_outputs", {}).get("report")
    from .report_additions import requested
    from .chart_tools import chart_turn
    if answering:
        intent, via, plan = "FIELD_CORRECTION", "clarification", None
    elif (not correction and ws and report and report.get("artifact") == ws.artifact_id
          and st.session_state.get("task_skill") == "report"
          and st.session_state.get("skill_result") == ("report", ws.artifact_id)
          and (requested(text) or chart_turn(text, report))):
        intent, via, plan = "OPEN_CHAT", "local", None
    else:
        plan, via = route(text, stage=stage, columns=ws.raw.columns if ws else (),
                      online=online,
                      selected=selected_sources, correction=correction, previous=previous,
                      report_active=st.session_state.get("task_skill") == "report",
                      diagnostics=diagnostics)
        intent = plan.intent
    if ws:
        event(ws, "route", status="error" if via == "fallback" else "ok",
              intent=intent, router=via, need_rag=None if online or plan is None else plan.need_rag, **diagnostics)
    agent_reply = None
    if intent == "OPEN_CHAT":
        from .main_chat import converse
        from .router import EDIT, QUESTION
        from .skill_view import active_config
        focus = st.session_state.get("task_skill") or st.session_state.get("last_result")
        card = st.session_state.get("skill_outputs", {}).get("card")
        try:
            preview = bool(ws and focus == "report" and
                           st.session_state.get("skill_result") == ("report", ws.artifact_id))
            agent_reply, workflow = converse(
                ws, owner, text, history=history, routing_rules=st.session_state.get("meter",{}).get("active"), preferences=recall(st.session_state.get("meter"), text),
                draft=st.session_state.get("field_draft"),
                selected=selected_sources, report=report, card=card, focus=focus, report_preview=preview,
                config=active_config(st.session_state, ws), entry="correction" if correction else "main",
                review_status=review_status, progress=progress)
            checkpoint()
            updated = agent_reply.pop("updated_report", None)
            if updated is not None:
                if not preview or st.session_state.skill_outputs.get("report") is not report:
                    raise ValueError("预览已切换")
                st.session_state.skill_outputs["report"] = updated
                if any(t["tool"]=="create_chart" for t in agent_reply["traces"]):
                    st.session_state.report_open = True
                # The preview already displays the edited text. Don't repeat the report in chat.
                agent_reply["traces"] = [t for t in agent_reply["traces"]
                                         if t["tool"] not in ("read_report","edit_report")]
        except Exception as exc:
            from .result_summary import answer, wants_summary
            from .usage import QuotaError
            if isinstance(exc,QuotaError):
                message("assistant", str(exc))
                return
            reply = "模型请求未完成（" + type(exc).__name__ + "），请稍后重试。"
            if ws and (ws.portfolio is not None or report) and wants_summary(text, True):
                reply += "以下是本地摘要。\n\n" + answer(ws, owner, text, report, st.session_state.get("task_skill"), focus)
            message("assistant", reply)
            return
        if workflow == "correction":
            # A model classification alone must never invalidate pending review.
            explicit = correction or (EDIT.search(text) and not QUESTION.search(text)
                                      and not re.search("不要|不改|不用|别改|假设|举例|无需|取消", text)
                                      and (selected_sources or any(str(c) in text for c in ws.raw.columns)))
            if explicit:
                intent = "FIELD_CORRECTION"
            else:
                agent_reply["text"] += "\n\n如需更正，请在字段核对区选中字段并提交纠错。原方案保持不变。"
        elif workflow == "filter":
            intent = "DASHBOARD_FILTER"
        elif workflow in ("card", "report"):
            if st.session_state.get("skill_review") or st.session_state.get("task_skill"):
                agent_reply["text"] += "\n\n已保留当前配置。可从 Skill 菜单切换任务。"
            else:
                choose(workflow)
        if intent == "OPEN_CHAT":
            message("assistant", conversation=True, **agent_reply)
            return

    def action_reply(detail):
        if agent_reply:
            agent_reply["text"] += "\n\n" + detail
            message("assistant", conversation=True, **agent_reply)
        else:
            message("assistant", detail)

    if intent == "RESULT_SUMMARY":
        from .result_summary import answer
        reply = answer(ws, owner, text, st.session_state.get("skill_outputs", {}).get("report"),
                       st.session_state.get("task_skill"), st.session_state.get("last_result"))
        message("assistant", reply)
        return
    if intent == "REPORT_HELP":
        message("assistant", report_advice(ws, owner))
        return
    if intent == "SKILL_TASK" and plan is not None:
        choose(plan.skill)
        return
    if intent == "GENERAL_CHAT":
        message("assistant", "你好，我是 RiskLens。可以直接问我风控指标口径，或添加表格，核对字段、分析数据、生成看板和报告。")
        return
    if intent in ("DATA_QUERY", "KNOWLEDGE_QUERY"):
        reply = answer_lookup(plan, text, ws.raw if ws else None, st.session_state.get("field_draft"),
                              selected_sources, last.get("field_sources", ()))
        message("assistant", **reply)
        return
    if intent == "CLARIFY":
        if via == "rule":
            reply = protected_action(text)
        elif diagnostics.get("route_reason") == "multi_intent":
            reply = "这句话包含多个任务。请先选择其中一项，我会保留当前数据和方案。"
        else:
            reply = "当前未连接模型，暂时只能使用本地查询、知识检索和结果摘要。请检查模型配置后再进行开放对话。"
        message("assistant", reply)
        return
    if ws is None:
        st.session_state.goal = text
        message("assistant","已记下你的需求。请打开“添加文件”，上传表格或选择“使用体验数据”。")
        return
    if intent == "FIELD_CORRECTION":
        if stage not in ("CORRECTIONS_PENDING", "REVIEW_PENDING"):
            message("assistant", "数据已批准。要修改字段，请先点击“重新核对数据”。")
            return
        if not configured():
            message("assistant","对话修正需要模型连接。你可以在字段确认卡片中打开“调整字段”，手动修改方案。");return
        try:
            draft=advise_fields(ws.raw,st.session_state.field_draft,text,requester(), selected_sources=selected_sources)
            if answering:
                draft["questions"] = []
            if ws.stage=="REVIEW_PENDING":ws.reject(owner)
            st.session_state.field_draft=draft;st.session_state.draft_revision+=1
            action_reply(draft["summary"]+"\n\n请确认更新后的方案，确认前不会应用修正。")
        except Exception as exc:action_reply("建议更新未完成（"+type(exc).__name__+"），保留上一版方案与数据。请核对说明后重试。")
        return
    if stage in ("CORRECTIONS_PENDING", "REVIEW_PENDING"):
        message("assistant", "请先完成字段确认和修正版复核，再计算指标或筛选看板。当前方案保持不变。")
        return
    if intent == "DASHBOARD_FILTER":
        if ws.portfolio is None:
            message("assistant", "请先确认生成五页看板，再设置筛选范围。")
            return
        previous_filter = st.session_state.get("filter_dialog")
        try:
            state, reply = filter_proposal(ws, owner, text, previous_filter, requester() if online else None)
            st.session_state.filter_dialog = state
            action_reply(reply + ("。请在分析看板中确认应用，或继续补充筛选条件。" if state["ready"] else ""))
        except Exception as exc:
            if previous_filter:
                previous_filter["ready"] = False
            action_reply(str(exc) if isinstance(exc, ValueError) else "筛选条件未识别，请重新描述。")
        return
    if intent != "DATA_ANALYSIS":
        return
    try:
        reply = quick_metric(ws, owner, text)
        if reply:
            message("assistant", **reply)
            return
        message("assistant", "当前未连接模型。仍可直接查数、查本地知识或查看已生成的结果。")
    except Exception as exc:
        message("assistant", "本轮计算未完成（"+type(exc).__name__+"），请核对指标、月份和可用字段。")


def use_demo():
    if st.button("使用体验数据", key="load_demo", icon=":material/experiment:"):
        from .demo_data import demo_frame
        from .data import digest
        raw = demo_frame()
        st.session_state.upload_revision += 1
        load_dataset(raw, "贷后风控体验数据（合成）.csv", digest(raw.to_csv(index=False).encode()), demo=True)
        st.rerun()


def upload_controls(*, in_skill=False):
    """Share parsing and validation between the composer and the skill starter."""
    prefix = "starter_" if in_skill else ""
    upload = st.file_uploader("添加 CSV / xlsx", type=["csv", "xlsx"],
                              key=f"{prefix}upload_{st.session_state.upload_revision}")
    encoding = st.selectbox("CSV 编码", ["utf-8-sig", "gb18030"], key=prefix + "upload_encoding")
    sheet = None
    if upload:
        from .data import sheets, digest, read_upload
    if upload and upload.name.lower().endswith(".xlsx"):
        try:
            sheet = st.selectbox("工作表", sheets(upload.getvalue()), key=prefix + "upload_sheet")
        except Exception as exc:
            fail(exc)
            return
    if upload:
        try:
            source = digest(upload.getvalue() + str(sheet).encode() + encoding.encode())
            if source != st.session_state.loaded_upload:
                raw = read_upload(upload.getvalue(), upload.name, encoding, sheet)
                load_dataset(raw, upload.name, source)
                st.rerun()
        except Exception as exc:
            fail(exc)
    st.caption("单文件 ≤48 MB、10 万行。支持 186 字段业务宽表，按数据字典筛选后最多保留 100 列。")


def stop_turn(event):
    event.set()
    if st.session_state.get("turn_event") is event:
        st.session_state.pop("turn_event")
        st.session_state.pop("queued_prompt", None)
        st.session_state.pop("chart_action", None)
        st.session_state.usage_notice = "已停止本轮生成。"


def queue_prompt():
    text = st.session_state.get("prompt_draft", "")
    if text.strip() and "queued_prompt" not in st.session_state:
        previous = st.session_state.get("turn_event")
        if previous is not None:
            previous.set()
        st.session_state.turn_event = Event()
        st.session_state.queued_prompt = text
        st.session_state.prompt_draft = ""
        st.session_state.prompt_history = []


def composer(active, update, pending=False):
    sending = st.session_state.pop("queued_prompt", None)
    if "pending_prompt" in st.session_state:
        st.session_state.prompt_draft = st.session_state.pop("pending_prompt")
    ws, owner = current()
    with st.container(border=True, key="task_composer", gap="xxsmall"):
        selected = st.session_state.get("selected_field_sources", []) if ws and ws.stage == "CORRECTIONS_PENDING" else []
        # Reserve a separate block so the prompt and toolbar never reuse the context slot.
        with st.container(key="composer_field_context", gap=None):
            extra = st.session_state.get("selected_derived", []) if ws and ws.stage == "CORRECTIONS_PENDING" else []
            if selected or extra:
                names = [str(ws.raw.columns[int(source[1:])]) for source in selected] + extra
                st.caption("正在针对这些字段提问")
                st.text("、".join(names))
        preview = bool(ws and st.session_state.get("skill_result") == ("report", ws.artifact_id))
        review_slot = st.empty()
        plan_slot = st.empty()
        text = st.text_area(
            "告诉 RiskLens 你想做什么", key="prompt_draft", max_chars=8000,
            height="content", persist_state="session", label_visibility="collapsed", disabled=bool(sending),
            placeholder=("在这里描述绘图需求或修改图表，例如：绘制账龄曲线…" if st.session_state.get("task_skill")=="chart" else
                         "可直接修改报告，例如：给每章补充解读，或精简第 02 章的解读…" if preview else
                         "继续提问，或说明需要调整的内容…" if active else "直接提问，或添加数据表进行分析。发送 /记忆 查看偏好设置。"),
        )
        with st.container(horizontal=True, vertical_alignment="center", gap="xxsmall", key="composer_tools"):
            if pending:
                st.button("添加文件", disabled=True, icon=":material/attach_file:")
                st.caption("可先输入问题，核验后即可发送")
                st.button("发送", disabled=True, type="primary", icon=":material/arrow_upward:")
                return
            with st.popover("添加文件", icon=":material/attach_file:"):
                upload_controls()
            if st.button("优化提示词",key="optimize_prompt",icon=":material/auto_fix_high:",disabled=not text.strip()):
                from .advisor import optimize_prompt
                from .data import profile
                from .scope import REFUSAL, unrelated
                if unrelated(text,ws.raw.columns if ws is not None else ()):
                    message("assistant",REFUSAL)
                    st.rerun()
                try:
                    update("think", "正在优化提示词")
                    with st.spinner("加载中…"):
                        ws,_=current();result=optimize_prompt(text,requester(),profile(ws.raw)["columns"] if ws else [])
                    st.session_state.prompt_history.append(text);st.session_state.prompt_history=st.session_state.prompt_history[-5:]
                    st.session_state.pending_prompt=result;st.rerun()
                except Exception as exc:fail(exc)
            if st.session_state.prompt_history:
                if st.button("撤销优化",key="undo_prompt",icon=":material/undo:"):
                    st.session_state.pending_prompt=st.session_state.prompt_history.pop();st.rerun()
            if "dashboard_page" in st.session_state:
                st.page_link(st.session_state.dashboard_page, label="分析看板", icon=":material/dashboard:")
            if "data_page" in st.session_state:
                st.page_link(st.session_state.data_page, label="数据表", icon=":material/table_chart:")
            if st.button("知识库", key="composer_knowledge", icon=":material/menu_book:", type="tertiary"):
                @st.dialog("风控知识库", width="large")
                def open_knowledge():
                    knowledge_panel()
                open_knowledge()
            from .skill_view import skill_menu
            skill_menu()
            if ws is not None and ws.portfolio is not None:
                from .exports import snapshot
                st.download_button("导出 HTML", snapshot(ws, owner), "RiskLens_贷后风控看板.html", "text/html",
                                   key="composer_export", icon=":material/download:", type="tertiary")
            if active:
                if ws is None and not st.session_state.get("task_skill"):
                    use_demo()
                with st.popover("更多", icon=":material/more_horiz:"):
                    if st.button("清除本次数据", key="clear_data", icon=":material/delete:"):
                        reset()
                        st.rerun()
            if sending:
                event = st.session_state.setdefault("turn_event", Event())
                st.button("停止生成", key="stop_prompt", type="primary", help="停止本轮生成",
                          on_click=stop_turn, args=(event,))
            else:
                st.button("发送", key="send_prompt", type="primary", icon=":material/arrow_upward:",
                          help="Enter 发送，Shift + Enter 换行", on_click=queue_prompt)
    if sending:
        def show_review(label):
            if label:
                update("judge", "模型审核 · " + label.removeprefix("正在"))
                review_slot.info("**Large Language Model as a Judge** · " + label + "…",
                                 icon=":material/fact_check:")
            else:
                update("load", "整理回复")
                review_slot.empty()

        def show_progress(label):
            update(*progress_activity(label))
            review_slot.info(label + "…", icon=":material/pending:")
        def update_plan(rows):
            from .plan_view import show_plan
            with plan_slot.container():
                show_plan(rows, live=True)
        setattr(show_progress, "plan_update", update_plan)
        with running_turn(event):
            handle_prompt(sending, review_status=show_review, progress=show_progress)
        if st.session_state.get("turn_event") is event:
            st.session_state.pop("turn_event")
        st.rerun()


_ACTIVITY_ICONS = {
    "idle": "M6 3h12a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4h-8l-6 4v-5a4 4 0 0 1-2-3V7a4 4 0 0 1 4-4Z M7 10.5h.2 M12 10.5h.2 M17 10.5h.2",
    "load": "M12 3a9 9 0 1 1-9 9",
    "think": "M9 17c0-4-4-4-4-9a7 7 0 0 1 14 0c0 5-4 5-4 9Z M10 21h4",
    "tool": "M7 6l-5 6 5 6 M17 6l5 6-5 6 M14 4l-4 16",
    "judge": "M12 2l8 3v6q0 7-8 11-8-4-8-11V5Z M8 11l3 3 5-5",
    "check": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M8 12l3 3 5-6",
    "chart": "M3 3v18h18 M8 16v-5 M13 16V5 M18 16V8",
    "error": "M12 3L2 21h20Z M12 10v4 M12 17v.2",
}


def progress_activity(label):
    if label.startswith("执行工具"):
        return "tool", "调用工具 · " + label.split(" · ")[-1]
    if label.startswith("工具未"):
        return "error", "工具执行失败"
    if label.startswith(("工具完成", "核")):
        return "check", label.split(" · ")[0]
    return "think", label


def agent_activity(kind, label):
    safe = html.escape(label)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           'stroke="black" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
           f'<path d="{_ACTIVITY_ICONS[kind]}"/></svg>')
    icon = b64encode(svg.encode()).decode()
    return (f'<span class="agent-activity {kind}" role="status" aria-live="polite" title="{safe}">'
            f'<i aria-hidden="true" style="mask:url(data:image/svg+xml;base64,{icon}) center/contain no-repeat"></i>'
            f'<span>{safe}</span></span>')


def workspace_page(*, pending=False):
    init()
    st.html(ASSETS / "composer.html", unsafe_allow_javascript=True)
    ws, owner = current()
    title = conversation_title() if ws is not None or st.session_state.chat_display else "对话工作台"
    slot = st.empty()

    def update(kind="idle", label="等待提问"):
        activity = agent_activity(kind, label)
        slot.html('<header class="risklens-topbar" aria-label="对话标题"><h1 title="'
                  + html.escape(title, quote=True) + '">' + html.escape(title)
                  + '</h1>' + status_summary(ws, activity=activity) + '</header>')

    if st.session_state.needs_understanding:
        update("load", "正在读取字段")
        understand_pending()
    if pending:
        update("load", "准备中")
    elif st.session_state.get("queued_prompt"):
        update("load", "正在加载对话")
    else:
        update()
    with st.bottom:
        dock = st.container(width="stretch", gap="xsmall", key="conversation_dock")
    if ws is None and not st.session_state.chat_display and not st.session_state.get("task_skill"):
        with st.container(key="home_landing", horizontal_alignment="center", vertical_alignment="center"):
            with st.container(width=1100, gap="medium"):
                with st.container(horizontal_alignment="center", gap="xsmall"):
                    brand_mark(88)
                    st.caption("可以直接提问，也可以上传表格、分析风险并生成看板。", text_alignment="center")
                with st.container(horizontal=True, horizontal_alignment="center", gap="xsmall", key="starter_tools"):
                    if pending:
                        st.button("使用体验数据", disabled=True, icon=":material/experiment:")
                    else:
                        use_demo()
                    for label, goal in (
                        ("分析逾期趋势", "请分析各月的逾期变化，并指出变化最大的月份。"),
                        ("比较渠道表现", "请比较不同渠道的资产质量，并说明各渠道的样本量。"),
                    ):
                        if st.button(label, key="starter_" + label, disabled=pending, icon=":material/north_west:"):
                            st.session_state.pending_prompt = goal
                            st.rerun()
        with dock:
            composer(update=update, active=False, pending=pending)
        return

    with st.container(horizontal_alignment="center"):
        with st.container(width="stretch", key="conversation_feed", gap="xxsmall"):
            render_history()
            semantic_offer(pending)
            memory_offer(pending)
            from .skill_view import task_panel
            running_task = task_panel(ws, owner, dock)
            if ws is not None and not (running_task and ws.stage in ("DATA_APPROVED", "DASHBOARD_READY")):
                if ws.stage == "DASHBOARD_READY":
                    analysis_card(ws, owner, st.container(border=True), update)
                else:
                    with dock:
                        with st.container(horizontal_alignment="center", key="pending_action_host", gap=None):
                            actions = st.container(key="pending_action", width=620, border=True, gap="xxsmall")
                    if ws.stage == "CORRECTIONS_PENDING":
                        correction_card(ws, owner, actions)
                    elif ws.stage == "REVIEW_PENDING":
                        review_card(ws, owner, actions)
                    else:
                        analysis_card(ws, owner, actions, update)
    with dock:
        if notice := st.session_state.pop("usage_notice",None):
            with st.container(border=True):
                st.text(notice)
        composer(update=update, active=True)


def render_result(r,chart,key):
    import pandas as pd
    from .metrics import RATES
    from .exports import figure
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

def page_heading(title):
    with st.container(key="dashboard_titlebar", horizontal=True, wrap=False, vertical_alignment="center", gap=None):
        st.title(title, anchor=False, width="content")
        return st.empty()


def dashboard_page():
    from .exports import snapshot
    ws,owner=current()
    summary = page_heading("分析看板")
    if ws is None or ws.portfolio is None:
        summary.html(status_summary(ws, dashboard=True))
        st.info("请在对话工作台添加并复核数据后生成看板。指标口径可随时检索。")
        knowledge_panel()
        return
    from .portfolio_view import render_report
    try:
        from .portfolio_view import filter_toolbar
        filter_toolbar(ws, owner)
        summary.html(status_summary(ws, dashboard=True))
        render_report(ws.portfolio, ws, owner)
        st.caption(f"观察月 {ws.portfolio.period or '—'} · 数据版本 {ws.content_hash[:12]}")
        st.download_button("下载五页看板 HTML",snapshot(ws,owner),"RiskLens_贷后风控看板.html","text/html",key="dashboard_html")
    except ValueError as exc:
        fail(exc)
    st.page_link(st.session_state.home_page,label="返回对话工作台",icon=":material/chat:")
    knowledge_panel()

def knowledge_panel():
    with st.expander("风控知识库检索"):
        from .knowledge import retrieve
        from .knowledge_catalog import CATEGORIES, catalog
        docs, version = catalog()
        st.caption("共 " + str(len(docs)) + " 条知识 · " + "、".join(CATEGORIES.values()))
        question=st.text_input("直接提问或检索项目知识",placeholder="例如：DPD30+ 本金占比的分母是什么？",key="knowledge_question")
        online = configured()
        local = st.checkbox("仅检索本地知识库", value=False, disabled=not online, key="knowledge_local")
        if st.button("提问" if online and not local else "检索知识", key="search_definition") and question.strip():
            try:
                if online and not local:
                    from .usage_view import new_task
                    new_task()
                    from .main_chat import converse
                    _, owner = current()
                    history = st.session_state.setdefault("knowledge_turns", [])
                    from .memory import recall
                    result, _ = converse(None, owner, question, history=history, entry="knowledge",
                                         preferences=recall(st.session_state.get("meter"), question))
                    history.extend([{"role":"user","content":question},{"role":"assistant","content":result["text"]}])
                    del history[:-12]
                    st.session_state.knowledge_answer = result
                else:
                    hits = retrieve(question)
                    if not hits:
                        st.info("本地知识库未命中。")
                    for doc in hits:
                        st.markdown("**"+doc["title"]+"**")
                        st.text(doc["text"])
                        st.caption(CATEGORIES[doc["category"]]+" · "+doc["version"]+" · "+doc["id"])
                        st.caption("来源："+doc["source"]+" · 知识版本 "+version)
            except Exception as exc:
                st.session_state.pop("knowledge_answer", None)
                fail(exc)
        if online and not local and st.session_state.get("knowledge_answer"):
            from .knowledge_view import render_knowledge
            previous = st.session_state.knowledge_answer
            st.markdown(previous["text"])
            render_review(previous.get("review"))
            render_knowledge(previous.get("knowledge_context"))


def data_page():
    ws,_=current()
    page_heading("数据工作台").html(status_summary(ws))
    with st.container(key="utility_surface"):
        data_content(ws)


def data_content(ws):
    if ws is None:st.info("请在对话工作台添加文件或使用体验数据。");return
    st.caption("此处查看完整数据；确认、复核与修正在对话中完成。")
    st.dataframe(ws.raw,hide_index=True,alt="本会话上传的完整原表，只读")
    if ws.candidate is not None:
        st.subheader("当前修正版")
        st.dataframe(display_frame(ws.candidate),hide_index=True,alt="应用已确认修正的完整表格")
    st.page_link(st.session_state.home_page,label="返回对话确认",icon=":material/chat:")

def files_page():
    ws,owner=current()
    page_heading("文件与证据").html(status_summary(ws))
    with st.container(key="utility_surface"):
        files_content(ws,owner)


def files_content(ws,owner):
    import pandas as pd
    from .exports import snapshot
    if ws is None:st.info("尚未添加数据。");return
    ws._owner(owner);st.caption(st.session_state.file_name+" · "+STAGES[ws.stage])
    from .skill_view import saved_files
    saved_files(ws, owner)
    if ws.report:
        with st.expander("字段修正与质量报告",expanded=True):st.json(ws.report)
    if ws.receipt:st.caption("批准版本："+ws.receipt.content_hash[:12]+" · "+ws.receipt.approved_at)
    if ws.portfolio is not None or ws.dashboard_plan:
        st.subheader("看板 HTML")
        st.download_button("下载看板 HTML",snapshot(ws,owner),"risklens_dashboard.html","text/html",key="evidence_html")
        with st.expander("预览离线看板"):
            st.iframe(snapshot(ws,owner).decode("utf-8"),height=700,alt="可离线保存的分析看板 HTML 预览")
    with st.expander("运行轨迹与技术状态"):
        st.caption(f"v{__version__} · {ws.engine} · 当前任务模型请求 {ws.model_calls}")
        turns = [e for e in ws.events if e["stage"] == "route"]
        if turns:
            from collections import Counter
            counts = Counter(e["router"] for e in turns)
            st.markdown("**对话分流**")
            st.caption(f"最近 {len(turns)} 次路由 · 规则 {counts['rule']} · 向量 {counts['vector']} · "
                       f"模型判断 {counts['model']} · 保护或回退 {counts['guard'] + counts['offline'] + counts['fallback']}")
            last = turns[-1]
            reason = {
                "multi_intent": "多项任务", "low_similarity": "相似度偏低", "close_intents": "前两类得分接近",
                "ambiguous_intent": "指代或目标不清", "ambiguous_action": "操作需要确认",
                "vector_unavailable": "向量索引不可用",
            }.get(last.get("route_reason"))
            summary = [f"最近一次 · {last['router']} → {last['intent']}"]
            if "vector_score" in last:
                summary.append(f"相似度 {last['vector_score']:.3f}，意图分差 {last['vector_margin']:.3f}")
            if reason:
                summary.append(reason)
            st.caption(" · ".join(summary))
        st.dataframe(pd.DataFrame(ws.events),hide_index=True,alt="当前任务的处理阶段与模型调用元数据")
