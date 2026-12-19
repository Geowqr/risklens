"""Dashboard-independent, explicit review gates for report and scorecard tasks."""
import streamlit as st


def detect_skill(*args, **kwargs):
    from .router import detect_skill as detect
    return detect(*args, **kwargs)


NAMES = {"report": "生成贷后风控分析报告", "card": "生成贷后评分卡（C卡）", "chart":"统计绘图"}


def clear_tasks(keep_selection=False):
    st.session_state.pop("report_open", None)
    for key in list(st.session_state):
        if key.startswith("skill_option_"):
            st.session_state.pop(key, None)
    for key in ("skill_outputs", "skill_review", "skill_result", "last_result", "active_options"):
        st.session_state.pop(key, None)
    if not keep_selection:
        st.session_state.pop("task_skill", None)


def choose(skill):
    st.session_state.pop("report_open", None)
    st.session_state.skill_menu_revision = st.session_state.get("skill_menu_revision", 0) + 1
    st.session_state.task_skill = skill
    st.session_state.pop("active_options", None)
    st.session_state.pop("skill_review", None)
    st.session_state.pop("skill_result", None)


def skill_menu():
    with st.popover("Skill", icon=":material/auto_awesome_motion:",
                    key=f"skills_{st.session_state.get('skill_menu_revision', 0)}"):
        with st.container(key="skill_choices", gap=None):
            for key, label in NAMES.items():
                icon = {"report":":material/description:", "card":":material/score:", "chart":":material/bubble_chart:"}[key]
                st.button(label, key="pick_" + key, icon=icon, width="stretch", type="tertiary",
                          on_click=choose, args=(key,))


def downloads(result):
    with st.container(horizontal=True, gap="xsmall"):
        for name, content in result["files"].items():
            st.download_button(name, content, name, key="get_" + name, on_click="ignore",
                               icon=":material/download:")


def saved_files(ws, owner):
    if not ws.receipt:
        return
    results = st.session_state.get("skill_outputs", {})
    if results:
        ws.approved_frame(owner)
        for item in results.values():
            if item["artifact"] == ws.artifact_id:
                st.markdown("**" + item["title"] + "**")
                st.caption(item["scope"])
                downloads(item)


def setting(name):
    return dict(key="skill_option_" + name, persist_state="session")


def report_advice(ws, owner):
    """Read only the current report's chapter list, never a previous dataset's output."""
    from .skill_report import CHAPTERS
    active = st.session_state.get("task_skill") == "report"
    output = st.session_state.get("skill_outputs", {}).get("report")
    available = ws is not None and ws.receipt and output and output["artifact"] == ws.artifact_id
    if available:
        ws.approved_frame(owner)
        included = {title for title, _, _ in output["sections"]}
        intro = f"可以。上次生成的贷后报告已有 {len(included)} 个章节。"
    else:
        included = set()
        intro = "可以。当前数据还没有生成贷后报告。"
    topics = [
        (4, "账龄迁移", "对比 M1 转 M2 和 M1 恢复正常的比例，列出期初可配对合同数"),
        (8, "风险贡献", "按渠道或地区对照合同数、DPD30+ 账户占比和风险贡献，区分规模大与逾期率高"),
        (7, "放款批次", "在相同账龄下比较不同放款批次的逾期表现"),
        (6, "催收与回收", "结合分案与回收数据复盘催收表现"),
        (3, "资产质量", "按月对照账户和本金两种口径的逾期趋势"),
    ]
    missing = [item for item in topics if CHAPTERS[item[0]-1] not in included]
    if missing:
        intro += "建议优先补充以下内容，具体取决于可用字段。"
    else:
        intro += "迁移、风险贡献和批次分析都已选入。可以把分析周期延长到近半年，并在有相应字段时增加渠道、地区等维度，重点对照以下内容。"
    lines = [f"- **第 {n:02d} 章 · {title}**　{detail}。" for n, title, detail in (missing or topics)[:3]]
    if active and ws is not None and st.session_state.get("skill_result") == ("report", ws.artifact_id):
        action = "点击「调整配置」"
    elif active:
        action = "在当前报告配置中"
    else:
        action = "打开「Skill → 生成贷后风控分析报告」"
    if ws is None or not ws.receipt:
        action += "，先添加数据并完成复核" if ws is None else "，先完成数据复核"
    return (intro + "\n\n" + "\n".join(lines) + "\n\n" + action
            + "，选择分析周期、维度和报告章节，再点「检查选项」和「确认生成报告」。本次仅提供建议，未改动文件。")


