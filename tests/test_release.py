import io,json,unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
from risklens.data import read_upload,correct,profile,suggest_rules,suggest_model,csv_bytes,digest
from risklens.workflow import Workspace,HAS_LANGGRAPH
from risklens.metrics import compute,capabilities
from risklens.models import DashboardPlan
from risklens.planning import default_plan,validate_plan,execute_plan
from risklens.service import build_analysis
from risklens.chat import execute_tool,run_chat,context_packet
from risklens.exports import excel,snapshot,summary
from risklens.knowledge import answer
from risklens.runtime import claim_call

def raw():
    return pd.DataFrame({"用户ID":["001","002","003","004"],"客户编号":["C1","C1","C2","C3"],
        "统计账期":["2026-11"]*4,"月初逾期天数":["5","15","20","55"],
        "月末逾期日数":["0","29","30","60"],"剩余本金_万元":["1"]*4,
        "渠道":["A","A","B","B"],"地区":["华东","","华北","华南"],"年龄":["25","","31","40"]})
TARGETS=["account_id","customer_id","month","opening_dpd","closing_dpd","closing_principal_balance","channel","region","age"]
def plan():
    return {"columns":[{"source":f"c{i}","target":t,"scale":10000 if i==5 else 1,
        "missing":"unknown" if t=="region" else "keep"} for i,t in enumerate(TARGETS)],
        "cohort_confirmed":True}
def ready():
    w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner")
    w.approve(w.artifact_id,w.file_hash,"owner",accepted=True);return w
class CorrectionTests(unittest.TestCase):
    def test_upload_preserves_zeros(self):
        self.assertEqual(read_upload(csv_bytes(raw()),"a.csv").iloc[0,0],"001")
    def test_duplicate_headers_rejected(self):
        with self.assertRaises(ValueError):read_upload(b"id,id\n1,2","a.csv")
    def test_invalid_extension(self):
        with self.assertRaises(ValueError):read_upload(b"x","a.exe")
    def test_xlsx_formula_blocked(self):
        b=io.BytesIO()
        with pd.ExcelWriter(b,engine="openpyxl") as x:pd.DataFrame({"x":["=1+1"]}).to_excel(x,index=False)
        with self.assertRaises(ValueError):read_upload(b.getvalue(),"a.xlsx")
        b=io.BytesIO()
        with pd.ExcelWriter(b,engine="openpyxl") as x:pd.DataFrame({f"x{i}":["1"] for i in range(101)}).to_excel(x,index=False)
        with self.assertRaises(ValueError):read_upload(b.getvalue(),"wide.xlsx")
    def test_ambiguous_id_not_forced(self):
        self.assertEqual(suggest_rules(raw())[0]["target"],"")
    def test_profile_no_personal_rows(self):
        text=json.dumps(profile(raw()),ensure_ascii=False)
        self.assertNotIn("C1",text);self.assertNotIn("华东",text)
    def test_model_mapping_whitelist(self):
        def fake(*a,**k):return {"suggestions":[{"source":"c999","target":"account_id","reason":"x"}]}
        with self.assertRaises(ValueError):suggest_model(raw(),fake)
    def test_model_semantics_suggests(self):
        def fake(*a,**k):return {"suggestions":[{"source":"c0","target":"account_id","reason":"声明为账户号"}]}
        self.assertEqual(suggest_model(raw(),fake)[0]["target"],"account_id")
    def test_explicit_decisions_output(self):
        original=raw();result,report,issues=correct(original,plan())
        self.assertEqual(result.account_id.iloc[0],"001")
        self.assertEqual(result.closing_principal_balance.sum(),40000)
        self.assertEqual(result.region.iloc[1],"未知")
        self.assertTrue(pd.isna(result.age.iloc[1]))
        self.assertEqual(original.iloc[1,7],"");self.assertEqual(report["excluded_rows"],0)
    def test_customer_id_not_synthesized(self):
        r=raw();r.iloc[0,0]=""
        with self.assertRaises(ValueError):correct(r,plan())
    def test_row_exclusion_audited(self):
        r=raw();r.iloc[0,0]="";p=plan();p["columns"][0]["missing"]="exclude"
        f,rep,issue=correct(r,p)
        self.assertEqual(len(f),3);self.assertEqual(rep["excluded_rows"],1);self.assertEqual(len(issue),1)
    def test_duplicate_key_rejected(self):
        r=raw();r.iloc[1,0]="001"
        with self.assertRaises(ValueError):correct(r,plan())
    def test_special_dpd_not_normal(self):
        r=raw();r.iloc[0,4]="999"
        with self.assertRaises(ValueError):correct(r,plan())
        p=plan();p["columns"][4]["special_missing"]=True
        f,_,_=correct(r,p);self.assertTrue(pd.isna(f.closing_dpd.iloc[0]))
    def test_no_decision_no_changes(self):
        p=plan();p["cohort_confirmed"]=False
        with self.assertRaises(ValueError):correct(raw(),p)
