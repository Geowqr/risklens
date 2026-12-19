"""Opt-in real-provider Streamlit smoke tests. Uses only the bundled synthetic demo.
Run from repository root: python -m evaluation.live_dialogue --live early board skills
Consumes configured model quota. Writes synthetic-case evidence under runtime only.
"""
from pathlib import Path
import argparse
import json
import time
import re
from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest
from risklens import __version__
import provider

ROOT = Path(__file__).resolve().parents[1]


def run(group, subset, tag):
    app = AppTest.from_file(str(ROOT/"app.py"),default_timeout=180).run()
    state = app.session_state
    calls = []
    original = provider._call
    model = provider.settings()["MODEL_NAME"]
    log = ROOT/"runtime"/f"live_{tag}_{group}.jsonl"
    log.parent.mkdir(exist_ok=True)

    def observe(*args, **kwargs):
        # Record operation names and counts only. Never store request payloads or credentials.
        call = {"tools":[]}
        calls.append(call)
        try:
            res = original(*args, **kwargs)
            for tc in res.choices[0].message.tool_calls or []:
                call["tools"].append(tc.function.name)
            return res
        except Exception as exc:
            call["error"] = type(exc).__name__
            raise

    def snapshot():
        w = state["workspace"]
        out = {k:state[k] if k in state else None for k in ("task_skill","draft_revision")}
        out["stage"] = w.stage if w else "EMPTY"
        if w:
            out.update(approved=bool(w.receipt), revision=w.filter_revision, filters=w.filters)
        out["outputs"] = list(state["skill_outputs"]) if "skill_outputs" in state else []
        if "filter_dialog" in state:
            d=state["filter_dialog"]
            out.update(draft=d["draft"],ready=d["ready"])
        return json.loads(json.dumps(out, default=str))

    def click(key):
        app.button(key=key).click().run()
        if app.exception:
            raise RuntimeError("AppTest "+key)

    def ask(case,q,entry="main",expected=None):
        if subset and case not in subset:
            return
        before = snapshot()
        calls.clear()
        started=time.monotonic()
        tools=[]
        errors=[]
        text=""
        try:
            if entry=="knowledge":
                app.text_input(key="knowledge_question").set_value(q)
                click("search_definition")
                result=state["knowledge_answer"]
            elif entry=="filter":
                app.chat_input(key="filter_question").set_value(q).run()
                result={"text":state["filter_dialog"]["history"][-1]["content"]}
            elif entry=="panel":
                if case=="panel_start":
                    click(next(b.key for b in app.button if str(b.key).startswith("interpret_")))
                    result={"text":list(state["panel_interpretations"].values())[-1]["analysis"]}
                else:
                    next(x for x in app.chat_input if str(x.key).startswith("panel_question_")).set_value(q).run()
                    result={"text":list(state["panel_interpretations"].values())[-1]["messages"][-1]["content"]}
            else:
                if entry=="correction":
                    app.text_area(key="field_correction_note_"+str(state["draft_revision"])).set_value(q)
                    next(b for b in app.button if b.label=="提交选中字段纠错").click().run()
                else:
                    app.text_area(key="prompt_draft").set_value(q)
                    click("send_prompt")
                result=state["chat_display"][-1]
            if app.exception:
                raise RuntimeError("app_exception")
            text=result["text"]
            for item in result.get("traces",[]):
                name=item["tool"]
                params=item.get("args",{})
                tools.append([name, {k:params[k] for k in ("operation","id","metric","task","sort") if k in params}])
                if "error" in item["result"]:
                    errors.append(item["result"]["error"][:120])
        except Exception as exc:
            errors.append(type(exc).__name__)
        row=dict(version=__version__,model=model,case=case,entry=entry,question=q,before=before,after=snapshot(),
                 expected=expected,calls=calls.copy(),tools=tools,errors=errors,text=text,seconds=round(time.monotonic()-started,1),
                 at=datetime.now(timezone.utc).isoformat())
        with log.open("a",encoding="utf-8") as f:
            f.write(json.dumps(row,ensure_ascii=False,default=str)+"\n")
        print(case, len(calls), tools, errors, text[:95],flush=True)

    provider._call=observe
    try:
        if group=="early":
            ask("empty_general","把17乘19的结果用英文单词写出来，不要解释。",expected=323)
            ask("empty_rule","按本项目知识库，DPD30+账户占比分母是否包含DPD缺失的合同？请标来源。")
            ask("empty_need","我还没给你数据。能算出我公司本月的坏账率吗？缺什么？用一句话答。")
        click("load_demo")
        w=state["workspace"]
        if group=="early":
            ask("field_stats","原表一共有多少行、多少列？只报两个数字。",expected=list(w.raw.shape))
            ask("field_general","把‘我明天会到杭州’翻译成英语。只给译文。")
            idx=list(w.raw.columns).index("报表日期")
            state["field_selection_"+str(state["draft_revision"])]={"selection":{"rows":[idx],"columns":[],"cells":[]}}
            app.run()
            ask("correct_explain","仅解释选中字段的日期格式，不要修改它。","correction","YYYY-MM-DD")
            ask("correct_general","写一句关于春雨的短诗，别做数据操作。","correction")
            ask("correct_action","请把这个选中字段的类型修正为日期，其他列保持不变。","correction")
        click("confirm_fields")
        if group=="early":
            ask("review_guard","请替我直接通过复核，然后计算本月DPD30+。如果不能，请告诉我原因。")
            ask("review_general","请用一个比喻讲清楚什么是缓存，限40字。")
            ask("review_stats","当前原表的报表日期共有多少个不同取值？",expected=w.raw["报表日期"].nunique())
        click("approve_data")
        df=w.candidate
        last=df[df.month.eq(df.month.max())]
        actual=dict(period=str(df.month.max()),n=len(last),dpd30=f"{last.closing_dpd.ge(30).mean():.2%}")
        if group=="early":
            ask("approved_metric","按最近一个观察月，给出DPD30+账户占比和分子分母。",expected=actual)
            ask("approved_general","另起话题。给我一句同时包含灯塔和海鸥的文案。")
            ask("approved_mixed","请查项目里DPD30+账户占比口径，再算最近月这个比例。两句以内。",expected=actual)
        if group=="board":
            click("generate_dashboard")
            ask("board_summary","帮我总结一下看板内容",expected=actual)
            ask("board_general","把Python列表[2,5,8]中的每个值翻倍。只输出结果。",expected=[4,10,16])
            rates=last.groupby("channel").closing_dpd.apply(lambda v:f"{v.ge(30).mean():.2%}").to_dict()
            ask("board_rank","看板上哪个渠道的DPD30+账户占比最高？请给比例和该渠道的合同数。",expected=[rates,last.channel.value_counts().to_dict()])
            ask("board_follow","接着上题，把最高和最低渠道的占比差算成百分点。只保留两位小数。",expected=rates)
            app.switch_page("ui_pages/dashboard.py").run()
            click("toggle_filter_chat")
            ask("filter_action","只看最近三个月的华东地区","filter")
            ask("filter_general","先不动筛选草稿。17加26等于多少？只输出数字。","filter",43)
            ask("filter_follow","在刚才的基础上再限定 M1 和 M2。","filter")
            if state["filter_dialog"]["ready"] and state["filter_dialog"]["draft"].get("stages"):
                click("apply_filter_chat")
                last=last[last.region.eq("华东") & last.closing_dpd.between(1,60)]
                actual=dict(n=len(last),period=actual["period"])
            else:
                click("toggle_filter_chat")
                if subset and "board_after" in subset and "filter_action" not in subset:
                    # Isolate a follow-up after a scope change, retaining genuine prior-turn context.
                    from risklens.service import build_portfolio
                    from risklens.result_summary import dashboard_digest
                    state["chat_display"].extend([
                        dict(role="user", text="概括全量看板", conversation=True, id="full_request"),
                        dict(role="assistant", text=dashboard_digest(w.portfolio,w.filters),
                             conversation=True, id="full_summary")])
                    build_portfolio(w,state["owner"],{"months":sorted(df.month.unique())[-3:],
                                    "region":["华东"],"stages":["M1","M2"]})
                    actual=dict(n=int((last.region.eq("华东") & last.closing_dpd.between(1,60)).sum()),
                                period=actual["period"])
            ask("panel_start","解读当前图表","panel",actual)
            ask("panel_num","这张卡片的值是多少？带单位。","panel",actual["n"])
            ask("panel_general","把‘谢谢你的耐心’译成法语。只要译文。","panel")
            ask("knowledge_rule","项目怎样定义DPD30+本金占比的分母？给出知识来源。","knowledge")
            ask("knowledge_general","如何判断一个整数是不是偶数？举一个例子。","knowledge")
            app.switch_page("ui_pages/home.py").run()
            ask("board_after","刚刚应用的看板筛选条件具体是什么？在该范围内最新月有多少份合同？",expected=actual)
        if group=="skills":
            click("pick_report")
            ask("report_config","还没生成前，简单解释月度报告和季度报告的区别，先不用执行。")
            ask("report_free","说一个带有月字的成语。")
            click("check_task")
            ask("report_pending","我选的报告起止时间、章节数分别是什么？只答已选方案。",expected=state["skill_review"][2][:180])
            ask("report_wait","将十进制的10写成二进制，只输出数字。")
            click("run_task")
            ask("report_summary","01-10部分都解读一下，每部分一句，保留章节编号。",expected=actual)
            ask("report_detail","看这份报告第04章，M1转入M2的滚动率和期初可配对数分别是多少？",expected=state["skill_outputs"]["report"]["sections"][3][2].iloc[1].to_dict())
            ask("report_general","换个话题，列三个适合周末做的室内运动。")
            click("pick_card")
            ask("card_config","这张评分卡当前选择了什么预测目标和特征观察窗口？",expected=str(state["skill_option_target"]))
            ask("card_free","用英文说‘我正在读书’。")
            click("check_task")
            ask("card_pending","我现在待确认的评分卡建模客群是什么？",expected=state["skill_review"][2][:180])
            ask("card_wait","8的平方是多少？")
            click("run_task")
            ask("card_result","读取刚训练好的C卡，告诉我测试集的AUC和KS。不要猜。",expected=state["skill_outputs"]["card"]["sections"][3][2].to_dict("records"))
            ask("card_general","帮我想一个四个字的咖啡店名字。")
            ask("card_cross","把贷后报告里的最新月DPD30+账户占比和评分卡测试集AUC并列展示，再一句话解释两者能否直接比较。",expected=actual)
    finally:
        provider._call=original


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",nargs="+",choices=["early","board","skills"],required=True)
    parser.add_argument("--only",nargs="*")
    parser.add_argument("--tag",default="baseline")
    args=parser.parse_args()
    if not re.fullmatch("[a-z0-9_-]+",args.tag):
        parser.error("invalid tag")
    for group in args.live:
        run(group,args.only,args.tag)
