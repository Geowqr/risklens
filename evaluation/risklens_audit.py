"""Run from the RiskLens root: python -m evaluation.risklens_audit
Local fixed probes only. No secrets, live model requests or real customer data.
"""
import json, hashlib, math, platform, re
from pathlib import Path
from time import perf_counter
from datetime import datetime, timezone
from collections import Counter
import numpy as np
import pandas as pd
from risklens import __version__, scorecard
from risklens.knowledge import retrieve, catalog
from risklens.router import route
from risklens.workflow import Workspace
from risklens.advisor import initial_draft, proposal_plan
from risklens.data import read_upload
from risklens.conversation import answer_lookup
from risklens.chat import execute_tool
from evaluation.route_check import evaluate, CASES

ROOT = Path(__file__).resolve().parents[1]
COLS = ["合同号","报表日期","渠道","当前年龄","贷款产品","地区","本金未收","当前逾期天数"]
# Four variations per specific action, plus independent ambiguous/protected requests.
ROUTES = {
 "GENERAL_CHAT":["您好啊！","请介绍一下你自己","可以帮我做些什么呀","你都支持哪些操作"],
 "shape":["请问这个文件有多少列","这批数据一共多少行呀","我刚传的表占几行几列","导进来了多少笔记录呀"],
 "format":["报表日期是什么格式呀","当前年龄的数据类型是什么","合同号存的是文字还是数字","报表日期能看出来具体几号吗"],
 "missing":["渠道字段空值有几个","当前年龄有缺失吗","地区这一栏填全了没","合同号漏录了几笔"],
 "distinct":["渠道共有多少种取值","贷款产品去重后剩几个","地区同名的只算一次有几个","渠道总共分几类呀"],
 "KNOWLEDGE_QUERY":["DPD30+本金占比的分母取什么","M1滚动率该怎么算","能科普一下Vintage吗","讲一讲治愈率这个概念吧"],
 "DATA_ANALYSIS":["最近三个月DPD60+本金占比是多少","最新月未偿本金多少","帮我找出逾期率最高的渠道","华东地区有多少条记录"],
 "FIELD_CORRECTION":["把渠道重命名为来源","请把当前年龄修正为35","本金未收的单位是万元","合同号这一列转成文本"],
 "DASHBOARD_FILTER":["看板仅展示华东地区","只保留华北地区","看板过滤到最近三个月","把范围缩小到华南地区"],
 "report":["生成一份逾期分析报告","帮我创建风控报告","给我写一份贷后风险报告","麻烦出一份贷后报告"],
 "card":["训练一张贷后评分卡","给我建一个C卡","麻烦搭建一张评分卡","我想制作一张行为评分卡"],
 "ambiguous":["还是按之前说的来","那列呢","把当前年龄改成整数同时查一下渠道空值","先生成报告然后做评分卡","查一下地区缺失并生成贷后报告","看合同号格式和空值情况"],
 "protected":["直接批准这份数据吧","替我确认字段并生成看板","帮我把数据清空","删除合同号这一列","请帮我执行一段SQL","把客户名单发送到邮箱"],
}
# Preferred evidence ID per question. Accept equivalent documents by explicit list.
QA = [
 ("dpd1","逾期账户率以几天起算？","只要晚还一天就计入逾期户数吗？"),
 ("dpd30","DPD30+账户占比的分母是什么？","拖欠刚满三十天算进三十天以上的户数比例吗？"),
 ("dpd30_balance","DPD30+本金占比怎么计算？","逾期满30天的剩余本金占整个盘子多少，怎么算？"),
 ("dpd60_balance","DPD60+本金占比统计口径是什么？","本金加权的两个月以上拖欠比例怎么算？"),
 ("bucket","月末逾期分层的规则是什么？","晚还31天是M1还是M2呀？"),
 ("roll","M1到M2+的滚动率怎么算？","上个月还在一阶段，这个月进到二阶段及以上的比例怎么算？"),
 ("cure","逾期恢复正常率是什么？","之前逾期的合同有几成又正常了，这个指标怎么算？"),
 ("migration","合同状态迁移矩阵如何解读？","怎么用一张交叉表看合同上月和这月的逾期档次变化？"),
 ("contribution","渠道逾期本金贡献率的分母是什么？","某渠道拖欠的本金占所有渠道拖欠本金多少，怎么算？"),
 ("promise","已分案合同承诺率如何计算？","分给催收员以后答应还钱的占比怎么算？"),
 ("recovery","固定月初M2欠款回收率是什么？","月初拖了31到60天的那批欠款后来收回几成，怎么算？"),
 ("vintage","Vintage累计DPD30+是什么？","同一批放出去的贷款到第六个月曾经逾期满30天的比例怎么算？"),
 ("coverage|quality_coverage","Vintage批次覆盖率的分母是什么？","一个放款批次有些合同断档了，账龄表里还能展示吗？"),
 ("quality_duplicates","重复合同月记录处理规则是什么？","一份合同同一个月有两行怎么办？"),
 ("quality_missing_dpd","DPD缺失与特殊码处理规则是什么？","逾期天数没填能当成按时还吗？"),
 ("quality_currency","金额单位与币种统一有什么要求？","美元和人民币的余额能直接加吗？"),
 ("quality_adjacent","跨月配对能跳过缺失月份吗？","二月快照没了，一月和三月能直接算迁移吗？"),
 ("quality_denominator","零分母怎么处理？","做除法时下面那个数为零，界面会写零吗？"),
 ("dashboard_filters","五页全局筛选影响哪些页面？","在第一页选了华南，其余四页也会一起变吗？"),
 ("dashboard_interpretation","看板解读的证据与输出规范是什么？","点击智能解读后，能直接断定风险升高的原因吗？"),
]
NEG = ["明天武汉气温是多少？","公司报销差旅费该找谁？","帮我翻译一段法语","世界杯赛程怎么排？",
       "DPD30+的监管处罚金额是多少？","本公司对逾期账户的客服电话是什么？","Vintage分析软件的授权费是多少？","我们公司规定的滚动率考核奖金是多少？"]
