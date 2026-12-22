"""Offline tests for both conversation skills and their data boundaries."""
from io import BytesIO
import json
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from risklens import skill_report, scorecard, score_apply
from risklens.skill_view import detect_skill


class SkillTests(unittest.TestCase):
    def test_group_risk_and_contribution_use_same_row(self):
        frame=pd.DataFrame({"month":["2026-11"]*5,"account_id":list("abcde"),
                            "channel":["甲","甲","甲","甲","乙"],"closing_dpd":[30,60,0,0,40]})
        opts=dict(end="2026-11",span="最近一个月",kind="月度报告",
                  fmt="HTML",stages=[],dimensions=["channel"],chapters=skill_report.CHAPTERS[7:9])
        scope = skill_report.check(frame, opts)
        self.assertEqual(scope.splitlines()[0], "月度报告 · HTML")
        result=skill_report.generate(frame,opts,scope)
        for _,note,_ in result["sections"]:
            self.assertIn("「甲」",note)
            self.assertIn("66.67%",note)
            self.assertIn("50.00%",note)

    def test_chapter_04(self):
        dpd = pd.Series([0, 1, 30, 31, 60, 61, 90, 91, 120, 121, 150, 151, 180, 181, None])
        stages = skill_report.stage_no(dpd)
        self.assertEqual(stages.dropna().tolist(), [0,1,1,2,2,3,3,4,4,5,5,6,6,7])
        self.assertTrue(pd.isna(stages.iloc[-1]))
        frame = pd.DataFrame({"month":["2026-01"]*2+["2026-03"]*2+["2026-04"]*4,
                              "account_id":list("cdababcd"), "closing_dpd":[20,10,5,30,0,31,90,None]})
        note, table = skill_report.stage_table(frame, "2026-04")
        self.assertEqual(table["阶段"].tolist(),skill_report.STAGES)
        self.assertEqual(table["期初可配对"].sum(),2)
        self.assertEqual(table.iloc[1,-1],"50.00%")
        self.assertEqual(table.iloc[1,-2],"50.00%")
        self.assertEqual(table.iloc[1,-3],"50.00%")
        self.assertEqual(table.iloc[0,2],"33.33%")
        self.assertIn("缺失 1",note)

    def test_future_is_never_a_feature(self):
        opts = dict(group="月末 M1", target="恢复正常", lookback=2, horizon=1)
        frame = pd.DataFrame({"month":["2026-01","2026-02","2026-03","2026-05"],
                              "account_id":["A"]*4,"closing_dpd":[0,5,0,10],"arrears":[0,2,0,2]})
        before, x = scorecard.samples(frame,opts)
        frame.loc[2, ["closing_dpd","arrears"]] = [35, 99]
        after, y = scorecard.samples(frame,opts)
        pd.testing.assert_frame_equal(x,y)
        self.assertEqual(before.target.tolist(),[1])
        self.assertEqual(after.target.tolist(),[0])
        frame.loc[2,"closing_dpd"] = None
        self.assertTrue(scorecard.samples(frame,opts)[0].target.isna().all())
        with self.assertRaises(ValueError):
            scorecard.check(frame,opts)

    def test_reusable_model(self):
        rng = np.random.default_rng(6)
        df = pd.DataFrame({"month":np.tile(pd.period_range("2025-01", periods=10, freq="M").astype(str),120),
                           "account_id":np.repeat(range(120),10),"closing_dpd":rng.integers(0,3,1200)})
        opts = dict(group="月末 M1", target="恢复正常", lookback=3, horizon=1,
                    bins=scorecard.METHODS[0], direction="高分低风险", extras=scorecard.EXTRAS)
        output = scorecard.generate(df,opts,scorecard.check(df,opts))
        files = output["files"]
        model = json.loads(files["scorecard.json"])
        actual = score_apply.score(df,model)
        expected = pd.read_excel(BytesIO(files["评分明细.xlsx"]))
        np.testing.assert_allclose(actual["概率"],expected["概率"])
        np.testing.assert_array_equal(actual["评分"],expected["评分"])
        for key in ("C卡建模报告.docx","C卡规则与评估.xlsx"):
            with ZipFile(BytesIO(files[key])) as z:
                self.assertIsNone(z.testzip())
                for name in z.namelist():
                    if name.endswith(".xml"):
                        ElementTree.fromstring(z.read(name))
        book = load_workbook(BytesIO(files["C卡规则与评估.xlsx"]),read_only=True)
        self.assertIn("测试 ROC", book.sheetnames)
        book.close()

    def test_intent(self):
        self.assertEqual(detect_skill("帮我生成贷后风控分析报告"), "report")
        self.assertEqual(detect_skill("请生成 C 卡"), "card")
        self.assertIsNone(detect_skill("C卡怎么做？"))
