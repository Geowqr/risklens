"""Owner-only controls and cloud review."""
import json
from datetime import datetime
import streamlit as st
from . import cloud_control as ctl
from .usage import CST

LABELS=dict(width="每轮探索函数数",checks="每日巡检时段",tasks="每日任务上限",cents="每日模型预算（分）",
    iterations="每项迭代轮数",requests="每项模型请求数",keep="明细保留天数",cooldown="同目标冷却天数",
    warn="存储预警 %",compact="精简记录 %",stop="暂停研发 %",slow="降频 CU·h",halt="停机 CU·h",
    cu="本月已用 CU·h（手填）",transfer="本月出站 MB（手填）")
FLAGS=dict(enabled="允许云端研发",blind="自主探索未知问题",feedback="反馈预警优先",discover="无反馈主动巡检",
           skills="技能及工作流",policy="策略回放",adapt="允许采用回放通过的选题权重")


def render(user):
    cfg,rev,runs,(count,cost)=ctl.read(user)
    month=datetime.now(CST).strftime("%Y-%m")
    if cfg["month"]!=month:
        cfg.update(month=month,cu=0,transfer=0)
    a,b,c=st.columns(3)
    a.metric("云端研发","开启" if cfg["enabled"] else "暂停")
    b.metric("今日任务",f'{count} / {cfg["tasks"]}')
    c.metric("估算费用含预留",f'¥{cost/1000000:.4f} / {cfg["cents"]/100:.2f}')
    st.caption("北京时间约 02:17、10:17、18:17 唤醒。减少时段会跳过后续研发，仍检查开关。暂停后在途请求可能完成。")
    if runs:
        m=runs[0][8]
        stamp=datetime.fromtimestamp(runs[0][1],CST)
        st.caption(f'最近心跳 {stamp:%m-%d %H:%M} · {runs[0][2]} · 数据库存储约 {m["storage"]:.2f}% · CU·h 参考 {m["cu"]} · 出站记录 {m["transfer"]} MB')
        if m["warn"] or m["stop"] or m["slow"]:
            st.warning("已触及资源阈值，请核对 Neon 控制台。")
    with st.expander("调度设置与资源保护",expanded=not runs):
        st.caption("存储按当前分支数据库大小 / 1 GB 估算。CU 取活跃时段估算和手填值的较大值。出站量仅手填，4000 MB 降频、4500 MB 暂停。两项手填值按月重置，无法代替 Neon 账单。")
        st.caption("每日最多两次自主探索，至少需开放 3 次模型请求。没有足够证据时保留争议，不生成补丁。关闭策略回放可恢复默认排序。")
        with st.form(f"cloud-{rev}-{month}"):
            cols=st.columns(2)
            for i,(k,label) in enumerate(FLAGS.items()):
                cfg[k]=cols[i%2].toggle(label,value=cfg[k])
            cols=st.columns(3)
            for i,(k,label) in enumerate(LABELS.items()):
                cfg[k]=cols[i%3].number_input(label,*ctl.OPTIONS[k],value=cfg[k],step=1)
            st.caption("仅填合成样例。目标、函数源码和开发样例会发送给模型。验收样例单独保留。精简模式仅保留待审批详情，已批准与待审批长期保留。")
            cfg["cases"]=st.text_area("追加巡检清单（JSON 数组，最多 5 项）",cfg["cases"],
                placeholder='[{"kind":"patch","ref":"panel_stats.span","goal":"空列表返回空串","public":[[[[]],""]],"hidden":[[[[2]],"MOB2"]]}]')
            if st.form_submit_button("保存云端设置",type="primary"):
                try:
                    ctl.change(user,rev,cfg)
                except (ValueError,TypeError,OSError) as exc:
                    st.error(str(exc)[:120])
                else:
                    st.rerun()
    st.subheader("研发记录与审批")
    if not runs:
        st.info("等待首次巡检。")
        return
    rows={r[0]:r for r in runs}
    def label(key):
        _,t,phase,ref,cost,calls,tokens,reason,m,decision=rows[key]
        return f"{datetime.fromtimestamp(t,CST):%m-%d %H:%M} · {ref or '巡检'} · {decision or phase} · {calls} 次 / {tokens} Token"
    key=st.selectbox("最近 40 次及全部待审批",list(rows),format_func=label)
    r=rows[key]
    st.caption(r[7] or r[2])
    st.caption(f"本次费用含预留 ¥{r[4]/1e6:.5f} · {r[8].get('error','')}")
    if r[8].get("mode")=="blind":
        st.caption("源码自主探索 · 本次不使用任务清单。盲审与开发使用同一模型的独立请求。")
    if r[3]:
        item=ctl.review(user,key,"查看")
        if item:
            if trace:=item.get("explore"):
                st.write(f"索引 {trace['indexed']} 个函数，识别 {trace['edges']} 条调用关系，{trace['eligible']} 个可探索目标。")
                if trace.get("probed"):
                    st.caption(f"实际试运行 {trace['probed']} 个函数，{len(trace['shortlist'])} 个满足输入类型检查。")
                with st.expander("查看选题依据、假设与反例",expanded=True):
                    st.dataframe([{k:x[k] for k in ("ref","score","edits","test_calls")} for x in trace["shortlist"]],hide_index=True)
                    st.caption("score 为探索优先级，edits 为近期模块变更次数，test_calls 为测试中的同名调用次数，不能代替覆盖率。")
                    st.json(trace["experiments"])
                    st.caption("选题策略 · "+trace["learning"]["state"])
                    st.json(trace["learning"])
                    if item.get("holdout"):
                        st.json(item["holdout"])
            if item.get("kind")=="policy":
                st.warning("策略获批后，后续云端实验将用它为候选排序。不会改写业务代码。")
            st.code(item.get("diff") or item.get("candidate") or item["request"],language="diff" if item.get("diff") else "python")
            with st.expander("查看实验与独立验收"):
                st.json(item)
            st.download_button("下载研发记录",json.dumps(item,ensure_ascii=False,indent=2),f"experiment-{key}.json")
            if r[2]=="待审批" and not r[9]:
                st.caption("批准仅记录审查结论。应用代码及发布需另行操作。")
                for col,op in zip(st.columns(2),("批准","驳回")):
                    if col.button(op,key=op+key):
                        ctl.review(user,key,op)
                        st.rerun()
