"""Session-local previews and clarification controls for column changes."""

from typing import Any
import streamlit as st
from .advisor import proposal_plan
from .data import correct
from .transforms import propose, request_kind


def preview(ws, draft):
    frame, report, _ = correct(ws.raw, proposal_plan(draft))
    labels = frame.attrs["column_labels"]
    sample = frame.head(0)[list(labels)].rename(columns=labels)
    changes = report["changes"][-len(draft["transforms"]):]
    return sample, changes, len(frame)


def save(ws, owner, draft, result=None):
    if ws.stage == "REVIEW_PENDING":
        ws.reject(owner)
    st.session_state.field_draft = draft
    st.session_state.draft_revision += 1
    st.session_state.selected_field_sources = []
    st.session_state.selected_derived = []
    st.session_state.column_preview = (st.session_state.draft_revision, result)


def change(ws, owner, text, selected, *, pending=None, answer=""):
    from .ui import configured, requester, message
    if not pending and not request_kind(text):
        return False
    draft = st.session_state.field_draft
    names = list(ws.raw.columns)
    for step in draft.get("transforms", []):
        if step["op"] == "drop":
            names.remove(step["sources"][0])
        else:
            names.append(step["name"])
    try:
        steps = propose(text, names, selected, requester() if configured() else None, answer, pending)
        if steps is None:
            if pending:
                raise ValueError("请提供具体的计算方式和字段名称")
            return False
        if isinstance(steps, dict):
            save(ws, owner, {**draft, "pending_change":steps})
            message("assistant", "还需要你决定一项内容，请在输入框上方回答。")
            return True
        candidate = {**draft, "transforms":[*draft.get("transforms", []), *steps],
                     "undo_sizes":[*draft.get("undo_sizes", []), len(steps)]}
        candidate.pop("pending_change", None)
        result = preview(ws, candidate)
        save(ws, owner, candidate, result)
        changes = []
        for step in steps:
            changes.append("移除「"+step["sources"][0]+"」" if step["op"] == "drop"
                           else "新增「"+step["name"]+"」")
        message("assistant", "已生成预览，"+"、".join(changes)+
                f"。修正后共 {len(result[0].columns)} 个字段，请核对后确认。", conversation=True)
    except ValueError as exc:
        message("assistant", f"未应用这次变更。{str(exc)[:180]}")
    except Exception as exc:
        message("assistant", f"生成预览失败（{type(exc).__name__}），已保留上次草稿。")
    return True


def show_preview(ws, owner, draft):
    rev = st.session_state.draft_revision
    cached_rev, result = st.session_state.get("column_preview", (None, None))
    if cached_rev != rev or result is None:
        result = preview(ws, draft)
        st.session_state.column_preview = (rev, result)
    sample, changes, count = result
    st.caption(f"修正后 {count:,} 条记录 · {len(sample.columns)} 个字段 · 原文件保持只读")
    added = {s["name"] for s in draft["transforms"] if s["op"] != "drop"}
    st.markdown("**修正后字段预览**")
    with st.container(horizontal=True, gap="xsmall", key="corrected_headers"):
        for number, col in enumerate(sample.columns, 1):
            new = col in added
            st.badge(f"{number} · {col}" + (" · 新增" if new else ""),
                     color="violet" if new else "gray")
    for item in changes:
        if item["处理"] == "drop":
            st.text(f"已从草稿移除「{item['原字段']}」")
        else:
            zero = f" · 分母为零 {item['分母为零']:,} 条" if "分母为零" in item else ""
            if item["标准字段"] in sample:
                st.text(f"新增「{item['标准字段']}」 · 来源「{item['原字段']}」 · 结果为空 {item['结果为空']:,} 条{zero}")
    if st.button("撤销上次字段变更", key="undo_columns"):
        sizes = draft["undo_sizes"]
        save(ws, owner, {**draft, "transforms":draft["transforms"][:-sizes[-1]], "undo_sizes":sizes[:-1]})
        st.rerun()
    return list(sample.columns)