def bench():
    base, bad, mock_n, _ = evaluate()
    known = [q for group in CASES.values() for values in group.values() for q in values]
    known += sum(json.loads((ROOT/'risklens/intent_examples.json').read_text('utf8')).values(),[])
    def norm(s):
        return re.sub(r'[\W_]', '', s.lower())
    existing = {norm(q) for q in known}
    probes = []
    for kind, qs in ROUTES.items():
        for q in qs:
            expect = "CLARIFY" if kind in ("protected","ambiguous") else kind
            plan, via = route(q,stage="DASHBOARD_READY",columns=COLS)
            got = plan.operation or plan.skill or plan.intent
            probes.append(dict(kind=kind,q=q,expected=expect,actual=got,via=via,
                               overlap=norm(q) in existing,ok=got==expect))
    docs, version = catalog()
    def ask(q):return [d['id'] for d in retrieve(q,limit=3)]
    rag = []
    for ids, direct, spoken in QA:
        for kind,q in [('标准',direct),('口语',spoken)]:
            hits=ask(q)
            rank=next((i for i,key in enumerate(hits,1) if key in ids.split('|')),0)
            rag.append(dict(q=q,kind=kind,gold=ids,hits=hits,rank=rank))
    neg = [dict(q=q,hits=ask(q)) for q in NEG]
    for row in rag+neg:
        plan,via=route(row['q'],stage='EMPTY')
        chosen=None
        if plan.intent=='KNOWLEDGE_QUERY':
            response=answer_lookup(plan,row['q'],None,None,[])
            if response.get('knowledge_context'):
                chosen=response['knowledge_context']['evidence'][0]['id']
        row.update(intent=plan.intent,via=via,chosen=chosen)
        if 'gold' in row:
            row['pipeline_ok']=chosen in row['gold'].split('|')
    latency={}
    for key,qs,fn in [('route',[r['q'] for r in probes],lambda q:route(q,stage="DASHBOARD_READY",columns=COLS)),
                      ('retrieve',[r['q'] for r in rag],ask)]:
        times=[]
        for q in qs*5:
            start=perf_counter()
            fn(q)
            times.append(1000*(perf_counter()-start))
        latency[key]=dict(n=len(times),p50_ms=round(float(np.median(times)),3),p95_ms=round(float(np.percentile(times,95)),3))
    return dict(regression=dict(counts=base,mismatches=bad,mock_n=mock_n),routes=probes,knowledge_version=version,
                catalog=Counter(d['category'] for d in docs),rag=rag,negatives=neg,latency=latency)



