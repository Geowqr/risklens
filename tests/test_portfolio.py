"""Business boundary cases for the fixed dashboard, preprocessing and retrieval."""
import unittest

import pandas as pd

from risklens.data import read_upload
from risklens.features import delinquency_rate, dpd_flags
from risklens.governance import SOURCE, SELECTED
from risklens.knowledge import answer, retrieve
from risklens.metrics import compute
from risklens.portfolio import build_report


def named(page, title):
    return next(p.data for p in page if p.title==title)


class PortfolioTests(unittest.TestCase):
    def test_age_time_calendar_matches_vintage_and_preserves_missing_coverage(self):
        from risklens.portfolio_view import chart, offline
        frame = pd.DataFrame({
            "month": ["2026-01","2026-01","2026-02","2026-02","2026-02","2026-03"],
            "account_id":list("ababc"+"c"), "origination_month":["2026-01"]*4+["2026-02"]*2,
            "closing_dpd":[30,0,0,0,0,35]})
        report = build_report(frame, {"months":["2026-02","2026-03"]})
        panel = next(p for p in report.pages[4] if p.kind == "age_time")
        view = panel.data.set_index(["观察月", "MOB"])
        self.assertEqual(set(panel.data["观察月"]), {"2026-02","2026-03"})
        self.assertEqual(view.loc[("2026-02",1),"累计DPD30+"], .5)
        self.assertEqual(view.loc[("2026-03",1),"累计DPD30+"], 1)
        self.assertTrue(pd.isna(view.loc[("2026-03",2),"累计DPD30+"]))
        trace = chart(panel).data[0]
        self.assertEqual(trace.type, "heatmap")
        self.assertEqual(trace.customdata[1,0].tolist(), ["2026-01", 2])
        self.assertIn("账龄—时间图", offline(report, "test", "demo").decode())

    def test_full_source_and_sensitive_columns(self):
        self.assertEqual(set(SOURCE),set(range(1,187)))
        data=pd.DataFrame([dict.fromkeys([v[1] for v in SOURCE.values()],"1")])
        clean=read_upload(data.to_csv(index=False).encode("utf8"),"report.csv")
        self.assertEqual(list(clean),[SOURCE[i][1] for i in SELECTED])
        self.assertEqual(clean.attrs["omitted_columns"],168)

    def test_rate_boundaries_and_common_calculations(self):
        frame=pd.DataFrame({"account_id":list("abcdefg"),"month":"2026-11","currency":"CNY",
                            "closing_dpd":[0,1,29,30,59,60,None],
                            "closing_principal_balance":[100,20,20,10,None,50,900]})
        from risklens.portfolio_view import display_table
        panel = next(p for p in build_report(frame).pages[0] if p.title=="月度资产质量汇总")
        shown = display_table(panel)
        self.assertNotIn("有效DPD合同数", shown.columns)
        self.assertEqual(shown.iloc[0]["合同数"], 7)
        self.assertEqual(shown.iloc[0]["逾期合同数"], 5)
        self.assertEqual(shown.iloc[0]["逾期账户率"], "83.33%")
        totals=panel.data.iloc[0]
        self.assertEqual(totals["有效DPD合同数"],6)
        for threshold,expected,exposure in [(1,5/6,.5),(30,3/6,.3),(60,1/6,.25)]:
            key=f"dpd{threshold}plus"
            self.assertEqual(delinquency_rate(frame,threshold).value,expected)
            self.assertEqual(compute(frame,{"metric":key+"_balance_rate"})["rows"][0]["value"],exposure)
            self.assertEqual(totals["逾期本金占比" if threshold==1 else f"DPD{threshold}+本金占比"],exposure)
        self.assertTrue(pd.isna(dpd_flags(frame.closing_dpd,30).iloc[-1]))
        zero=frame.assign(closing_principal_balance=0)
        self.assertIsNone(delinquency_rate(zero,30,True).value)

    def test_partial_schema_and_currency(self):
        frame=pd.DataFrame({"month":["2026-11"]*2,"account_id":["a","b"],"currency":["CNY","USD"],
                            "closing_principal_balance":[10,20],"closing_dpd":[10,31]})
        report=build_report(frame)
        self.assertEqual(len(report.pages),5)
        self.assertEqual(report.pages[1:],[[],[],[],[]])
        self.assertFalse(any("本金" in p.title for p in report.pages[0]))
        self.assertEqual(build_report(frame.drop(columns="account_id")).pages,[[] for _ in range(5)])

    def test_migration_missing_end_and_vintage_incomplete(self):
        frame=pd.DataFrame({"month":["2026-01"]*2+["2026-02","2026-03","2026-03"],
                            "account_id":["a","b","a","a","b"],"origination_month":"2026-01",
                            "currency":"CNY","closing_dpd":[1,2,30,0,0]})
        feb=build_report(frame,{"months":["2026-02"]})
        rates=named(feb.pages[2],"期初 → 期末迁移矩阵").set_index("期初层级")
        self.assertEqual(rates.loc["M1","未知"],.5)
        tri=named(build_report(frame).pages[4],"Vintage 三角表").iloc[0]
        self.assertEqual(tri["MOB0"],0)
        self.assertTrue(pd.isna(tri["MOB1"]) and pd.isna(tri["MOB2"]))
        frame.loc[len(frame)]=["2026-02","b","2026-01","CNY",0]
        tri=named(build_report(frame).pages[4],"Vintage 三角表").iloc[0]
        self.assertEqual(tri["MOB2"],.5)

    def test_collections_not_inferred_from_other_payments(self):
        frame=pd.DataFrame({"month":"2026-11","account_id":list("abcd"),"currency":"CNY",
                            "opening_dpd":[31,60,30,45],"opening_overdue_amount":[100,300,999,50],
                            "recovered_opening_overdue_amount":[10,90,0,None],
                            "assigned_date":["2026-10-01","2026-11-02",None,"2026-12-11"],
                            "promise":["是","否","是","是"]})
        page=build_report(frame).pages[3]
        self.assertEqual(named(page,"固定月初 M2 欠款回收率").iat[0,0],.25)
        self.assertEqual(named(page,"已分案合同承诺率").iat[0,0],.5)
        frame=frame.rename(columns={"recovered_opening_overdue_amount":"累计已收总额"})
        self.assertNotIn("固定月初 M2 欠款回收率",[p.title for p in build_report(frame).pages[3]])

    def test_knowledge_evidence_across_pages(self):
        for term,key in [("DPD30+本金占比","dpd30_balance"),("普通逾期率","dpd1"),
                         ("渠道逾期本金贡献率","contribution"),("恢复正常率","cure"),
                         ("已分案合同承诺率","promise"),("Vintage 批次覆盖率","coverage")]:
            hit=retrieve(term)[0]
            self.assertEqual(hit["id"],key)
            self.assertIn(key,answer(term)["sources"])
            self.assertTrue(all(hit[k] for k in ("fields","formula","handling","version")))