def auto_answer(ws, owner, draft, pending):
    from .ui import message
    from .transforms import title
    refs = pending["selected"]
    answer = None
    if pending["ask"] == "sources" and len(refs) == 2 and "哪一列作分母" in pending["question"]:
        answer = " ÷ ".join(refs)
    elif pending["ask"] == "name":
        taken = set(ws.raw.columns) | {s.get("name") for s in draft.get("transforms",[])}
        base = title(pending["op"], refs) or "新增字段"
        answer = next(base+str(i) for i in range(2, 205) if base+str(i) not in taken)
    elif pending["ask"] == "sources" and pending.get("op") in ("year","month","day") and not refs:
        from .transforms import date_part
        dates = []
        for col in ws.raw.columns:
            try:
                date_part(ws.raw[col],pending["op"])
                dates.append(col)
            except ValueError:
                continue
        if len(dates) == 1:
            answer = dates[0]
    elif pending["ask"] == "formula" and not refs:
        answer = "空列"
    if answer:
        message("assistant", "已跳过提问，按以下默认方式预览："+answer)
        change(ws, owner, pending["text"], refs, pending=pending, answer=answer)
    else:
        updated = dict(draft)
        updated.pop("pending_change")
        save(ws, owner, updated)
        message("assistant", "已跳过。现有信息无法唯一确定操作范围，保留上次方案，未增删字段。")


def clarification(ws, owner, draft):
    from .ui import message, handle_prompt, configured
    pending = draft.get("pending_change")
    questions = [pending["question"]] if pending else draft.get("questions", [])
    if not questions:
        return False
    rev = st.session_state.draft_revision
    state: dict[str, Any] = st.session_state.get("clarification_pages", {})
    if state.get("rev") != rev:
        state = {"rev":rev, "index":0, "answers":[""]*len(questions)}
        st.session_state.clarification_pages = state
    i = int(state["index"])
    answers: list[str | None] = list(state["answers"])
    state["answers"] = answers
    question = questions[i]
    with st.container(key="field_question", gap="xxsmall"):
        st.caption(f"需要你确认　{i+1} / {len(questions)}")
        st.text(question)
    choice = None
    if pending and "哪一列作分母" in question and len(pending["selected"]) == 2:
        a, b = pending["selected"]
        with st.container(horizontal=True, gap="small"):
            for j, expression in enumerate((f"{a} ÷ {b}", f"{b} ÷ {a}")):
                if st.button(expression, key=f"ratio_choice_{rev}_{j}"):
                    choice = expression
    with st.form(f"clarify_{rev}_{i}", border=False):
        key = f"field_answer_{rev}" if len(questions)==1 else f"field_answer_{rev}_{i}"
        value = st.text_input("你的回答", value=answers[i] or "", key=key, max_chars=1500,
                              placeholder="输入回答，或跳过交给 Agent 处理", label_visibility="collapsed")
        with st.container(horizontal=True, gap="xsmall"):
            submit = st.form_submit_button("提交回答" if i+1 == len(questions) else "下一题", type="primary")
            back = len(questions)>1 and st.form_submit_button("上一题", disabled=i==0)
            skip = st.form_submit_button("跳过，交给 Agent")
            cancel = pending and st.form_submit_button("取消变更")
    if cancel:
        updated = dict(draft)
        updated.pop("pending_change")
        save(ws, owner, updated)
        st.rerun()
    if back:
        answers[i] = value.strip()
        state["index"] -= 1
        st.rerun()
    if not (submit or skip or choice):
        return True
    if not (skip or choice or value.strip()):
        st.caption("请输入回答，或选择跳过。")
        return True
    answers[i] = None if skip else choice or value.strip()
    if pending:
        from .usage_view import new_task
        new_task(followup=True)
        if skip:
            auto_answer(ws, owner, draft, pending)
        else:
            message("user", question+"\n\n"+answers[i])
            change(ws, owner, pending["text"], pending["selected"], pending=pending, answer=answers[i])
    elif i+1 < len(questions):
        state["index"] += 1
    elif not any(answers) or not configured():
        save(ws, owner, {**draft,"questions":[]})
        message("assistant", "已按现有字段匹配保留草稿，未指定的业务含义和缺失值保持原状，请核对预览。")
    else:
        replies = [q+"\n"+(a or "跳过，依据画像判断，无法确定就保留原值。") for q,a in zip(questions,answers)]
        handle_prompt(draft.get("request_text","")+"\n"+"\n".join(replies),
                      selected_sources=draft.get("request_sources",[]), correction=True, answering=True)
    st.rerun()
    return True