class GateTests(unittest.TestCase):
    def test_first_confirmation_not_approval(self):
        w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner")
        self.assertIsNotNone(w.corrected_bytes);self.assertIsNone(w.receipt)
        with self.assertRaises(ValueError):w.calculate({"metric":"dpd30plus_count_rate"},"owner")
    def test_explicit_review_required(self):
        w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner")
        with self.assertRaises(ValueError):w.approve(w.artifact_id,w.file_hash,"owner")
    def test_stale_artifact_cannot_approve(self):
        w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner");old=w.artifact_id
        w.reject("owner");w.confirm_plan(plan(),"owner")
        with self.assertRaises(ValueError):w.approve(old,w.file_hash,"owner",accepted=True)
    def test_foreign_owner_rejected(self):
        w=ready()
        with self.assertRaises(ValueError):w.calculate({"metric":"account_count"},"other")
        with self.assertRaises(ValueError):excel(w,"other",True)
    def test_mutation_invalidates_receipt(self):
        w=ready();w.candidate.loc[0,"closing_dpd"]=90
        with self.assertRaises(ValueError):w.approved_frame("owner")
    def test_file_mutation_invalidates(self):
        w=ready();w.corrected_bytes+=b"\n"
        with self.assertRaises(ValueError):w.approved_frame("owner")
    def test_duplicate_confirmation_no_second_output(self):
        w=Workspace(raw(),"owner");w.confirm_plan(plan(),"owner");content=w.corrected_bytes
        with self.assertRaises(ValueError):w.confirm_plan(plan(),"owner")
        self.assertEqual(w.corrected_bytes,content)
    def test_reject_clears_results(self):
        w=ready();build_analysis(w,"owner","risk","risk_overview");w.reject("owner")
        self.assertIsNone(w.receipt);self.assertEqual(w.results,{})
    def test_separate_sessions(self):
        a=ready();b=Workspace(raw(),"B")
        self.assertNotEqual(a.thread_id,b.thread_id)
        with self.assertRaises(ValueError):b.approved_frame("B")
    @unittest.skipUnless(HAS_LANGGRAPH,"LangGraph unavailable: dependency download blocked")
    def test_real_langgraph_both_interrupts(self):
        w=Workspace(raw(),"owner");self.assertTrue(w.graph.get_state(w.graph_config).next)
        w.confirm_plan(plan(),"owner");self.assertEqual(w.stage,"REVIEW_PENDING")
        w.approve(w.artifact_id,w.file_hash,"owner",True);self.assertEqual(w.stage,"DATA_APPROVED")
