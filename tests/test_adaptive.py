import unittest
import pandas as pd
from risklens.advisor import initial_draft,proposal_plan,advise_fields,optimize_prompt
from risklens.workflow import Workspace
from risklens.metrics import capabilities,compute
from risklens.planning import default_plan,validate_plan
from risklens.service import build_analysis
from risklens.exports import snapshot

def flexible_ready():
    raw=pd.DataFrame({"项目组":["甲","乙","甲","乙"],"支出":["10","20","30","40"],
                      "登记日期":["2026-10-01","2026-10-02","2026-11-01","2026-11-02"]})
    w=Workspace(raw,"owner");w.confirm_plan(proposal_plan(initial_draft(raw)),"owner")
    w.approve(w.artifact_id,w.file_hash,"owner",accepted=True)
    return w

class AdaptiveTests(unittest.TestCase):
    def test_unmapped_fields_need_no_synthetic_date_or_account(self):
        w=flexible_ready();df=w.approved_frame("owner")
        self.assertNotIn("month",df);self.assertNotIn("account_id",df)
        self.assertEqual(list(df.attrs["column_labels"].values()),list(w.raw))
        self.assertIn("generic.mean.1",capabilities(df)["available"])
        self.assertNotIn("dpd30plus_count_rate",capabilities(df)["available"])

    def test_aggregation_and_category_distribution_match_hand_calculation(self):
        df=flexible_ready().candidate
        r=compute(df,{"metric":"generic.mean.1","group_by":"source__c0"})
        self.assertEqual({v["group"]:v["value"] for v in r["rows"]},{"甲":20.,"乙":30.})
        r=compute(df,{"metric":"generic.distribution.0","group_by":"all"})
        self.assertEqual(sum(v["value"] for v in r["rows"]),4)

    def test_date_trend_uses_real_uploaded_dates(self):
        df=flexible_ready().candidate
        r=compute(df,{"metric":"generic.sum.1","group_by":"source__c2","chart_type":"line"})
        self.assertEqual([(v["group"],v["value"]) for v in r["rows"]],[("2026-10",30.),("2026-11",70.)])
        validate_plan({"cards":[{"id":"a","metric":"generic.sum.1","group_by":"source__c2","chart_type":"line"}]},capabilities(df))

    def test_cell_edits_are_version_bound_and_do_not_mutate_raw(self):
        raw=pd.DataFrame({"数值":["10","20"]});draft=initial_draft(raw)
        draft["cell_edits"]=[{"source":"c0","row":2,"old_value":"10","value":"12"}]
        w=Workspace(raw,"owner");w.confirm_plan(proposal_plan(draft),"owner")
        self.assertEqual(w.raw.iloc[0,0],"10");self.assertEqual(w.candidate.iloc[0,0],"12")
        self.assertIsNone(w.receipt)
        draft["cell_edits"][0]["old_value"]="bad"
        w=Workspace(raw,"owner")
        with self.assertRaises(ValueError):w.confirm_plan(proposal_plan(draft),"owner")

    def test_metadata_tampering_invalidates_approval(self):
        w=flexible_ready();w.candidate.attrs["column_kinds"]["source__c1"]="identifier"
        with self.assertRaises(ValueError):w.approved_frame("owner")

    def test_invalid_model_field_and_duplicate_targets_rejected(self):
        raw=pd.DataFrame({"甲":["1"],"乙":["2"]});draft=initial_draft(raw)
        for fields in [[{"source":"c100","meaning":"x","kind":"numeric"}],
                       [{"source":"c0","meaning":"x","kind":"numeric","target":"age"},{"source":"c1","meaning":"x","kind":"numeric","target":"age"}]]:
            with self.assertRaises(ValueError):advise_fields(raw,draft,"理解字段",lambda *a,**k:{"summary":"建议","fields":fields})

    def test_no_identifier_sums_or_executable_model_metrics(self):
        raw=pd.DataFrame({"客户编号":["001","002"]});w=Workspace(raw,"owner")
        w.confirm_plan(proposal_plan(initial_draft(raw)),"owner")
        self.assertFalse(any(k.startswith("generic.sum") for k in capabilities(w.candidate)["available"]))
        with self.assertRaises(ValueError):compute(w.candidate,{"metric":"generic.sum.__import__('os')","group_by":"all"})

    def test_all_missing_numeric_is_undefined_and_histogram_covers_valid_values(self):
        w=flexible_ready();df=w.candidate.copy();df["source__c1"]=["",None,"oops",""]
        df.attrs["column_kinds"]["source__c1"]="numeric"
        r=compute(df,{"metric":"generic.mean.1","group_by":"all"})
        self.assertIsNone(r["rows"][0]["value"]);self.assertEqual(r["rows"][0]["invalid"],1)
        df=w.candidate
        r=compute(df,{"metric":"generic.histogram.1","group_by":"all"})
        self.assertEqual(sum(v["value"] for v in r["rows"]),4)

    def test_llm_layout_is_validated_and_export_preserves_widths_and_explanations(self):
        w=flexible_ready()
        p={"title":"项目支出","description":"比较项目组与月度变化。","cards":[
            {"id":"n","metric":"generic.records","group_by":"all","chart_type":"kpi","span":6,"explanation":"确认样本覆盖"},
            {"id":"cost","metric":"generic.sum.1","group_by":"source__c2","chart_type":"line","span":12,"explanation":"查看登记月份趋势"}]}
        build_analysis(w,"owner","看项目支出","risk_overview",True,requester=lambda *a,**k:p)
        html=snapshot(w,"owner").decode()
        self.assertIn('class="span-6"',html);self.assertIn('class="span-12"',html)
        self.assertIn("查看登记月份趋势",html);self.assertIn("Plotly.newPlot",html)

    def test_prompt_editor_contract_does_not_return_thoughts(self):
        self.assertEqual(optimize_prompt("分析支出",lambda *a,**k:{"optimized_prompt":"按项目分析支出并说明范围。"}),"按项目分析支出并说明范围。")
        with self.assertRaises(ValueError):optimize_prompt("分析支出",lambda *a,**k:{"optimized_prompt":"x","thoughts":"hidden"})

    def test_grouped_kpi_and_fake_distribution_trends_are_rejected(self):
        w=flexible_ready()
        for args in [{"metric":"generic.mean.1","group_by":"source__c0","chart_type":"kpi"},
                     {"metric":"generic.distribution.0","group_by":"source__c2","chart_type":"line"}]:
            with self.assertRaises(ValueError):compute(w.candidate,args)
            with self.assertRaises(ValueError):validate_plan({"cards":[{"id":"bad",**args}]},capabilities(w.candidate))

    def test_model_layout_repairs_contract_once_before_publishing(self):
        w=flexible_ready();calls=[]
        bad={"cards":[{"id":"d","metric":"generic.distribution.0","group_by":"source__c0","chart_type":"bar"}]}
        good={"cards":[{"id":"d","metric":"generic.distribution.0","group_by":"all","chart_type":"bar"}]}
        def respond(*args,**kwargs):
            calls.append(kwargs["prompt_version"])
            return bad if len(calls)==1 else good
        build_analysis(w,"owner","类别分布","risk_overview",True,requester=respond)
        self.assertEqual(calls,["dashboard-v1","dashboard-repair-v1"])
        self.assertEqual(w.dashboard_plan.cards[0].group_by,"all")
        prior=w.dashboard_plan.model_dump();calls.clear()
        with self.assertRaises(ValueError):build_analysis(w,"owner","x","risk_overview",True,requester=lambda *a,**k:(calls.append(1) or bad))
        self.assertEqual(len(calls),2);self.assertEqual(w.dashboard_plan.model_dump(),prior)
