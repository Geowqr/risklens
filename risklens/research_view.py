"""Owner workspace. Preview the exact source and test boundary before any paid call."""
import json
import subprocess
import time

import streamlit as st
from . import research as lab, research_source as src

TITLE="自主研发 · 代码与技能"


def examples(kind):
    if kind=="patch":
        return "panel_stats.span 空账龄列表应返回空字符串，保留 MOB 区间格式",[[[[]],""],[[[1]],"MOB1"]],[[[[2,3]],"MOB2–MOB3"]]
    if kind=="skill":
        return "数字列表忽略 null 后求最大值与中位数之差。空集返回 null。",[[[[1,2,7]],5],[[[]],None]],[[[[2,None,6]],2]]
    if kind=="workflow":
        return "先筛掉负数、小数及 null，再统计 DPD 大于等于30和有效总数。输出 late 和 total。",[[[[30,9,None,-1]],{"late":1,"total":2}]],[[[[]],{"late":0,"total":0}]]
    return "复盘历史候选，依据任务、边界处理和健壮性生成新的排序算法。只用字符串方法和条件，不允许 import、compile 或反射。",[],[]


def new(user):
    kind=st.radio("研发类型",list(lab.KINDS),format_func=lab.KINDS.get,horizontal=True)
    example,public,private=examples(kind)
    if st.session_state.get("research_note"):
        st.caption("本机标记的原始质疑，仅供参考。请在任务描述中另写脱敏复现步骤。")
        st.text(st.session_state.research_note)
        if st.button("移除参考片段"):
            st.session_state.pop("research_note",None)
            st.rerun()
    goal=st.text_area("任务描述 · 请使用非敏感材料",example,key="research_goal_"+kind,max_chars=900)
    ref="select"
    if kind=="patch":
        found=src.search(goal)
        hits={ref:f"{ref} · L{line}" for _,ref,line in found}
        ref=st.selectbox(f"源码检索 · {len(hits)} 个候选，按任务相关性排序",list(hits),format_func=hits.get)
        _,node,code,helpers=src.locate(ref)
        with st.expander("将发送的函数与局部依赖",expanded=True):
            st.code(helpers+code,language="python")
        st.caption("测试对象为独立函数。依赖第三方库、全局状态或跨文件服务时可能无法复现。")
    elif kind!="policy":
        ref=st.text_input("扩展名称 · 同名将生成升级候选", "median_gap" if kind=="skill" else "dpd_summary")
        with lab.db() as c:
            old,_=lab.current(c,kind,ref)
        if old:
            st.code(old,language="python")
        st.caption("审批应用后，在本机普通对话中输入 /"+kind+" "+ref+" [1,2,3]，输入 /skills 列出扩展。")
    else:
        with lab.db() as c:
            old,_=lab.current(c,kind,"select")
        st.code(old,language="python")
        with st.expander("预览将发送的历史研发材料"):
            try:
                st.json(lab.policy_history({"owner":lab.rsi.console.code(user["visitor"])}))
            except ValueError:
                st.caption("请先完成一个代码或技能实验。")
        st.caption("将以最近六轮历史候选源码和失败数改写 select(task)，由现行策略参与下一代选择。独立排序题与标签仅在本机评分。")
    if kind!="policy":
        st.caption("每项写 [位置参数数组, 期望值]。先用原函数复现失败，再生成额外测试。")
        public=st.text_area("发送给模型的开发样例",src.dump(public),key="dev_"+kind)
        private=st.text_area("仅在本机验收的留出样例",src.dump(private),key="hold_"+kind)
    cap=st.number_input("本次最高预算（分）",0,500,0)
    ok=st.checkbox("已检查源码、合成样例与历史候选，允许发送到 DeepSeek 并按预算计费",key="yes_"+kind)
    if st.button("启动代码研发",type="primary",disabled=not(cap and ok)):
        if kind!="policy":
            public,private=json.loads(public),json.loads(private)
        key=lab.create(user,kind,ref,goal,public,private,cap*10000)
        st.session_state.research_selected=key
        st.session_state.research_next=True
        st.rerun()


