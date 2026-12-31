"""Exercise the synthetic five-page flow against an isolated local Streamlit server."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
import urllib.request
from urllib.parse import urljoin


ROOT=Path(__file__).resolve().parents[1]

def nodes(tree):
    yield tree
    for child in tree.get("children",[]):
        yield from nodes(child)

def verify(base):
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with local.open(base+"_stcore/agent/openapi.json",timeout=8) as response:
        schema=json.load(response)
    assert schema["info"]["x-streamlit-agent-api"]=="available"
    sid=None;records=[];last=None
    steps=[{}, {"trigger":{"key":"load_demo"}}, {"trigger":{"key":"confirm_fields"}},
           {"trigger":{"key":"approve_data"}}, {"trigger":{"key":"generate_dashboard"}},
           {"page":"dashboard"},
           *[{"widget_state":{"portfolio_sections":name}} for name in ("客群与渠道","逾期迁移","催收与回收","放款批次 Vintage")],
           {"widget_state":{"knowledge_question":"DPD30+ 本金占比的分母是什么？"}},
           {"trigger":{"key":"search_definition"}},
           {"widget_state":{"knowledge_question":"本金未收是什么字段？"}}, {"trigger":{"key":"search_definition"}},
           {"widget_state":{"knowledge_question":"DPD缺失能填0吗？"}}, {"trigger":{"key":"search_definition"}},
           {"widget_state":{"knowledge_question":"五页看板设计思路"}}, {"trigger":{"key":"search_definition"}},
           {"page":"artifacts"}]
    steps[:1] = [{}, {"widget_state":{"terms_check":True,"privacy_check":True,"data_check":True}}, {"trigger":{"key":"terms_accept"}}]
    for index,step in enumerate(steps, start=-2):
        payload={**({"session_id":sid} if sid else {}),**step}
        request=urllib.request.Request(base+"_stcore/agent/interact",data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
        with local.open(request,timeout=45) as response:
            last=json.load(response)
        sid=last["session_id"]
        errors=[n.get("props") for n in nodes(last["tree"]) if n["type"] in ["error","exception"]]
        assert last["status"]=="ready" and not errors,errors
        if index==1:
            assert "本地规则体验" in json.dumps(last["tree"],ensure_ascii=False),"Refuse live-model demo validation"
        if index==5:
            from risklens.portfolio import TABS
            assert all(name in json.dumps(last["tree"],ensure_ascii=False) for name in TABS)
        if step.get("trigger",{}).get("key")=="search_definition":
            expected_id = {11:"dpd30_balance",13:"field_closing_principal_balance",15:"quality_missing_dpd",17:"dashboard_layout"}[index]
            assert expected_id in json.dumps(last["tree"],ensure_ascii=False)
        if 5 <= index <= 9:
            expected = ["月度资产质量汇总","渠道对比","迁移合同数","已分案合同分布","Vintage 三角表"][index-5]
            assert expected in json.dumps(last["tree"],ensure_ascii=False),expected
        records.append({"step":step.get("trigger",{}).get("key",step.get("page",step.get("widget_state",{}).get("portfolio_sections","initial"))),"status":last["status"],"errors":errors})
    download=next(n for n in nodes(last["tree"]) if n.get("key")=="evidence_html")
    url=download.get("props",{}).get("url") or download.get("data",{}).get("url")
    if not url:
        raise ValueError("Download URL not present: "+json.dumps(download,ensure_ascii=False))
    with local.open(urljoin(base,url),timeout=15) as response:
        content=response.read()
        assert "html" in response.headers.get("Content-Type","")
    text=content.decode("utf-8")
    assert "Plotly.newPlot" in text and text.count('role="tabpanel"') == 5 and "批准文件" in text and "数据版本" in text
    destination=ROOT/"outputs"/"RiskLens_五页贷后风控看板.html"
    destination.write_bytes(content)
    result={"mode":"live localhost with synthetic data and deterministic retrieval", "steps":records,"html_http_verified":True,
            "html_bytes":len(content),"html_file":str(destination),"browser_download_event_verified":False}
    (ROOT/"outputs"/"ui_verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False,indent=2))

def main():
    sys.path.insert(0,str(ROOT))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}/"
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    command = [sys.executable,"-m","streamlit","run","app.py","--server.address=127.0.0.1",
               f"--server.port={port}","--server.headless=true","--server.enableAgentApi=true"]
    with subprocess.Popen(command,cwd=ROOT,env={**os.environ, "NEON_DATABASE_URL":""}) as server:
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError("测试服务提前退出")
                try:
                    with local.open(base+"_stcore/health",timeout=1) as r:
                        if r.read()==b"ok":break
                except OSError:
                    time.sleep(.25)
            verify(base)
        finally:
            server.terminate()
            server.wait(timeout=15)


if __name__=="__main__":main()
