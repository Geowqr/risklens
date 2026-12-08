"""Check a temporary, model-disabled localhost instance and its HTML response.

Start the instance with provider.settings patched to an empty API key. This
script refuses to proceed unless the demo explicitly reports local rule mode.
"""
import json
from pathlib import Path
import urllib.request
from urllib.parse import urljoin

BASE="http://127.0.0.1:8765/"
ROOT=Path(__file__).resolve().parents[1]

def nodes(tree):
    yield tree
    for child in tree.get("children",[]):
        yield from nodes(child)

def main():
    with urllib.request.urlopen(BASE+"_stcore/agent/openapi.json",timeout=8) as response:
        schema=json.load(response)
    assert schema["info"]["x-streamlit-agent-api"]=="available"
    sid=None;records=[];last=None
    steps=[{}, {"trigger":{"key":"load_demo"}}, {"trigger":{"key":"confirm_fields"}},
           {"trigger":{"key":"approve_data"}}, {"trigger":{"key":"generate_dashboard"}},
           {"page":"dashboard"}, {"page":"artifacts"}]
    for index,step in enumerate(steps):
        payload={**({"session_id":sid} if sid else {}),**step}
        request=urllib.request.Request(BASE+"_stcore/agent/interact",data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(request,timeout=45) as response:
            last=json.load(response)
        sid=last["session_id"]
        errors=[n.get("props") for n in nodes(last["tree"]) if n["type"] in ["error","exception"]]
        assert last["status"]=="ready" and not errors,errors
        if index==1:
            assert "本地规则体验" in json.dumps(last["tree"],ensure_ascii=False),"Refuse live-model demo validation"
        records.append({"step":step.get("trigger",{}).get("key",step.get("page","initial")),"status":last["status"],"errors":errors})
    download=next(n for n in nodes(last["tree"]) if n.get("key")=="evidence_html")
    url=download.get("props",{}).get("url") or download.get("data",{}).get("url")
    if not url:
        raise ValueError("Download URL not present: "+json.dumps(download,ensure_ascii=False))
    with urllib.request.urlopen(urljoin(BASE,url),timeout=15) as response:
        content=response.read()
        assert "html" in response.headers.get("Content-Type","")
    text=content.decode("utf-8")
    assert "Plotly.newPlot" in text and 'class="span-' in text and "批准文件" in text and "数据版本" in text
    destination=ROOT/"outputs"/"risklens_demo_dashboard_v1.5.0.html"
    destination.write_bytes(content)
    result={"mode":"live localhost with model disabled", "steps":records,"html_http_verified":True,
            "html_bytes":len(content),"html_file":str(destination),"browser_download_event_verified":False}
    (ROOT/"outputs"/"ui_verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":main()
