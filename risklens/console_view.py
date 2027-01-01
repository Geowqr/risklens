"""Private developer workspace, separate from ordinary Agent state."""
from datetime import timedelta
import pandas as pd
import streamlit as st

from . import console, evolution
from .usage import QuotaError


def overview(data):
    today = data["today"]
    dates = {"今日":today, "本周":today-timedelta(days=today.weekday()), "本月":today.replace(day=1)}
    span = st.segmented_control("统计周期", list(dates), default="今日") or "今日"
    start = dates[span]
    rows = {str(d.date()):dict(活跃账号=0,登录账号=0,用户消息=0,助手消息=0,API调用=0,Token=0,待结算=0)
            for d in pd.date_range(start,today)}
    for d,n,t,p in data["stats"]:
        if d in rows:
            rows[d]["API调用"]+=int(n)
            rows[d]["Token"]+=int(t)
            rows[d]["待结算"]+=int(p)
    labels = dict(active="活跃账号",login="登录账号",user="用户消息",assistant="助手消息")
    for d,k,n in data["activity"]:
        if d in rows and k in labels:
            rows[d][labels[k]]=n
    frame = pd.DataFrame.from_dict(rows,orient="index")
    totals = frame.sum()
    cards = [(("今日登录账号" if span=="今日" else "登录人天"),totals.登录账号),
             ("主对话消息",totals.用户消息+totals.助手消息),
             ("API 调用",totals.API调用),("总 Token",totals.Token)]
    for col,(label,value) in zip(st.columns(4),cards):
        col.metric(label,f"{value:,}",border=True)
    st.caption(f"北京时间 {start} 至 {today} · 登录按当日签发凭证并通过协议的 Google 账号去重 · 活跃 {totals.活跃账号} 人天 · 用户发送 {totals.用户消息} 条，助手回复 {totals.助手消息} 条")
    st.caption(f"全站模型账本含 {totals.待结算} 次未结算预留。登录和消息从本版启用起记录，历史日期可能不完整。")
    if len(frame)>1:
        field=st.radio("每日趋势",["API调用","Token","用户消息","登录账号"],horizontal=True)
        st.bar_chart(frame[field],height=220)
    st.dataframe(frame.rename_axis("日期"),height=260)


def settings(user,data):
    st.caption("北京时间零点重置。每个任务可调用多次 API，API 上限填 0 表示仅限制任务数和费用。")
    new={}
    with st.form("limits"):
        for i,(k,label) in enumerate([("guest","游客"),("google","Google 用户"),
                                      ("repeats","同类质疑"),("people","独立用户")]):
            if i%2==0:
                cols=st.columns(2)
            with cols[i%2]:
                new[k]=st.number_input(label+("每日任务" if i<2 else "预警阈值"),1,10000,data["limits"][k])
                if i<2:
                    key=k+"_api"
                    new[key]=st.number_input(label+"每日 API 上限",0,10000,data["limits"][key])
        if st.form_submit_button("保存设置",type="primary"):
            console.change(user,"limits",new)
            st.session_state.console_notice="已保存。下次模型调用按新限额校验，已用次数不清零。"
            st.session_state.pop("usage_cache",None)
            st.rerun()


def issues(data):
    st.subheader("近 30 天质疑")
    st.caption("按关键词初筛。同一账号或游客在同一对话、同一天的同类质疑合并计数。预警只用于排查，不自动改变业务规则。")
    if not data["issues"]:
        st.info("暂未收到可识别的质疑。")
    for topic,n,people,last in data["issues"]:
        alert=n>=data["limits"]["repeats"] or people>=data["limits"]["people"]
        with st.container(border=True):
            st.markdown(f"**{topic}**　"+(":orange[需核验]" if alert else "观察中"))
            st.write(f"{n} 次 · {people} 个独立标识 · 最近 {last}")
            if topic in evolution.RULES and st.button("前往路由实验",key="try"+topic):
                st.session_state.lab_topic=topic
                st.session_state.console_section="RSI 实验与审批"
                st.rerun()