def report_options(df):
    from .skill_report import CHAPTERS, STAGES
    from .portfolio import DIMENSIONS
    months = sorted(df.month.dropna().unique())
    a, b, c = st.columns(3)
    kind = a.selectbox("报告类型", ["月度报告", "季度报告", "专项分析", "自定义"], **setting("kind"))
    use = b.selectbox("报告用途", ["业务复盘", "管理层汇报", "风险监测"], **setting("purpose"))
    fmt = c.selectbox("输出格式", ["Word + HTML", "HTML", "PDF（浏览器打印）"], **setting("fmt"))
    a, b = st.columns(2)
    end = a.selectbox("截至月份", months, **setting("end"), index=len(months)-1)
    quarterly = kind == "季度报告"
    span = b.selectbox("分析周期", ["近三个月"] if quarterly else
                       ["最近一个月", "近三个月", "近半年", "全部月份", "自定义"], **setting("span"), index=0 if quarterly else 1)
    start = st.selectbox("起始月份（自定义周期）", months, **setting("start")) if span == "自定义" else months[0]
    stages = st.multiselect("月末观察客群", STAGES, **setting("stages"), placeholder="全部资产（按截至月筛选，保留入选合同历史）")
    dims = [k for k in DIMENSIONS if k in df and df[k].notna().any()]
    chosen = st.multiselect("分析维度", dims, **setting("dimensions"), default=dims, format_func=DIMENSIONS.get)
    chapters = st.multiselect("报告章节", CHAPTERS, **setting("chapters"), default=CHAPTERS)
    st.caption("第 04 章覆盖 M0 至 M6+ 分布、滚动率和恢复正常率。季度报告按截至月向前取三个自然月。")
    return dict(kind=kind, use=use, fmt=fmt, end=end, span=span, start=start, stages=stages,
                dimensions=chosen, chapters=chapters)


def card_options(df):
    from .scorecard import TARGETS, GROUPS, METHODS, EXTRAS
    a, b = st.columns(2)
    group = a.selectbox("建模客群", GROUPS, **setting("group"))
    target = b.selectbox("预测目标", TARGETS, **setting("target"))
    a, b = st.columns(2)
    lookback = a.selectbox("特征观察窗口（月）", [1, 3, 6, 12], **setting("lookback"), index=1)
    horizon = b.selectbox("表现窗口（月）", [1] if target == "欠款回收" else [1, 2, 3], **setting("horizon"))
    a, b = st.columns(2)
    bins = a.selectbox("分箱方式", METHODS, **setting("bins"))
    direction = b.selectbox("评分方向", ["高分低风险", "高分高风险"], **setting("direction"))
    extras = st.multiselect("附加文件", EXTRAS, **setting("extras"), default=EXTRAS[:2],
                            help="默认生成规则与评估 Excel。合同月评分明细包含合同号，可按需勾选。")
    st.caption("基础模型为 WOE + 逻辑回归。恢复正常按表现窗口末 DPD = 0 判断，恶化指期末阶段加深。欠款回收要求对应期初欠款的实收字段。")
    return dict(group=group, target=target, lookback=lookback, horizon=horizon,
                bins=bins, direction=direction, extras=extras)


def skill_heading(skill, starting):
    description = ("上传并核对数据后，可以先选图型，也可以让模型根据指标推荐。" if skill == "chart" else
                   "核对合同月度快照后，选择分析周期、客群和报告章节。" if skill == "report" else
                   "核对合同月度快照后，选择客群、预测目标和评分参数。")
    subtitle = f'<span>{description}</span>' if starting else ""
    with st.container(key="skill_heading", horizontal=True, wrap=False, gap="small", vertical_alignment="center"):
        st.html(f'<div class="skill-identity"><div class="skill-symbol skill-{skill}" aria-hidden="true"></div>'
                f'<div><h2>{NAMES[skill]}</h2>{subtitle}</div></div>')
        st.button("退出技能", key="exit_skill", on_click=choose, args=(None,), type="tertiary",
                  icon=":material/close:")


