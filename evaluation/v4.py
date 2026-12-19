"""Paired evaluation. Offline by default. --live uses synthetic aggregate data only."""
import argparse
from copy import copy
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from risklens import intent_vectors, knowledge, risk_tools
from risklens.knowledge_catalog import catalog
from risklens.embedding import model
from risklens.vector_store import matrix
from risklens.main_chat import converse
from risklens.chat import tool_loop
from .judge import Client, decision
from .judge_models import WEIGHTS

OUT = Path(__file__).resolve().parents[1] / "runtime"
INTENT = {
    "shape":["请告诉我文件共多少行几列","导入的样本有几行","整个明细表尺寸多大"],
    "missing":["哪几条记录的值为空","这一列有没有漏记的数据","未录入的单元格总数"],
    "distinct":["去重之后包含多少类别","列值唯一项有几个","合并一样的内容剩多少种"],
    "format":["这个日期精确到天吗","该栏以何种格式保存","时间值包含日的信息吗"],
    "knowledge":["逾期率里的分母指什么","解释一下账龄含义","滚动率的定义是什么"],
    "analysis":["哪条获客途径的风险最高","资产质量最近是在改善吗","请对比各省的拖欠情况"],
    "filter":["看板只保留西南的数据","把仪表盘限定在上月","筛选出华中区域的记录"],
    "report":["编一份季度贷后报告","写个资产复盘报告给经理","生成本期风险分析报告"],
    "card":["帮忙训练一个C卡","我需要一张行为评分卡","拟合贷后评分模型"],
    "help":["初次使用能做点什么","你有哪些主要能力","能介绍一下你能办的事吗"],
    "ambiguous":["再做一次上次的","那个东西看看","换一下吧"],
}
KNOW = {
    "dpd30_balance":"逾期超过或达到三十天的贷款按金额占比怎么统计",
    "dpd30":"DPD30+账户的统计分母包含空值吗",
    "dpd60":"逾期正好六十天会计入DPD60+账户吗",
    "cure":"上期拖欠本月又恢复正常的合同占多少",
    "migration":"客户从一个逾期阶段流转到另一个阶段怎么统计",
    "quality_currency":"不同货币单位的余额可以直接加总吗",
    "quality_duplicates":"同一个月同份合同有两笔重复快照怎么办",
    "quality_missing_dpd":"逾期天数空着能当成正常还款吗",
    "coverage":"放款批次观察窗的覆盖情况怎么看",
    "promise":"分案后作出还款承诺的比例",
    "field_closing_dpd":"月末还有多少天未按约还款对应哪一列",
    "field_closing_principal_balance":"尚未归还的本金对应哪个字段",
    "strategy_alert":"发现风险信号时先检查哪些数据",
    "strategy_collections":"想复盘催收策略的实际效果",
    "strategy_segments":"客群分层监测时要防范哪些误判",
    "case_rise":"有没有账户逾期率突然升高的排查案例",
    "case_vintage":"新批次贷款看似质量更好的案例",
    "case_channel":"举例说明渠道规模扩张对整体逾期的影响",
}


def offline():
    if not model():
        raise RuntimeError("需要真实 BGE 模型")
    examples = json.loads(intent_vectors.EXAMPLES.read_text(encoding="utf8"))
    assert not {q for qs in INTENT.values() for q in qs}.intersection(sum(examples.values(),[]))
    results = {}
    for key,idx in [("svd",intent_vectors.baseline()),("bge",intent_vectors.index())]:
        start = perf_counter()
        rows = [(q,expected,idx.match(q).label) for expected,qs in INTENT.items() for q in qs]
        f1 = []
        for label in INTENT:
            tp = sum(y==p==label for _,y,p in rows)
            f1.append(2*tp/sum(int(y==label)+int(p==label) for _,y,p in rows))
        results[key] = dict(n=len(rows),correct=sum(y==p for _,y,p in rows),
                            macro_f1=round(sum(f1)/len(f1),4),ms=round((perf_counter()-start)*1000,2),
                            errors=[r for r in rows if r[1]!=r[2]])
    matrix(catalog()[1])
    for key,fn in [("keyword",knowledge.lexical),("semantic",knowledge.retrieve)]:
        start = perf_counter()
        ranks = {}
        for gold,q in KNOW.items():
            ids = [d["id"] for d in fn(q, limit=3)]
            ranks[gold] = ids.index(gold)+1 if gold in ids else 0
        results[key] = dict(n=len(ranks),hits=sum(bool(x) for x in ranks.values()),
                            mrr3=round(sum(1/r for r in ranks.values() if r)/len(ranks),4),
                            ms=round((perf_counter()-start)*1000,2), ranks=ranks)
    return results