def lab(user,data):
    st.caption("本地离线实验 · 仅优化主对话的提示词触发条件。固定合成题验证路由命中，不代表真实回答准确率。")
    topic=st.selectbox("选择问题",list(evolution.RULES),key="lab_topic")
    st.write(evolution.RULES[topic][0])
    st.caption("当前触发词 · "+("、".join(data["active"].get(topic,[])) or "尚未启用"))
    if st.button("运行离线实验",type="primary"):
        evolution.action(user,"实验",topic)
        st.rerun()
    for v in data["versions"]:
        with st.expander(f"{v['topic']} · {v['status']} · {v['id']}",expanded=v["status"]=="待审批"):
            st.write(v["prompt"])
            st.dataframe(v["rounds"],hide_index=True)
            st.caption("迭代依据为上一轮遗漏的合成问题。另检验反例和独立正反例。")
            if data["role"]=="owner":
                ops={"待审批":["批准","驳回"],"已启用":["回滚"]}.get(v["status"],[])
                with st.container(horizontal=True):
                    for op in ops:
                        if st.button("批准并应用到全站" if op=="批准" else op,key=v["id"]+op):
                            evolution.action(user,op,v["id"])
                            st.session_state.pop("usage_cache",None)
                            st.rerun()


def permissions(user,data):
    st.caption("对方用 Google 登录后，可在锁形入口复制账号标识。协作者仅能查看汇总和预警、运行离线实验。")
    with st.form("invite",clear_on_submit=True):
        target=st.text_input("Google 账号授权标识",max_chars=64)
        if st.form_submit_button("授权此账号"):
            console.change(user,"grant",target.strip())
            st.rerun()
    for key in data["delegates"]:
        st.code(key,language=None)
        if st.button("撤销授权",key="remove"+key):
            console.change(user,"revoke",key)
            st.rerun()
    if not data["delegates"]:
        st.info("目前仅所有者可以进入。")


def render(user):
    state = st.session_state
    if st.sidebar.button("返回普通 Agent",icon=":material/arrow_back:",width="stretch"):
        state.pop("console_account",None)
        state.pop("console_section",None)
        state.pop("usage_cache",None)
        st.rerun()
    try:
        if state.console_account!=user["visitor"]:
            raise QuotaError("账号已变更，请重新进入。")
        data=console.snapshot(user)
        owner=data["role"]=="owner"
        st.sidebar.subheader("开发者工作台")
        st.sidebar.caption("所有者" if owner else "协作者")
        pages=["运营概览","反馈预警","RSI 实验与审批"]
        if owner:
            from . import rsi, rsi_view
            if rsi.available():
                from . import research_view
                pages+=[research_view.TITLE,*rsi_view.PAGES]
            if user["ledger"].url:
                pages.append("云端调度")
            pages+=["额度管理","账号授权","历史存档"]
        selected=state.pop("console_section",None)
        if selected in pages:
            state.dev_nav=selected
        page=st.sidebar.radio("工作台导航",pages,key="dev_nav")
        st.sidebar.button("刷新数据",icon=":material/refresh:")
        st.title(page)
        if msg:=state.pop("console_notice",None):
            st.success(msg)
        if page=="运营概览":
            overview(data)
        elif page=="反馈预警":
            issues(data)
        elif page=="RSI 实验与审批":
            lab(user,data)
        elif owner and rsi.available() and page==research_view.TITLE:
            research_view.render(user)
        elif owner and page in rsi_view.PAGES and rsi.available():
            rsi_view.render(user,data,page)
        elif owner and page=="云端调度":
            from . import cloud_view
            cloud_view.render(user)
        elif owner and page=="额度管理":
            settings(user,data)
        elif owner and page=="账号授权":
            permissions(user,data)
        elif owner and page=="历史存档":
            from .usage_view import private_archive
            private_archive(dict(user,admin=True))
    except QuotaError as error:
        st.warning(str(error))

