"""Local owner controls for repair, replay and policy comparison."""
from datetime import datetime
import streamlit as st
from . import rsi

LABELS={"classify":"反馈质疑分类","bucket":"DPD 资产分层"}
PAGES=["自主研发中心","进化历史","元进化分析"]


def mark(item):
    user=st.session_state.get("meter",{})
    if (rsi.available() and user.get("owner_email") and item.get("conversation")
            and st.button("标为待排查",key="flag_"+item["id"],type="tertiary",icon=":material/flag:")):
        rsi.authorize(user)
        st.session_state.rsi_evidence=item["text"][:200]
        st.session_state.console_account=user["visitor"]
        st.session_state.console_section=PAGES[0]
        st.session_state.rsi_target="classify"
        st.rerun()


def stamp(j):
    return datetime.fromtimestamp(j["created"]).strftime("%m-%d %H:%M")+" · "+LABELS[j["target"]]+" · "+j["status"]+" · "+j["id"][:7]


def history(user,jobs):
    if not jobs:
        st.caption("暂无任务。运行一次离线巡检即可生成可回放的实验记录。")
        return
    lookup={j["id"]:j for j in jobs}
    key=st.selectbox("选择研发记录",list(lookup),format_func=lambda k:stamp(lookup[k]),key="rsi_history")
    detail(user,lookup[key])


def detail(user,j):
    status=j["status"]
    st.subheader(LABELS[j["target"]]+" · "+status)
    st.caption(f"risklens/{j['file']} · {j['target']}() · 第 {j['line']} 行 · 基线 {j['base'][:12]} · {rsi.STRATEGIES[j['strategy']]}")
    for col,(label,value) in zip(st.columns(4),[("修复轮次",len(j["rounds"])),("模型请求",j["calls"]),
                ("Token",j["tokens"]),("费用含预留",f"¥{j['cost']/1000000:.4f}")]):
        col.metric(label,value,border=True)
    st.caption(f"{j['model']} · 独立研发账本 · 耗时 {j['updated']-j['created']:.1f} 秒（含等待）")
    if j.get("error"):
        st.error("已停止，未应用修改。"+j["error"])
    if j.get("diagnosis"):
        st.text(j["diagnosis"])
    if j.get("trace"):
        with st.expander("根因定位 · 失败样例经过的判断分支"):
            st.dataframe(j["trace"],hide_index=True)
    if j.get("initial"):
        with st.expander("基线复现与测试样本"):
            st.dataframe([dict(输入=str(v),期望=y or "不触发",实测=a or "不触发") for v,y,a in j["initial"]],hide_index=True)
            st.json(j["cases"],expanded=False)
    for row in j["rounds"]:
        with st.expander(f"第 {row['step']} 轮 · 修复 {row['counts']['修复']} · 仍错 {row['counts']['仍错']} · 改坏 {row['counts']['改坏']}",
                         expanded=row==j["rounds"][-1]):
            st.code(row["diff"],language="diff")
            if row["failed"]:
                st.dataframe([dict(输入=str(v),期望=y or "不触发",实测=a or "不触发") for v,y,a in row["failed"]],hide_index=True)
            st.caption("候选摘要 "+row["sha"][:16])
    if j.get("accepted"):
        st.success("开发样本与独立样本通过。验收范围仅为目标函数。")
    with st.expander("操作记录"):
        st.dataframe([dict(时间=t,状态=s,操作者=a[:12]) for t,s,a in j["events"]],hide_index=True)
    if status in ("已应用","已回滚"):
        st.info("本地文件已更新。重新启动本机应用以确保新模块生效，线上版本不变。")
    if status in rsi.RUNNING:
        st.caption("任务在本机独立进程运行，点击刷新查看进度。停止将在当前调用结束后生效。")
    actions={"已排队":["停止"],"运行中":["停止"],"待审批":["批准","驳回"],"已批准":["应用","驳回"],"已应用":["回滚"]}
    with st.container(horizontal=True):
        if status in rsi.RUNNING:
            st.button("刷新进度")
        for op in actions.get(status,[]):
            label={"应用":"应用到本地并复测","批准":"批准补丁","回滚":"回滚本地修改"}.get(op,op)
            if st.button(label,key=j["id"]+op,type="primary" if op in ("批准","应用") else "secondary"):
                rsi.act(user,j["id"],op)
                st.rerun()


