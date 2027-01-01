"""Shared settings and conservative resource gates; all controls are owner-only."""
from datetime import datetime
import json
import time

from . import console
from .usage import CST, QuotaError

DEFAULT=dict(adapt=False,blind=True,width=5,cases="",enabled=False,checks=3,tasks=3,cents=50,iterations=3,requests=5,
             feedback=True,discover=True,skills=True,policy=True,keep=90,cooldown=7,
             warn=60,compact=80,stop=90,slow=80,halt=90,cu=0,month="",transfer=0)
OPTIONS={"width":(3,5),"checks":(1,3),"tasks":(0,3),"cents":(0,50),"iterations":(1,3),
         "requests":(1,5),"keep":(7,180),"cooldown":(1,30),
         "warn":(1,98),"compact":(2,99),"stop":(3,100),"slow":(1,99),"halt":(2,100),
         "cu":(0,100),"transfer":(0,5000)}


def validate(data,*,check_cases=True):
    data.setdefault("cases","")
    data.setdefault("adapt",False)
    data.setdefault("blind",True)
    data.setdefault("width",5)
    if set(data)!=set(DEFAULT):
        raise ValueError("设置不完整")
    for k,v in data.items():
        if type(v)!=type(DEFAULT[k]) or (k in OPTIONS and not OPTIONS[k][0]<=v<=OPTIONS[k][1]):
            raise ValueError("参数超出许可范围")
    if not data["warn"]<data["compact"]<data["stop"] or data["slow"]>=data["halt"]:
        raise ValueError("资源阈值必须从低到高排列")
    if check_cases:
        catalog(data["cases"])
    return data


def catalog(raw):
    if not raw.strip():
        return {}
    from . import research as lab, research_source as src
    if len(raw)>12000:
        raise ValueError("巡检清单过长")
    rows=json.loads(raw)
    if not isinstance(rows,list) or len(rows)>5:
        raise ValueError("请提供最多 5 项巡检任务")
    out={}
    for i,row in enumerate(rows):
        if not isinstance(row,dict) or set(row)!={"kind","ref","goal","public","hidden"}:
            raise ValueError("巡检字段不完整")
        kind,ref,goal=row["kind"],row["ref"],row["goal"]
        if not all(isinstance(x,str) for x in (kind,ref,goal)) or kind not in ("patch","skill","workflow"):
            raise ValueError("类型或名称不正确")
        if kind=="patch":
            src.locate(ref)
        elif not ref.isidentifier() or ref.startswith("_") or len(ref)>45:
            raise ValueError("名称无效")
        a,b=lab.testset(row["public"]),lab.testset(row["hidden"])
        if not goal.strip() or len(goal)>900 or {src.dump(x) for x,y in a}&{src.dump(x) for x,y in b}:
            raise ValueError("请检查目标和样例独立性")
        src.safe_text(src.dump(row))
        out["custom"+str(i)]=(kind,ref,goal,a,b)
    return out


def limits(cfg,today,storage,slots):
    current=cfg["month"]==today[:7]
    # Pessimistic 10 min per observed 5-minute block, 2 CU. Not a provider meter.
    estimate=round(slots/3,2)
    cu=max(estimate,cfg["cu"] if current else 0)
    egress=cfg["transfer"] if current else 0
    stopped=storage>=cfg["stop"] or cu>=cfg["halt"] or egress>=4500
    slow=cu>=cfg["slow"] or egress>=4000
    return dict(cu=cu,transfer=egress,storage=round(storage,3),stop=stopped,
                compact=storage>=cfg["compact"],warn=storage>=cfg["warn"],slow=slow,
                checks=1 if slow else cfg["checks"])


def guard(user,sql):
    if not user["ledger"].url:
        raise QuotaError("请从正式应用进入云端工作台。")
    console.check(sql,user,True)
    if user["ledger"].local_neon:
        import streamlit as st
        email=str(st.user.get("email","")).strip().casefold()
        row=sql("SELECT v FROM public.rl_controls WHERE k='owner_digest'").fetchone()
        if not row or json.loads(row[0])!=console.code(email):
            raise QuotaError("请使用云端所有者账号。")


def read(user):
    with user["ledger"].transaction() as sql:
        guard(user,sql)
        row=sql("SELECT config,revision FROM rl_auto.settings WHERE singleton").fetchone()
        runs=sql("""SELECT id,started,phase,ref,cost,calls,tokens,reason,summary,decision
                 FROM rl_auto.runs WHERE id IN (SELECT id FROM rl_auto.runs ORDER BY started DESC LIMIT 40)
                 OR (phase='待审批' AND decision='') ORDER BY started DESC""").fetchall()
        totals=sql("""SELECT count(*),coalesce(sum(cost),0) FROM rl_auto.runs
                       WHERE d=? AND reserved>0""",(datetime.now(CST).date().isoformat(),)).fetchone()
        return validate(row[0]),row[1],runs,totals


def change(user,revision,cfg):
    validate(cfg)
    with user["ledger"].transaction() as sql:
        guard(user,sql)
        sql("SELECT pg_advisory_xact_lock(360041792)")
        updated=sql("""UPDATE rl_auto.settings SET config=?::jsonb, revision=revision+1
                    WHERE singleton AND revision=? RETURNING revision""",(json.dumps(cfg),revision)).fetchone()
        if not updated:
            raise QuotaError("配置已改变，请刷新后重试。")


def review(user,key,op):
    with user["ledger"].transaction() as sql:
        guard(user,sql)
        if op in ("批准","驳回"):
            reviewer=console.code(user["visitor"])
            if op=="批准":
                from . import research as lab
                row=sql("SELECT detail FROM rl_auto.runs WHERE id=? FOR UPDATE",(key,)).fetchone()
                if not row or not row[0] or row[0].get("proof")!=lab.seal(row[0]):
                    raise QuotaError("实验记录不完整，请重新验证。")
                reviewer+=":"+row[0]["proof"]
            changed=sql("""UPDATE rl_auto.runs SET decision=?,reviewed_at=?,reviewer=?
                WHERE id=? AND phase='待审批' AND decision='' AND detail IS NOT NULL RETURNING id""",
                (op,time.time(),reviewer,key)).fetchone()
            if not changed:
                raise QuotaError("候选已处理或明细过期。")
        else:
            row=sql("SELECT detail FROM rl_auto.runs WHERE id=?",(key,)).fetchone()
            return row[0] if row else None
