"""Two explicit review gates, private data, versioned receipts.
Uses genuine LangGraph when installed; native state machine is a visible offline fallback.
"""
import json, secrets, threading
from datetime import datetime, timezone
import pandas as pd
from .models import CorrectionPlan, ReviewReceipt
from .data import correct, csv_bytes, digest, frame_hash
from .metrics import compute, capabilities
from .runtime import event

try:
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import interrupt, Command
    HAS_LANGGRAPH=True
except ImportError:
    HAS_LANGGRAPH=False

class Workspace:
    def __init__(self,raw,owner=None,source_hash=""):
        self.owner=owner or secrets.token_urlsafe(24)
        self.raw=raw.copy(deep=True)
        self.raw_version=digest((source_hash+frame_hash(self.raw)).encode())
        self.events=[];self.model_calls=0;self.revision=0;self.last_query=None
        self.messages=[];self.results={};self.cards=[];self.dashboard_plan=None
        self._lock=threading.RLock();self._invalidate()
        self._start()
    @property
    def engine(self):return "LangGraph" if HAS_LANGGRAPH else "Python状态机（LangGraph未安装）"
    def _invalidate(self):
        self.portfolio=None;self.portfolio_html=None
        self.candidate=None;self.report=None;self.excluded=None;self.artifact_id=None
        self.content_hash=None;self.file_hash=None;self.corrected_bytes=None;self.receipt=None
        self.dashboard_plan=None;self.cards=[];self.results={};self.last_query=None;self.messages=[]
        self.filters={"months":None,"channel":None,"region":None};self.filter_revision=0;self.pinned=set();self.layout_revision=0;self.layout_history=[]
    def _start(self):
        self.stage="CORRECTIONS_PENDING"
        self.thread_id=secrets.token_urlsafe(24)
        if HAS_LANGGRAPH:
            def gate_plan(state):
                answer=interrupt({"stage":"confirm_correction_plan","revision":self.revision})
                return {"plan":answer}
            def apply(state):
                self._apply(state["plan"])
                return {"artifact_id":self.artifact_id}
            def gate_file(state):
                answer=interrupt({"stage":"review_corrected_artifact","artifact_id":self.artifact_id,"file_hash":self.file_hash})
                return {"review":answer}
            def approve(state):
                self._approve(state["review"])
                return {"status":"approved"}
            graph=StateGraph(dict)
            for name,fn in [("confirm_plan",gate_plan),("apply",apply),("review_file",gate_file),("approve",approve)]:
                graph.add_node(name,fn)
            graph.add_edge(START,"confirm_plan");graph.add_edge("confirm_plan","apply")
            graph.add_edge("apply","review_file");graph.add_edge("review_file","approve");graph.add_edge("approve",END)
            self.graph=graph.compile(checkpointer=InMemorySaver())
            self.graph_config={"configurable":{"thread_id":self.thread_id},"recursion_limit":30}
            self.graph.invoke({"revision":self.revision},self.graph_config)
        event(self,"prepare")
    def _owner(self,owner):
        if not secrets.compare_digest(str(owner),str(self.owner)):raise ValueError("会话归属不匹配")
    def _apply(self,plan):
        candidate,report,excluded=correct(self.raw,plan)
        self.candidate=candidate;self.report=report;self.excluded=excluded
        self.corrected_bytes=csv_bytes(candidate);self.content_hash=frame_hash(candidate)
        self.file_hash=digest(self.corrected_bytes)
        self.artifact_id=digest((self.raw_version+self.file_hash+str(self.revision)+json.dumps(plan,sort_keys=True)).encode())[:24]
        self.stage="REVIEW_PENDING";event(self,"artifact")
    def confirm_plan(self,plan,owner):
        with self._lock:
            self._owner(owner)
            if self.stage!="CORRECTIONS_PENDING":raise ValueError("当前不在修正清单阶段，不能重复提交")
            p=CorrectionPlan.model_validate(plan).model_dump()
            try:
                if HAS_LANGGRAPH:self.graph.invoke(Command(resume=p),self.graph_config)
                else:self._apply(p)
            except Exception:
                self._invalidate();self.revision+=1;self._start()
                raise
    def _approve(self,review):
        if review.get("artifact_id")!=self.artifact_id or review.get("file_hash")!=self.file_hash:
            raise ValueError("文件版本已失效")
        if review.get("accepted") is not True:raise ValueError("需要显式文件复核通过")
        if frame_hash(self.candidate)!=self.content_hash or digest(self.corrected_bytes)!=self.file_hash:
            raise ValueError("候选数据内容发生变化，请重新输出文件")
        self.receipt=ReviewReceipt(artifact_id=self.artifact_id,content_hash=self.content_hash,owner=self.owner,
                                  approved_at=datetime.now(timezone.utc).isoformat())
        self.stage="DATA_APPROVED";event(self,"review")
    def approve(self,artifact_id,file_hash,owner,accepted=False):
        with self._lock:
            self._owner(owner)
            if self.stage!="REVIEW_PENDING":raise ValueError("当前没有待复核文件")
            if artifact_id!=self.artifact_id or file_hash!=self.file_hash:raise ValueError("旧文件或旧复核表单")
            payload={"artifact_id":artifact_id,"file_hash":file_hash,"accepted":accepted}
            if accepted is not True:raise ValueError("尚未明确复核通过")
            if HAS_LANGGRAPH:self.graph.invoke(Command(resume=payload),self.graph_config)
            else:self._approve(payload)
    def reject(self,owner):
        with self._lock:
            self._owner(owner);self._invalidate();self.revision+=1;self._start()
    def approved_frame(self,owner):
        self._owner(owner)
        if self.receipt is None or self.stage not in ["DATA_APPROVED","DASHBOARD_READY"]:raise ValueError("请先检查修正版文件，并明确复核通过")
        if self.receipt.artifact_id!=self.artifact_id or frame_hash(self.candidate)!=self.receipt.content_hash or digest(self.corrected_bytes)!=self.file_hash:
            raise ValueError("数据或文件已改变，旧批准失效")
        return self.candidate.copy(deep=True)
    def calculate(self,params,owner):
        frame=self.approved_frame(owner)
        r=compute(frame,params,self.content_hash)
        r.update(artifact_id=self.artifact_id,reviewed_at=self.receipt.approved_at)
        self.results[r["result_id"]]=r
        return r
    def context(self,owner):
        df=self.approved_frame(owner);caps=capabilities(df)
        # No raw rows or personal identifiers in model context.
        from .data import redact
        return {"prompt_version":"agent-v1","data_version":self.content_hash[:12],"review":"approved",
                "capabilities":caps,"confirmed_query":self.last_query,
                "allowed_categories":{k:[redact(x) for x in df[k].dropna().unique()[:30]] for k in ["channel","region"] if k in df},
                "limits":"最多4次模型请求、3次工具；不预测/利润/因果；只依据工具数字"}