def compare(user,report):
    st.caption("使用最近五个有效任务和两组独立合成任务，比较研发策略。衡量补丁迭代次数与错误数，不推断模型准确率。")
    if not report or report["state"]!="已采用":
        if st.button("运行策略对照实验",type="primary"):
            rsi.meta(user,"比较")
            st.rerun()
    if report:
        st.write(rsi.STRATEGIES[report["old"]]+" → "+rsi.STRATEGIES[report["new"]]+" · "+report["state"])
        st.dataframe(report["rows"],hide_index=True)
        if not report["passed"]:
            st.info("需至少一项有效历史任务、无退化且独立任务的轮次有改善。")
        elif report["state"] in ("候选","已采用"):
            op="采用" if report["state"]=="候选" else "还原"
            if st.button(op+"研发策略"):
                rsi.meta(user,op)
                st.rerun()


def work(user,data,jobs):
    running=next((j for j in jobs if j["status"] in rsi.RUNNING),None)
    if running:
        detail(user,running)
        return
    st.caption("此页保留 v6.0 离线规则实验。生成新代码、测试、技能和策略请进入「自主研发 · 代码与技能」。")
    if st.button("转到源码研发",key="goto_open_lab"):
        from .research_view import TITLE
        if st.session_state.get("rsi_evidence"):
            st.session_state.research_note=st.session_state.rsi_evidence
        st.session_state.console_section=TITLE
        st.rerun()
    flags=[item for item in st.session_state.get("chat_display",[]) if item.get("conversation")
           and item.get("role")=="user" and rsi.console.classify(item["text"])]
    if flags:
        with st.expander("本次对话自动识别的质疑"):
            for item in flags[-8:]:
                st.text(item["text"][:200])
                if st.button("带入待核验样本",key="queue_"+item["id"]):
                    st.session_state.rsi_evidence=item["text"][:200]
                    st.session_state.rsi_target="classify"
                    st.rerun()
    if data["issues"]:
        with st.expander("反馈队列 · 近 30 天"):
            for topic,n,count,_ in data["issues"]:
                st.write(f"{topic}　{n} 次质疑，涉及 {count} 个标识")
            st.caption("这里仅有汇总。请用合成样例巡检，或在普通对话中标记具体质疑。")
    t=st.radio("研发目标",list(LABELS),format_func=LABELS.get,key="rsi_target",horizontal=True)
    custom=None
    ready=True
    if t=="classify" and st.checkbox("增加一条已脱敏的复现句",value="rsi_evidence" in st.session_state):
        s=st.text_area("仅输入合成或已脱敏的问题",value=st.session_state.get("rsi_evidence",""),max_chars=200)
        y=st.selectbox("期望分类",[*rsi.rules.TOPICS,""],format_func=lambda k:k or "不触发")
        custom=[s.strip(),y]
        ready=bool(s.strip()) and st.checkbox("已移除敏感信息，同意将样本保存在本机，最长 30 天")
    with st.expander("查看固定开发样例与期望"):
        st.dataframe([dict(输入=str(v),期望=y or "不触发") for v,y in rsi.lab.CASES[t]],hide_index=True)
    live=st.toggle("使用 DeepSeek 提议补丁（付费）")
    budget=0
    if live:
        st.caption("将发送目标函数、允许的规则及开发样本。每个任务最多 3 轮补丁、5 次请求。按本机 Flash 预估费率控制，独立于对话额度。")
        budget=st.number_input("本次预算上限（分）",0,100,0)*10000
        ready=ready and budget>0 and st.checkbox("确认发送上述材料并使用该预算")
    if st.button("启动自主研发",type="primary",disabled=not ready):
        key=rsi.enqueue(user,t,custom,budget)
        st.session_state.pop("rsi_evidence",None)
        st.session_state.rsi_history=key
        st.session_state.console_section=PAGES[1]
        st.rerun()
    if jobs:
        st.divider()
        st.caption("最近任务")
        detail(user,jobs[0])


def render(user,data,page):
    try:
        jobs,strategy,report=rsi.dashboard(user)
        st.caption("当前研发策略 · "+rsi.STRATEGIES[strategy])
        if page==PAGES[0]:
            work(user,data,jobs)
        elif page==PAGES[1]:
            history(user,jobs)
        else:
            compare(user,report)
    except ValueError as error:
        st.warning(str(error))
    except (OSError,RuntimeError,rsi.sqlite3.Error,rsi.subprocess.SubprocessError):
        st.error("本地执行或存储不可用，请检查权限并刷新任务状态。")