def skill_start():
    from .ui import upload_controls, use_demo
    with st.container(key="skill_start", horizontal=True, vertical_alignment="center", gap="small"):
        with st.popover("上传数据", icon=":material/upload:", type="primary", key="skill_upload"):
            upload_controls(in_skill=True)
        use_demo()
        st.html('<span class="skill-formats">CSV / XLSX · 单文件 ≤ 48 MB</span>')


def floating_report(ws, owner):
    opened = st.session_state.get("report_open", False)
    with st.container(key="skill_panel", gap=None):
        with st.container(key="report_bar", horizontal=True, wrap=False,
                          vertical_alignment="center", gap="xsmall"):
            st.html('<div class="skill-identity"><div class="skill-symbol skill-report" aria-hidden="true"></div>'
                    '<h2>生成贷后风控分析报告</h2></div>')
            st.button("收起" if opened else "展开", key="toggle_report", type="tertiary",
                      icon=":material/keyboard_arrow_down:" if opened else ":material/keyboard_arrow_up:",
                      on_click=st.session_state.update, args=({"report_open": not opened},))
        if opened:
            with st.container(key="report_scroll", gap="small"):
                st.button("退出技能", key="exit_skill", on_click=choose, args=(None,),
                          type="tertiary", icon=":material/close:")
                try:
                    task_body(ws, owner, "report")
                except ValueError as exc:
                    st.warning(str(exc))


def task_panel(ws, owner, dock):
    skill = st.session_state.get("task_skill")
    if not skill:
        return False
    if (skill == "report" and ws and ws.receipt
            and st.session_state.get("skill_result") == ("report", ws.artifact_id)
            and st.session_state.get("skill_outputs", {}).get("report", {}).get("artifact") == ws.artifact_id):
        with dock:
            floating_report(ws, owner)
        return True
    with st.container(key="skill_panel", gap="small"):
        skill_heading(skill, ws is None)
        if ws is None:
            skill_start()
        elif ws.stage in ("CORRECTIONS_PENDING", "REVIEW_PENDING"):
            st.caption("请先核对字段并批准数据，再选择生成选项。")
        else:
            try:
                if skill == "chart":
                    from .chart_view import panel
                    panel(ws, owner)
                else:
                    task_body(ws, owner, skill)
            except ValueError as exc:
                st.warning(str(exc))
    return True


def show_sections(output, *, standalone=False):
    for title, body, table in output["sections"]:
        key = "R" + title[:2]
        edited = output.get("edited_ids", [])
        label = title + (" · 已修改" if key in edited else "")
        with st.expander(label, expanded=standalone or (key == edited[0] if edited else title.startswith("01"))):
            note = output.get("comments", {}).get(key)
            if note:
                st.text(body.rsplit("\n\n解读\n",1)[0])
                st.markdown("**解读**")
                st.text(note)
            else:
                st.text(body)
            plot = output.get("plots", {}).get(title)
            if isinstance(plot, dict):
                from .chart_view import draw
                draw(plot, "report_plot_"+key)
            elif plot:
                plot_title, unit, data = plot
                st.text(plot_title)
                st.echarts_chart({
                    "dataset": {"source": data},
                    "grid": {"left": 8, "right": 85, "top": 10, "bottom": 30, "containLabel": True},
                    "xAxis": {"type": "value", "axisLabel": {"formatter": "{value}" + unit}},
                    "yAxis": {"type": "category", "inverse": True,
                              "axisLabel": {"width": 155, "overflow": "truncate", "interval": 0}},
                    "tooltip": {"trigger": "axis", "renderMode": "richText"},
                    "series": [{"type": "bar", "encode": {"x": "数值", "y": "类别"},
                                "barMaxWidth": 20, "itemStyle": {"borderRadius": 4},
                                "label": {"show": True, "position": "right", "formatter": "{@[1]}" + unit}}],
                }, height=max(175, 44*len(data)+65), alt=f"{plot_title}，共 {len(data)} 项，详细数值见下表")
            if table is not None:
                st.dataframe(table, hide_index=True, height="auto", width="stretch", alt=title + "汇总数据")