def detail(user,jobs,replay=False):
    if not jobs:
        st.info("还没有研发任务。")
        return
    byid={j["id"]:j for j in jobs}
    def title(key):
        job=byid[key]
        return f"{job['ref']} · {job['status']} · {time.strftime('%m-%d %H:%M',time.localtime(job['created']))} · {key[:6]}"
    key=st.selectbox("任务记录",list(byid),format_func=title,key="research_replay" if replay else "research_selected")
    j=byid[key]
    state=j["status"]
    st.caption(f"{lab.KINDS[j['kind']]} · {j['calls']} 次模型调用 · {j['tokens']:,} Token · 费用含预留 ¥{j['cost']/1e6:.5f} / ¥{j['budget']/1e6:.2f}")
    if state in lab.ACTIVE:
        st.button("刷新研发进度")
    st.text(j.get("request",""))
    if j.get("error"):
        st.warning(j["error"])
    if j.get("diagnosis"):
        st.text(j["diagnosis"])
    with st.expander("原始失败、生成测试与独立验收样例"):
        st.json({k:j.get(k,[]) for k in ("trace","public","tests","disputed","reproduction","hidden")})
        if j.get("generator"):
            st.code(j["generator"],language="python")
        if j.get("oracle"):
            st.caption("参考实现未看到生成题的期望值。disputed 中的分歧题不参与代码优化。")
            st.code(j["oracle"],language="python")
    for n,row in enumerate(j.get("rounds",[]),1):
        with st.expander(f"第 {n} 轮 · 策略首选 {row['selected']+1} · 实测优先 {row['best']+1}"):
            for i,code in enumerate(row["task"]["candidates"]):
                st.code(code,language="python")
                st.json({"失败数或损失":row["scores"][i],"验证结果":row["results"][i]})
    if "comparison" in j:
        st.write("独立任务的首选候选损失，数值越小越好。")
        st.json(j["comparison"])
    if "candidate" in j:
        st.code(j.get("diff",j["candidate"]),language="diff" if "diff" in j else "python")
    with st.expander("变更与审批记录"):
        st.json(j["log"])
    if replay:
        st.caption("只读记录 · 候选未写入当前工作区。999 表示静态检查或隔离执行未通过。")
        return
    ops={"待审批":["批准","驳回"],"已批准":["应用","驳回"],"已应用":["回滚"],"研发中":["停止"],"排队":["停止"]}
    if state in ("已批准","待审批"):
        st.warning("独立样例已通过。请检查生成源码与测试。应用源码补丁后本机应用将直接运行该代码，建议先备份并重启复核。扩展与排序策略仍在 WASI 中运行。")
    for op in ops.get(state,[]):
        if st.button(op+" · "+j["ref"],key="research_action"+key+op):
            lab.act(user,key,op)
            st.rerun()


def render(user):
    try:
        jobs=lab.info(user)
        if st.session_state.pop("research_next",False):
            st.session_state.research_tab="进度与审批"
        archive=lab.rsi.ROOT/"runtime"/"research_acceptance"/"lab.sqlite"
        pages=["新建研发","进度与审批"]
        if archive.is_file() and not archive.is_symlink():
            pages.append("真实验收回放")
        selected=st.radio("操作",pages,horizontal=True,key="research_tab")
        if selected=="新建研发":
            new(user)
        elif selected=="真实验收回放":
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(archive.as_uri()+"?mode=ro",uri=True)) as c:
                records=lab.history(c)
            st.caption("本机 DeepSeek 验收 · 含失败尝试 · 合成数据 · 不调用模型")
            st.write(f"共 {sum(j['calls'] for j in records)} 次模型请求，费用估算 ¥{sum(j['cost'] for j in records)/1e6:.5f}")
            detail(user,records,replay=True)
        else:
            detail(user,jobs)
    except (ValueError,SyntaxError) as exc:
        st.warning(str(exc)[:180])
    except (OSError,RuntimeError,subprocess.SubprocessError):
        st.error("隔离运行时或任务存储不可用，已停止操作。")