QUESTIONS = [
    ("compare_periods", "对比2026-11与2026-10的DPD30+账户占比，给出两期比例及变化百分点，保留两位小数。", {}),
    ("risk_contribution", "对比2026-10和2026-11，按渠道分解DPD30+账户占比环比变化。给出各渠道百分点贡献及合计，勿推断因果。", {}),
    ("detect_anomaly", "用2026年5月至10月六个月DPD30+账户占比的IQR围栏判断11月是否异常，给出上下界及当月值。", {}),
]


def paired():
    from risklens.workflow import Workspace
    from risklens.advisor import proposal_plan, initial_draft
    from risklens.demo_data import simulate
    from .judge_cases import compact
    raw = simulate()
    base = Workspace(raw,"synthetic")
    base.confirm_plan(proposal_plan(initial_draft(raw)),base.owner)
    base.approve(base.artifact_id,base.file_hash,base.owner,accepted=True)
    intent_vectors.index()
    out = []
    for i,(name,q,args) in enumerate(QUESTIONS):
        reference = risk_tools.calculate(name,args,base.candidate)
        for arm in (["control","v4"] if i%2==0 else ["v4","control"]):
            ws = copy(base)
            ws.results,ws.events,ws.last_query = {},[],None
            client = Client(f"v4-{arm}-{i}")
            row = dict(arm=arm,case=name)
            out.append(row)

            def run_loop(messages,tools,*a,**kw):
                if arm=="control":
                    tools=[t for t in tools if t["function"]["name"] not in risk_tools.TOOLS]
                    messages[0]["content"]=messages[0]["content"].split("意图提示只是候选")[0]
                    kw["react"]=False
                return tool_loop(messages,tools,*a,**kw)
            try:
                start = perf_counter()
                with patch("risklens.main_chat.tool_loop",run_loop):
                    result,_=converse(ws,ws.owner,q,requester=client.call)
                traces=result["traces"]
                calls = [json.dumps([t["tool"],t.get("args")],sort_keys=True) for t in traces]
                row.update(seconds=round(perf_counter()-start,2),calls=len(client.usage),raw_reply=client.last_text,
                           duplicates=len(calls)-len(set(calls)),answer=result["text"],
                           tools=[t["tool"] for t in traces],errors=sum("error" in t["result"] for t in traces))
                packet = dict(question=q,answer=result["text"],reference=reference,tools=compact(traces),
                              active=[k for k in WEIGHTS if k!="citation"])
                failures=[] if any("error" not in t["result"] for t in traces) else ["缺少工具证据"]
                row["grade"]=decision(client.grade(packet),failures)
            except Exception as exc:
                row["failure"]=type(exc).__name__
                if "配额已达上限" in str(exc):
                    row["failure"]="daily_quota"
            row["usage"]=client.usage
            (OUT/"v4_live.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")
            print(arm,name,row.get("failure"),row.get("grade",{}).get("score"),flush=True)
            if row.get("failure")=="daily_quota":
                break
        if row.get("failure")=="daily_quota":
            break
    return out


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    OUT.mkdir(exist_ok=True)
    if parser.parse_args().live:
        paired()
    else:
        data=offline()
        (OUT/"v4_offline.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
        print(data)