def task_body(ws, owner, skill):
    df = ws.approved_frame(owner)
    if not {"account_id", "month"} <= set(df) or df.empty or not df.month.notna().any():
        st.warning("缺少合同号或有效观察月份，请退出 Skill 并重新核对字段。")
        return
    if df.duplicated(["account_id", "month"]).any() or df[["account_id", "month"]].isna().any().any():
        raise ValueError("合同号和观察月必须完整，且同一合同每月只能有一条快照。")
    token = (skill, ws.artifact_id)
    if st.session_state.get("skill_result") == token:
        output = st.session_state.skill_outputs[skill]
        st.caption(output["scope"])
        if output.get("notice"):
            st.warning(output["notice"])
        if output.get("print_pdf"):
            st.caption("下载并打开 HTML，点击右上角「打印 / 保存 PDF」，在打印窗口选「另存为 PDF」。")
        downloads(output)
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.button("调整配置", key="task_again", on_click=choose, args=(skill,))
            if skill == "report" and "previous_comments" in output:
                if st.button("撤销上次修改", key="undo_report_edit", icon=":material/undo:"):
                    from .report_edit import rebuild
                    previous = {**output, "features":output.get("previous_features", {})}
                    if "previous_charts" in previous:
                        previous["chart_specs"], previous["last_chart"] = previous.pop("previous_charts")
                    restored = rebuild(previous, output["previous_comments"])
                    restored.pop("previous_features", None)
                    restored.pop("previous_comments")
                    restored.pop("edited_ids", None)
                    st.session_state.skill_outputs["report"] = restored
                    st.rerun()
        if skill == "report":
            st.caption("可在主对话中改写解读、补充公式或添加统计图。图表同步到 HTML 和打印版，Word 保留文字与表格。")
        show_sections(output)
        return
    if skill == "report":
        from . import skill_report as engine
    else:
        from . import scorecard as engine
    review = st.session_state.get("skill_review")
    st.caption(f"已批准数据 · {len(df):,} 条快照 · {df.month.min()} 至 {df.month.max()} · 使用本次配置，独立于看板筛选")
    with st.container(key="task_" + skill):
        options = report_options(df) if skill == "report" else card_options(df)
        st.session_state.active_options = (token, options)
        submitted = st.button("检查选项", type="primary", key="check_task", icon=":material/checklist:")
    if review and review[1] != options:
        st.session_state.pop("skill_review", None)
        review = None
    if submitted:
        st.session_state.pop("skill_review", None)
        scope = engine.check(df, options)
        review = (token, options, scope)
        st.session_state.skill_review = review
    if review and review[0] == token:
        _, approved, scope = review
        st.markdown("**待确认的生成方案**")
        st.text(scope)
        st.caption("修改选项后需重新检查。生成过程在本地完成。")
        if st.button("确认生成报告" if skill == "report" else "确认训练并生成评分卡",
                     key="run_task", type="primary", icon=":material/play_arrow:"):
            with st.spinner("正在生成" + NAMES[skill][2:] + "…"):
                output = engine.generate(df, approved, scope)
            output.update(artifact=ws.artifact_id, scope=scope, title=NAMES[skill][2:])
            st.session_state.setdefault("skill_outputs", {})[skill] = output
            st.session_state.skill_result = token
            st.session_state.last_result = skill
            st.session_state.pop("skill_review", None)
            st.rerun()

def active_config(session, ws):
    """The options rendered above the composer in this run, bound to the current artifact."""
    if not ws or not ws.receipt:
        return None
    skill = session.get("task_skill")
    token = (skill, ws.artifact_id)
    if not skill or session.get("skill_result") == token:
        return None
    current = session.get("active_options")
    if not current or current[0] != token:
        return None
    opts = dict(current[1])
    info = {"task":skill, "status":"配置中，未检查", "options":opts}
    if skill == "report":
        info["chapter_count"] = len(opts["chapters"])
        if opts["span"] != "自定义":
            opts.pop("start", None)
    review = session.get("skill_review")
    if review and review[:2] == current:
        info.update(status="已检查，等待用户点击确认，尚未生成", scope=review[2])
    return info
