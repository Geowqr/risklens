"""Double-click launcher: fixed interpreter/cwd, checked reuse, localhost only."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parents[1]
PYTHON=ROOT/".venv"/"Scripts"/"python.exe"
APP=ROOT/"app.py"
STATE=ROOT/"runtime"/"local-service.json"
LOG=ROOT/"runtime"/"risklens-server.log"


def healthy(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health",timeout=1) as response:
            return response.status==200 and response.read().strip()==b"ok"
    except (OSError,ValueError):
        return False


def owned_process(state):
    """Never reuse/stop a PID unless its command points to this checkout."""
    try:
        pid=int(state["pid"]);port=int(state["port"])
        if pid<=0 or not 8501<=port<=8510 or state.get("root")!=str(ROOT):return False
        command="[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new();"+f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine"
        result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",command],
            capture_output=True,encoding="utf-8",errors="replace",timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode or not result.stdout.strip():return False
        line=result.stdout.casefold()
        return str(APP).casefold() in line and str(PYTHON).casefold() in line and "streamlit" in line and f"--server.port={port}" in line
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired):
        return False


def read_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        return {}


def start(open_browser=True):
    if not PYTHON.is_file() or not APP.is_file():
        raise RuntimeError(f"项目虚拟环境或 app.py 不存在，请从最新版目录启动：{ROOT}")
    state=read_state()
    if owned_process(state) and healthy(int(state["port"])):
        url=f"http://127.0.0.1:{int(state['port'])}"
        print("RiskLens 已在运行："+url)
    else:
        port=None
        fixed = (ROOT/".streamlit"/"secrets.toml").is_file() and "[auth]" in (ROOT/".streamlit"/"secrets.toml").read_text("utf-8")
        for candidate in range(8501,8502 if fixed else 8511):
            try:
                with socket.socket() as probe:probe.bind(("127.0.0.1",candidate))
                port=candidate;break
            except OSError:continue
        if port is None and fixed:raise RuntimeError("Google 回调使用 8501，请先释放该端口。")
        if port is None:raise RuntimeError("8501—8510端口均不可用，请检查本机端口。")
        STATE.parent.mkdir(exist_ok=True)
        command=[str(PYTHON),"-X","utf8","-m","streamlit","run",str(APP),
                 "--server.address=127.0.0.1",f"--server.port={port}","--server.headless=true",
                 "--browser.gatherUsageStats=false"]
        with LOG.open("ab") as output:
            process=subprocess.Popen(command,cwd=str(ROOT),stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            if process.poll() is not None:raise RuntimeError(f"服务启动失败，请查看日志：{LOG}")
            if healthy(port):break
            time.sleep(.3)
        else:
            process.terminate()
            raise RuntimeError(f"服务在25秒内未就绪，请查看日志：{LOG}")
        url=f"http://127.0.0.1:{port}"
        state={"pid":process.pid,"port":port,"root":str(ROOT),"url":url}
        STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
        print("RiskLens 最新版已启动："+url)
    print("源码目录："+str(ROOT))
    print("服务日志："+str(LOG))
    if open_browser:webbrowser.open(url)
    return state


def stop():
    state=read_state()
    if not owned_process(state):
        print("没有找到由此目录启动的服务，未停止其他进程。")
        return
    os.kill(int(state["pid"]),signal.SIGTERM)
    STATE.unlink(missing_ok=True)
    print("RiskLens 服务已停止。")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--stop",action="store_true")
    args=parser.parse_args()
    try:
        if args.stop:stop()
        else:start(not args.no_browser)
    except Exception as exc:
        print("启动器错误："+str(exc),file=sys.stderr)
        sys.exit(1)