class MetricTests(unittest.TestCase):
    def test_dpd_thresholds_and_balance(self):
        w=ready()
        for metric,expected in [("dpd30plus_count_rate",.5),("dpd60plus_count_rate",.25),("dpd30plus_balance_rate",.5),("m1_share",.5),("m2_share",.25)]:
            self.assertAlmostEqual(w.calculate({"metric":metric},"owner")["rows"][0]["value"],expected)
    def test_customer_vs_account(self):
        w=ready()
        self.assertEqual(w.calculate({"metric":"customer_count"},"owner")["rows"][0]["value"],3)
        self.assertEqual(w.calculate({"metric":"account_count"},"owner")["rows"][0]["value"],4)
    def test_unknown_in_fixed_cohort(self):
        w=ready();f=w.approved_frame("owner");f["opening_dpd"]=5;f["closing_dpd"]=[0,15,35,float("nan")]
        r=compute(f,{"metric":"m1_to_m2plus_rate"});self.assertAlmostEqual(r["rows"][0]["value"],.25);self.assertEqual(r["rows"][0]["coverage"],.75)
        matrix=compute(f,{"metric":"migration_matrix"})["rows"];self.assertAlmostEqual(sum(x["value"] for x in matrix),1)
        self.assertIn("Unknown",[x["to_bucket"] for x in matrix])
    def test_zero_denominator(self):
        f=ready().candidate.copy();f.opening_dpd=0
        self.assertIsNone(compute(f,{"metric":"m1_to_m2plus_rate"})["rows"][0]["value"])
    def test_no_total_recovery_fabrication(self):
        self.assertNotIn("m2_recovery_rate",capabilities(ready().candidate)["available"])
    def test_currency_conflict_disables_money(self):
        f=ready().candidate.copy();f.loc[0,"currency"]="USD"
        self.assertNotIn("dpd30plus_balance_rate",capabilities(f)["available"])
    def test_missing_month_no_bridge(self):
        f=ready().candidate.drop(columns=["opening_dpd"]);second=f.copy();second.month="2027-01"
        self.assertNotIn("migration_matrix",capabilities(pd.concat([f,second]))["available"])
    def test_lost_account_from_adjacent_snapshot(self):
        f=ready().candidate.drop(columns=["opening_dpd"]).copy();f.month="2026-10";f.closing_dpd=5
        now=f.iloc[:3].copy();now.month="2026-11";now.closing_dpd=[0,15,35]
        rows=compute(pd.concat([f,now]),{"metric":"m1_to_m2plus_rate","months":["2026-11"]})["rows"]
        self.assertEqual(rows[0]["denominator"],4);self.assertEqual(rows[0]["value"],.25)
    def test_profile_without_dpd(self):
        f=pd.DataFrame({"customer_id":["1","2"],"month":["2026-11"]*2,"region":["华东","华北"],"currency":["CNY"]*2})
        caps=capabilities(f);self.assertNotIn("dpd30plus_count_rate",caps["available"])
        self.assertEqual(default_plan(caps,"profile_summary").cards[0].metric,"profile_distribution")
    def test_unknown_metric_and_filter(self):
        w=ready()
        for p in [{"metric":"profit"},{"metric":"dpd30plus_count_rate","region":"不存在"},{"metric":"dpd30plus_count_rate","months":[]}]:
            with self.assertRaises(ValueError):w.calculate(p,"owner")
    def test_conflicting_profile_dimension_is_excluded_only_from_profile(self):
        f=ready().candidate.copy();f.loc[1,"region"]="华南"
        caps=capabilities(f)
        self.assertIn("region",caps["dimensions"])
        self.assertNotIn("region",caps["profile_dimensions"])
        p=default_plan(caps)
        self.assertFalse(any(c.metric=="profile_distribution" and c.group_by=="region" for c in p.cards))
        with self.assertRaises(ValueError):compute(f,{"metric":"profile_distribution","group_by":"region"})
class PlanningTests(unittest.TestCase):
    def test_model_plan_not_arbitrary_code(self):
        caps=capabilities(ready().candidate)
        with self.assertRaises(ValueError):validate_plan({"cards":[{"id":"x","metric":"profit","chart_type":"bar"}]},caps)
    def test_same_data_layout_reorder(self):
        w=ready();p=build_analysis(w,"owner","overview","risk_overview")
        self.assertTrue(w.cards);self.assertEqual(w.stage,"DASHBOARD_READY")
        self.assertIn("兼容",w.plan_source)
    def test_model_plan_real_contract(self):
        w=ready()
        def fake(*a,**k):return {"title":"模型组合","cards":[{"id":"m","metric":"dpd30plus_count_rate","chart_type":"kpi","span":6}]}
        build_analysis(w,"owner","x","risk_overview",True,fake)
        self.assertEqual(w.dashboard_plan.title,"模型组合");self.assertEqual(len(w.cards),1)
    def test_no_plan_before_review(self):
        w=Workspace(raw(),"owner")
        with self.assertRaises(ValueError):build_analysis(w,"owner","x","risk_overview")
    def test_skill_missing_dependency(self):
        w=ready();f=w.candidate.drop(columns=["opening_dpd"])
        with self.assertRaises(ValueError):default_plan(capabilities(f),"migration_review")
