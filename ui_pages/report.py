"""Read the same approved report as the conversation, even after leaving the skill."""
import streamlit as st

from risklens.skill_view import downloads, show_sections
from risklens.ui import current, page_heading, status_summary

ws, owner = current()
page_heading("分析报告").html(status_summary(ws))
output = st.session_state.get("skill_outputs", {}).get("report")
with st.container(key="utility_surface"):
    if not (ws and ws.receipt and output and output.get("artifact") == ws.artifact_id):
        st.info("当前数据还没有分析报告。请在对话工作台复核数据后，从 Skill 选择「生成贷后风控分析报告」。")
        st.page_link(st.session_state.home_page, label="前往对话工作台", icon=":material/chat:")
    else:
        ws.approved_frame(owner)
        st.subheader(output["title"], anchor=False)
        st.caption(output["scope"])
        downloads(output)
        show_sections(output, standalone=True)
