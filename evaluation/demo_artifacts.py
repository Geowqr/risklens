"""Export the FIXED synthetic fixture for delivery review, without calling any model.
The confirmations below are test-fixture setup, never a production auto-approval path.
"""
import json
from pathlib import Path
from risklens.data import read_upload
from risklens.workflow import Workspace
from risklens.service import build_analysis
from risklens.exports import excel,summary,snapshot

def main():
    root=Path(__file__).resolve().parents[1]
    data=root/"evaluation"/"fixtures"/"account_demo.csv"
    raw=read_upload(data.read_bytes(),data.name)
    targets=["account_id","customer_id","month","opening_dpd","closing_dpd","closing_principal_balance","channel","region","age"]
    plan={"columns":[{"source":f"c{i}","target":t,"scale":10000 if i==5 else 1,"missing":"unknown" if t=="region" else "keep"} for i,t in enumerate(targets)],"cohort_confirmed":True}
    ws=Workspace(raw,"synthetic-fixture-only")
    ws.confirm_plan(plan,"synthetic-fixture-only")
    ws.approve(ws.artifact_id,ws.file_hash,"synthetic-fixture-only",accepted=True)
    build_analysis(ws,"synthetic-fixture-only","固定合成样例预览","risk_overview",use_model=False)
    folder=root/"outputs"/"synthetic_demo";folder.mkdir(parents=True,exist_ok=True)
    (folder/"risklens_corrected.csv").write_bytes(ws.corrected_bytes)
    (folder/"risklens_corrections.json").write_text(json.dumps(ws.report,ensure_ascii=False,indent=2),encoding="utf-8")
    (folder/"risklens_corrected.xlsx").write_bytes(excel(ws,ws.owner,True))
    (folder/"risklens_results.xlsx").write_bytes(excel(ws,ws.owner))
    (folder/"risklens_summary.md").write_text(summary(ws,ws.owner),encoding="utf-8")
    (folder/"risklens_dashboard.html").write_bytes(snapshot(ws,ws.owner))
    (folder/"README.md").write_text("# 合成样例产物\n\n仅4条合成账户、3名合成客户；非真实用户资料。使用确定性兼容规划，无真实模型调用。两次确认在本脚本中仅用于固定测试夹具；生产UI必须由用户逐次确认。\n\nDPD30+账户占比50%，DPD60+账户占比25%，本金40,000元，M1占比50%，M2占比25%，月初M1→月末M2+为0/3。\n\nHTML为离线看板快照；主应用仍从空白上传页进入。\n",encoding="utf-8")
    print("Synthetic demo artifacts: outputs/synthetic_demo")
if __name__=="__main__":main()
