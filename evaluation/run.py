"""Repeatable offline regression report. Never makes paid model requests.
Run from the project root: python -m evaluation.run
This reports regression pass rates, NOT real-model Agent success/hallucination rates.
"""
import json,sys,time,unittest,platform,importlib.metadata
from datetime import datetime,timezone
from pathlib import Path

class MeasuredResult(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.cases=[];self.started={}
    def startTest(self,test):
        self.started[test.id()]=time.perf_counter();super().startTest(test)
    def record(self,test,status,reason=None):
        self.cases.append({"case":test.id(),"status":status,"elapsed_ms":round((time.perf_counter()-self.started.get(test.id(),time.perf_counter()))*1000,2),"reason":reason})
    def addSuccess(self,test):self.record(test,"passed");super().addSuccess(test)
    def addSkip(self,test,reason):self.record(test,"skipped",reason);super().addSkip(test,reason)
    def addFailure(self,test,err):self.record(test,"failed",err[0].__name__);super().addFailure(test,err)
    def addError(self,test,err):self.record(test,"error",err[0].__name__);super().addError(test,err)

def main():
    root=Path(__file__).resolve().parents[1]
    loader=unittest.TestLoader();suite=loader.discover(str(root/"tests"),top_level_dir=str(root))
    suite.addTests(loader.loadTestsFromName("test_core"))
    result=unittest.TextTestRunner(verbosity=1,resultclass=MeasuredResult).run(suite)
    packages={}
    for name in ["streamlit","pandas","plotly","openai","pydantic","openpyxl","langgraph","fastapi"]:
        try:packages[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:packages[name]="not installed"
    passed=sum(c["status"]=="passed" for c in result.cases);executed=result.testsRun-len(result.skipped)
    from risklens import __version__
    report={"generated_at":datetime.now(timezone.utc).isoformat(),"version":__version__,"mode":"offline deterministic + mocked SDK protocol + Streamlit AppTest",
        "python":platform.python_version(),"packages":packages,"total":result.testsRun,"passed":passed,"skipped":len(result.skipped),
        "failed":len(result.failures),"errors":len(result.errors),"executed_pass_rate":passed/executed if executed else None,
        "real_model_task_success_rate":None,"real_model_hallucination_rate":None,"real_browser_verified":False,
        "limitations":["No paid model calls; mocked protocol is not model quality evaluation.","AppTest uses an inert event-loop test dependency due to restricted loopback sockets.","Optional missing-dependency tests are skipped, not passed."],"cases":result.cases}
    dest=root/"outputs"/"evaluation.json";dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Report: outputs/evaluation.json; {passed}/{executed} executed tests passed; {len(result.skipped)} skipped")
    return 0 if result.wasSuccessful() else 1
if __name__=="__main__":sys.exit(main())
