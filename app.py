"""RiskLens conversation workbench."""
import streamlit as st
from risklens import __version__
from risklens.ui import brand_mark, init, reset, ASSETS, STAGES, conversation_title
st.set_page_config(page_icon=str(ASSETS/"risklens-mark.svg"),layout="wide")
from risklens.usage_view import begin, sidebar, developer_access
from risklens.consent import require_consent, review_terms, start_lookup, lookup_pending, save_cookie
home=st.Page("ui_pages/home.py",title="对话工作台",icon=":material/chat:",default=True,help="选中字段后可直接提取年份、增删列或计算比值。核对修正后字段并确认，再生成五页贷后风控看板。")
work=st.Page("ui_pages/workbench.py",title="数据工作台",icon=":material/table_chart:",url_path="workbench",help="查看原表及修正版。")
board=st.Page("ui_pages/dashboard.py",title="分析看板",icon=":material/dashboard:",url_path="dashboard",help="切换五个贷后风控专题，预览看板并保存 HTML。")
report=st.Page("ui_pages/report.py",title="分析报告",icon=":material/description:",url_path="report",help="查看并下载本会话已生成的报告，内容与对话工作台同步。")
files=st.Page("ui_pages/files.py",title="文件与证据",icon=":material/folder:",url_path="artifacts",help="查看修正报告、批准记录及运行轨迹。")
st.session_state.home_page=home;st.session_state.dashboard_page=board
st.session_state.data_page=work
page=st.navigation([home,work,board,report,files],position="hidden")
if st.query_params.get("timing") == "1":
    st.html(ASSETS / "startup-timing.html", unsafe_allow_javascript=True)
st.html(ASSETS / "conversation.css")
st.html(ASSETS / "table-menu.html", unsafe_allow_javascript=True)
init()
identified = begin()
if identified:
    start_lookup()
# Only expose the empty landing page before verification. Never render history,
# accept files, dispatch prompts or run a protected page in this branch.
preview = (not st.session_state.get("consent_check") and not st.session_state.get("terms_declined")
           and st.session_state.workspace is None and not st.session_state.chat_display
           and not st.session_state.get("task_skill") and not st.session_state.get("queued_prompt"))
# A completed lookup can open the verified page immediately on this run.
job = st.session_state.get("visitor_job")
if preview and job and job[1].done():
    preview = False
if preview:
    from risklens.ui import workspace_page
    with st.sidebar, st.container(key="workspace_nav", gap="xsmall"):
        with st.container(key="nav_brand", horizontal=True, vertical_alignment="center"):
            brand_mark()
            st.markdown("**RiskLens**  \n贷后风控专家")
        with st.container(key="session_nav"):
            st.caption("对话工作台")
        with st.container(key="nav_footer"):
            st.html('<section class="rl-quota" role="status"><b>今日体验额度</b><small>更新中…</small></section>')
    workspace_page(pending=True)
if not identified or lookup_pending():
    st.stop()
require_consent(preview=preview)

@st.dialog("开始新对话")
def new_conversation():
    st.write("开始后将清空当前会话的数据、看板、对话和 Skill 结果。请先下载需要保留的文件。")
    if st.button("开始新对话", type="primary", key="confirm_new_conversation"):
        # A late result must not cross the boundary into the new conversation.
        active_turn = st.session_state.pop("turn_event", None)
        if active_turn is not None:
            active_turn.set()
        st.session_state.pop("queued_prompt", None)
        reset()
        st.switch_page(home)

with st.sidebar:
    with st.container(key="workspace_nav", gap="xsmall"):
        with st.container(key="nav_brand", horizontal=True, vertical_alignment="center", gap="xsmall"):
            brand_mark()
            with st.container(width=120, gap=None):
                st.markdown("**RiskLens**", width="content")
                st.caption("贷后风控专家")
        if st.button("新对话", key="new_conversation", icon=":material/edit_square:", width="stretch",
                     disabled=not (st.session_state.workspace or st.session_state.chat_display or st.session_state.get("task_skill") or st.session_state.get("knowledge_turns"))):
            new_conversation()
        with st.container(key="primary_nav", gap="xxsmall"):
            st.page_link(home, width="stretch")
            st.page_link(board, width="stretch")
            st.page_link(report, width="stretch")
        with st.container(gap="xxsmall"):
            st.caption("工作资料")
            for item in (work, files):
                st.page_link(item, width="stretch")
        with st.container(key="session_nav", gap="xxsmall"):
            st.caption("进行中的对话")
            ws = st.session_state.workspace
            if ws is not None or st.session_state.chat_display:
                title = conversation_title()
                st.page_link(home, label=title, icon=":material/chat_bubble_outline:", help=title, width="stretch")
                st.caption(STAGES[ws.stage] if ws else "对话中")
            else:
                st.caption("暂无对话")
        with st.container(key="nav_footer", gap="xsmall"):
            sidebar()
            with st.container(key="nav_signature", horizontal=True, vertical_alignment="center", gap="xxsmall"):
                with st.container(gap=None, key="nav_legal"):
                    with st.container(horizontal=True, gap="xxsmall", vertical_alignment="center"):
                        st.caption("仅分析本会话数据", width="content")
                        if st.button("免责声明", type="tertiary", key="terms_open"):
                            review_terms()
                    st.caption(f"v{__version__} · Powered by Geowqr")
                developer_access()
page.run()
save_cookie()
