"""Tiny reviewed knowledge retrieval, independent of uploaded data."""
import re
from pydantic import BaseModel,ConfigDict,Field
DOCS=[
 {"id":"dpd30","terms":["dpd30","30天","30+","逾期"],"text":"DPD30+账户占比默认DPD≥30的有效账户数÷同范围有效DPD账户数。余额口径需本金字段。阈值不等于M2+≥31。"},
 {"id":"dpd60","terms":["dpd60","60天","60+"],"text":"DPD60+默认DPD≥60，账户口径与本金口径分别计算，使用相同观察范围。"},
 {"id":"migration","terms":["滚动","迁移","恶化","m1","m2","unknown"],"text":"M1=1—30，M2=31—60。M1→M2+采用固定起始M1客群，末期≥31为分子；失联为Unknown，不能算正常。只有自然相邻月快照可以配对。"},
 {"id":"recovery","terms":["回收","回款","欠款"],"text":"月初M2回收率是同月初M2客群对应月初欠款回收÷月初欠款。总回款不自动等同对应回收。"},
 {"id":"profile","terms":["客户","画像","账户","用户id"],"text":"客户去重需要customer_id；account_id是账户标识。一个客户可以多账户；只有账户号时不得冒称客户数。"},
 {"id":"review","terms":["复核","确认","修正","文件"],"text":"先确认修正清单并输出文件，再明确复核当前文件通过，才允许业务分析。下载不是批准，变更数据使旧批准失效。"},
]
class KnowledgeAnswer(BaseModel):
    model_config=ConfigDict(extra="forbid")
    answer:str=Field(max_length=1500)
    sources:list[str]=Field(max_length=3)
def retrieve(question):
    q=question.lower()
    if any(word in q for word in ["预测","违约","明年","利润","审批"]):return []
    ranked=sorted(((sum(t in q for t in d["terms"]),d) for d in DOCS),key=lambda p:p[0],reverse=True)
    return [d for n,d in ranked if n>0][:3]
def answer(question,requester=None):
    docs=retrieve(question)
    if not docs:return {"answer":"受控口径资料没有命中，无法据此回答。","sources":[],"mode":"无命中"}
    if requester is None:return {"answer":"\n".join(d["text"] for d in docs),"sources":[d["id"] for d in docs],"mode":"确定性检索（未生成）"}
    result=KnowledgeAnswer.model_validate(requester("只据evidence解释指标口径并引用source id，不计算客户数值、不改公式。返回json {answer,sources}。",
                                  {"question":question[:500],"evidence":docs},prompt_version="rag-v1"))
    if not result.sources or not set(result.sources)<={d["id"] for d in docs}:raise ValueError("引用不在检索证据中")
    return {**result.model_dump(),"mode":"关键词检索＋模型生成"}
