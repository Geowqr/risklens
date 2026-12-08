"""RiskLens conversation workbench."""
import streamlit as st
from risklens import __version__
from risklens.ui import init,ASSETS,STAGES
st.set_page_config(page_icon=str(ASSETS/"risklens-mark.svg"),layout="wide")
init()
home=st.Page("ui_pages/home.py",title="对话工作台",icon=":material/chat:",default=True,help="上传表格、对话修正并确认，再让模型设计看板。")
work=st.Page("ui_pages/workbench.py",title="数据工作台",icon=":material/table_chart:",url_path="workbench",help="查看原表及修正版。")
board=st.Page("ui_pages/dashboard.py",title="分析看板",icon=":material/dashboard:",url_path="dashboard",help="预览看板，换图、排序、固定和保存 HTML。")
files=st.Page("ui_pages/files.py",title="文件与证据",icon=":material/folder:",url_path="artifacts",help="查看修正报告、批准记录及运行轨迹。")
st.session_state.home_page=home;st.session_state.dashboard_page=board
page=st.navigation([home,work,board,files],position="hidden")
with st.sidebar:
    brand_icon,brand_title=st.columns([1,3],vertical_alignment="center")
    brand_icon.image(str(ASSETS/"risklens-mark.svg"),width=58,alt="RiskLens 账单钱币盾牌标志")
    brand_title.markdown("## RiskLens")
    st.caption("从数据到洞察的风控分析助手");st.space(16)
    for item in [home,work,board,files]:st.page_link(item,width="stretch")
    st.space(20);ws=st.session_state.workspace
    if ws:
        st.caption("当前工作");st.markdown("**"+st.session_state.file_name+"**");st.caption(STAGES[ws.stage]);st.caption("数据修改与复核需要本人确认")
    else:st.caption("开始前无需准备固定格式")
    st.space(32);st.caption("仅分析本会话数据 · v"+__version__)
page.run()