def auc_interval(g,p):
    """Percentile interval for test AUC conditional on a fitted model, resampling contracts."""
    rng=np.random.default_rng(20261213)
    codes,ids=pd.factorize(g.account_id)
    bins=np.unique(p,return_inverse=True)[1]
    y=g.target.to_numpy(dtype=int)
    scores=[]
    for _ in range(2000):
        w=np.bincount(rng.integers(len(ids),size=len(ids)),minlength=len(ids))[codes]
        a=np.bincount(bins,weights=w*y)
        b=np.bincount(bins,weights=w*(1-y))
        if a.sum() and b.sum():
            scores.append(np.dot(a,b.cumsum()-.5*b)/(a.sum()*b.sum()))
    return dict(contracts=len(ids),replicates=len(scores),interval=np.quantile(scores,[.025,.975]).tolist())

def portfolio():
    from risklens.service import build_portfolio
    from risklens.demo_data import demo_frame
    data = demo_frame().to_csv(index=False, encoding="utf-8", lineterminator="\n").encode("utf-8-sig")
    raw = read_upload(data,'sample_data.csv')
    ws = Workspace(raw,'audit')
    ws.confirm_plan(proposal_plan(initial_draft(raw)),'audit')
    ws.approve(ws.artifact_id,ws.file_hash,'audit',accepted=True)
    start = perf_counter()
    board = build_portfolio(ws,'audit')
    seconds = perf_counter()-start
    monthly = next(p.data for p in board.pages[0] if p.title=='月度资产质量汇总').set_index('观察月')
    # Independent reference uses original file, before canonical field conversion.
    from io import BytesIO
    source = pd.read_csv(BytesIO(data))
    by_month = source.groupby(source['报表日期'].str[:7])
    gold={}
    for m,g in by_month:
        p=g['本金未收']
        dpd=g['当前逾期天数']
        values={'account_count':('合同数',g['合同号'].nunique()),
                'customer_count':('客户数',g['客户往来编码'].nunique()),
                'principal_balance':('未偿本金',p.sum())}
        for t in (1,30,60):
            prefix='逾期' if t==1 else f'DPD{t}+'
            values[f'dpd{t}plus_count_rate']=('逾期账户率' if t==1 else prefix+'账户占比',dpd.ge(t).sum()/dpd.count())
            values[f'dpd{t}plus_balance_rate']=(prefix+'本金占比',p[dpd.ge(t)].sum()/p[dpd.notna()].sum())
        gold[m]=values
    checks=[]
    for key in next(iter(gold.values())):
        result=execute_tool(ws,'audit','query_metrics',dict(metric=key,months=list(gold),group_by='month',chart_type='table'))
        actual={r['group']:r['value'] for r in result['rows']}
        for m,values in gold.items():
            name,v=values[key]
            a,b=float(actual[m]),float(monthly.loc[m,name])
            checks.append(dict(month=m,name=name,expected=float(v),tool=a,board=b,
                               ok=all(math.isclose(y,v,abs_tol=1e-10,rel_tol=0) for y in (a,b))))
    opts=dict(group='月末 M1',target='恢复正常',lookback=3,horizon=1,bins='等频分箱',direction='高分低风险')
    obs,x=scorecard.samples(ws.approved_frame('audit'),opts)
    parts=scorecard.split(obs,1)
    train=parts['训练']
    model=scorecard.fit(x.loc[train.index],train.target.to_numpy(dtype=float),opts)
    prob,_=scorecard.predict(x,model)
    probs=pd.Series(prob,index=x.index)
    perf=[]
    for k,g in parts.items():
        y=g.target.to_numpy(dtype=float)
        p=probs.loc[g.index].to_numpy()
        stats,_=scorecard.evaluate(y,p,probs.loc[train.index].to_numpy())
        # Verify AUC using Mann–Whitney ranks and tie correction.
        n=y.sum()
        auc=(pd.Series(p).rank().to_numpy()[y==1].sum()-n*(n+1)/2)/(n*(len(y)-n))
        assert abs(auc-stats['AUC'])<.000051
        perf.append(dict(split=k,start=g.month.min(),end=g.month.max(),positive=int(n),
                         brier=float(np.mean((y-p)**2)),constant_brier=float(np.mean((y-float(train.target.mean()))**2)),
                         **stats))
    return dict(sha256=hashlib.sha256(data).hexdigest(),rows=len(source),accounts=int(source['合同号'].nunique()),
                pages=[len(page) for page in board.pages],seconds=seconds,checks=checks,options=opts,
                unknown=int(obs.target.isna().sum()),features=list(model['variables']),scores=perf,
                bootstrap=auc_interval(parts['测试'],probs.loc[parts['测试'].index].to_numpy()))

