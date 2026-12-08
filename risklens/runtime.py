"""Private metadata only. Never log model prompts, uploaded rows or keys."""
import json, logging, os, sqlite3, time, threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

LOG=logging.getLogger("risklens")
DB_LOCK=threading.Lock()
def claim_call(session_id,db_path=None):
    path=Path(db_path or Path(__file__).resolve().parent.parent/"runtime"/"budget.sqlite3")
    path.parent.mkdir(parents=True,exist_ok=True)
    day=datetime.now(timezone.utc).date().isoformat()
    limit=max(1,min(100000,int(os.getenv("RISKLENS_DAILY_CALL_LIMIT","200"))))
    with DB_LOCK, closing(sqlite3.connect(path,timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS calls(day TEXT,session_id TEXT,created REAL)")
        db.execute("BEGIN IMMEDIATE")
        count=db.execute("SELECT count(*) FROM calls WHERE day=?",(day,)).fetchone()[0]
        per=db.execute("SELECT count(*),max(created) FROM calls WHERE day=? AND session_id=?",(day,session_id)).fetchone()
        if count>=limit or per[0]>=60:raise ValueError("模型调用配额已达上限")
        if per[1] and time.time()-per[1]<1:raise ValueError("调用过于频繁，请稍后重试")
        db.execute("INSERT INTO calls VALUES(?,?,?)",(day,session_id,time.time()))
        db.execute("DELETE FROM calls WHERE day < date(?, '-7 day')",(day,))
def event(workspace,stage,status="ok",**metadata):
    allowed={k:v for k,v in metadata.items() if k in {"error_code","model_calls","tool_calls","active_ms","prompt_version","tool","request_id"}}
    item={"stage":stage,"status":status,"data_version":workspace.raw_version[:12],"time":datetime.now(timezone.utc).isoformat(),**allowed}
    workspace.events.append(item);workspace.events[:]=workspace.events[-100:]
    LOG.info("%s",json.dumps(item,ensure_ascii=True))