class ChatTests(unittest.TestCase):
    def test_context_no_raw_ids(self):
        w=ready();ctx=json.dumps(context_packet(w,"owner"),ensure_ascii=False)
        self.assertNotIn('"001"',ctx);self.assertNotIn('"C1"',ctx)
    def test_filters_inherit_and_clear(self):
        w=ready();execute_tool(w,"owner","query_metrics",{"metric":"dpd30plus_count_rate","channel":"A"})
        r=execute_tool(w,"owner","query_metrics",{"group_by":"region"})
        self.assertEqual(r["params"]["channel"],"A")
        r=execute_tool(w,"owner","query_metrics",{"channel":None});self.assertIsNone(r["params"]["channel"])
    def test_failure_does_not_overwrite_query(self):
        w=ready();execute_tool(w,"owner","query_metrics",{"metric":"dpd30plus_count_rate"});old=dict(w.last_query)
        with self.assertRaises(ValueError):execute_tool(w,"owner","query_metrics",{"metric":"profit"})
        self.assertEqual(w.last_query,old)
    def test_unsupported_tool(self):
        with self.assertRaises(ValueError):execute_tool(ready(),"owner","exec",{"code":"x"})
    def test_protocol_and_numbers(self):
        w=ready();calls=[]
        class Msg:
            def __init__(self,content=None,tools=None):self.content=content;self.tool_calls=tools
            def model_dump(self,**kwargs):
                out={"role":"assistant"}
                if self.content is not None:out["content"]=self.content
                if self.tool_calls:out["tool_calls"]=[{"id":t.id,"type":"function","function":{"name":t.function.name,"arguments":t.function.arguments}} for t in self.tool_calls]
                return out
        def fake(messages,tools=None,timeout=15):
            calls.append(1)
            if len(calls)==1:return SimpleNamespace(choices=[SimpleNamespace(message=Msg(tools=[SimpleNamespace(id="t1",function=SimpleNamespace(name="query_metrics",arguments='{"metric":"dpd30plus_count_rate"}'))]))])
            self.assertEqual(messages[-1]["tool_call_id"],"t1")
            return SimpleNamespace(choices=[SimpleNamespace(message=Msg(content="DPD30+为50%。"))])
        result=run_chat(w,"owner","查询DPD30+",fake);self.assertIn("50%",result["text"]);self.assertEqual(len(result["traces"]),1)
    def test_hallucinated_number_hidden(self):
        from risklens.chat import _safe_text
        w=ready();r=w.calculate({"metric":"dpd30plus_count_rate"},"owner")
        self.assertIn("隐藏",_safe_text("逾期率99.99%",[{"result":r}]))
class ExportTests(unittest.TestCase):
    def test_excel_and_summary_same_version(self):
        w=ready();build_analysis(w,"owner","risk","risk_overview")
        book=pd.ExcelFile(io.BytesIO(excel(w,"owner")));self.assertIn("版本与批准",book.sheet_names)
        self.assertIn(w.artifact_id,summary(w,"owner"))
    def test_html_snapshot(self):
        w=ready();build_analysis(w,"owner","risk","risk_overview")
        text=snapshot(w,"owner").decode();self.assertIn("Plotly.newPlot",text);self.assertIn(w.artifact_id,text)
    def test_formula_injection(self):
        data=csv_bytes(pd.DataFrame({"x":["=1+1","@evil","plain"]})).decode("utf-8-sig")
        self.assertIn("'=1+1",data);self.assertIn("'@evil",data)
        header=csv_bytes(pd.DataFrame({"=1+1":["safe"]})).decode("utf-8-sig")
        self.assertTrue(header.startswith("'=1+1"))
    def test_knowledge_refuses_and_cites(self):
        self.assertEqual(answer("这家客户明年会违约吗")["sources"],[])
        self.assertIn("dpd30",answer("DPD30分母")["sources"])
        with self.assertRaises(ValueError):answer("DPD30分母",lambda *a,**k:{"answer":"x","sources":["invented"]})
    def test_budget_is_persistent(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"budget.db"
            claim_call("test",path)
            with self.assertRaises(ValueError):claim_call("test",path)
if __name__=="__main__":unittest.main()