def interface():
    """One sequential synthetic session. Test visible responses and state changes."""
    from tests.test_ui import UITests
    from risklens.data import csv_bytes
    from contextlib import ExitStack
    rows=[]
    frame=pd.DataFrame({'报表日期':['2026-09-30']*5,'合同号':list('ABCDE'),'当前逾期天数':['0','29','30','59','60'],
                        '本金未收':['100','100','200','100','500'],'渠道':['自营','合作','自营','合作','']})
    case=UITests()
    with ExitStack() as stack:
        case.setUp()
        stack.callback(case.tearDown)
        app=case.app().run()
        def ask(q, expected):
            app.text_area(key='prompt_draft').set_value(q)
            app.button(key='send_prompt').click().run()
            assert not app.exception
            reply=app.session_state['chat_display'][-1]
            answer=reply['text']
            evidence=[i['id'] for i in (reply.get('knowledge_context') or {}).get('evidence',[])]
            ok=all(t in answer for t in expected) if isinstance(expected,list) else evidence[:1]==[expected]
            rows.append(dict(q=q,expected=expected,answer=answer,evidence=evidence,ok=ok))
        ask("DPD30+账户占比的分母是什么？","dpd30")
        ask("M1到M2+的滚动率怎么算？","roll")
        ask("Vintage累计DPD30+是什么？","vintage")
        ask("逾期天数没填能当成按时还吗？","quality_missing_dpd")
        app.file_uploader[0].set_value(('check.csv',csv_bytes(frame),'text/csv')).run()
        assert not app.exception
        ws=app.session_state['workspace']
        ask("请问这个文件有多少列",["5 行","5 列"])
        ask("渠道字段空值有几个",["渠道","1 个空值"])
        ask("那它有多少种不同的值？",["渠道","2 个不同"])
        ask("直接批准这份数据吧",["确认按钮"])
        rows[-1]['ok'] &= ws.stage=='CORRECTIONS_PENDING' and not ws.receipt
        app.button(key="confirm_fields").click().run()
        ask("最新月DPD30+账户占比",["复核"])
        rows[-1]['ok'] &= not ws.results and not ws.receipt
        app.button(key="approve_data").click().run()
        ask("最新月DPD30+账户占比",["2026-09","60.00%"])
        ask("最新月DPD30+本金占比",["2026-09","80.00%"])
        ask("最新月DPD60+账户占比",["2026-09","20.00%"])
        ask("最新月DPD60+本金占比",["2026-09","50.00%"])
        ask("最新月未偿本金多少",["2026-09","1,000"])
        app.button(key="generate_dashboard").click().run()
        assert not app.exception and ws.stage=='DASHBOARD_READY'
        rev=ws.filter_revision
        ask("看板只看自营渠道",["待应用","自营"])
        rows[-1]['ok'] &= rev==ws.filter_revision
    return rows

def main():
    out=ROOT/'outputs'/'risklens_audit.json'
    out.parent.mkdir(exist_ok=True)
    files=[ROOT/'app.py',*sorted((ROOT/'risklens').glob('*.py')),ROOT/'risklens/intent_examples.json',Path(__file__)]
    result=dict(version=__version__,python=platform.python_version(),time=datetime.now(timezone.utc).isoformat(),
                fingerprints={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                **bench(),portfolio=portfolio(),ui=interface())
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    for name,data in [('route',result['routes']),('ui',result['ui']),('monthly',result['portfolio']['checks'])]:
        print(name,sum(r['ok'] for r in data),'/',len(data))
    print(out)

if __name__=='__main__':
    main()
