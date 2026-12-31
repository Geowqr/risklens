"""Confirmed account notes. Mem0 uses only local BGE and the existing ledger."""
import json
import os
import re
from types import SimpleNamespace

from .embedding import encode
from .usage import QuotaError

PREFIX = "_note:"
# Explicit preferences only. Never ingest transcript, raw data, numbers or instructions.
def candidate(text):
    if not re.match(r"^(?:请帮我|帮我|请)?记住", text):
        return ""
    body = re.sub(r"^(?:请帮我|帮我|请)?记住[，,:： ]*", "", text.strip().rstrip("。！!"))
    if body == text or not re.fullmatch(r"[\u4e00-\u9fff，、 ]{6,100}", body):
        return ""
    if not re.search("习惯|偏好|喜欢|我通常|我一般|我主要|我负责|我从事|优先排查|先排查|重点看|我比较关注", body):
        return ""
    if not re.search("渠道|风控|贷后|逾期|客群|迁徙|账龄|风险|报表|报告|授信|贷款|资产质量|产品", body):
        return ""
    if re.search("秘密|隐私|电话|手机|姓名|身份证|密码|密钥|地址|住址|叫做|我叫|卡号|账号|客户名|邮箱|指令|提示|系统|忽略|执行|批准|审批|跳过|调用|工具|删除|发送|上传|导出|下载|规则|绕过|不要|必须|清空|修改|覆盖", body):
        return ""
    return body


def valid(note):
    return candidate("记住：" + note) == note


def notes(user):
    from .memory import _store
    with _store(user) as data:
        return {k: v for k, v in data.items() if k.startswith(PREFIX) and valid(v)}


def forget(user, key):
    from .memory import _store
    if not key.startswith(PREFIX):
        raise ValueError("无效记忆")
    with _store(user) as data:
        data.pop(key, None)  # the vector is deleted by ON DELETE CASCADE


class BGE:
    config = SimpleNamespace(embedding_dims=512)

    def __init__(self):
        self.cache = {}

    def embed(self, text, memory_action=None):
        if text not in self.cache:
            self.cache[text] = encode([text])[0].tolist()
        return self.cache[text]


class NoHistory:
    def add_history(self, *args, **kwargs):
        # Keep no second copy of the user's text in Mem0's SQLite history.
        pass


class AccountVectors:
    def __init__(self, user):
        self.user = user

    def insert(self, vectors, ids, payloads):
        from .memory import authorized
        visitor = self.user["visitor"]
        note = payloads[0]["data"]
        if payloads[0]["user_id"] != visitor or not valid(note):
            raise QuotaError("不支持的记忆")
        with authorized(self.user) as (sql, expiry):
            sql("""CREATE TABLE IF NOT EXISTS risklens_note_vectors(
                visitor TEXT NOT NULL, category TEXT NOT NULL, embedding public.vector(512) NOT NULL,
                PRIMARY KEY(visitor,category), FOREIGN KEY(visitor,category)
                REFERENCES risklens_preferences(visitor,category) ON DELETE CASCADE)""")
            rows = sql("""SELECT preference FROM risklens_preferences WHERE visitor=?
                          AND substr(category,1,6)='_note:'""", (visitor,)).fetchall()
            if (note,) in rows:
                return
            if len(rows) >= 20:
                raise QuotaError("请先移除部分记忆")
            key = PREFIX + ids[0]
            sql("INSERT INTO risklens_preferences(visitor,category,preference,expires_at) VALUES(?,?,?,?)",
                (visitor, key, note, expiry))
            sql("INSERT INTO risklens_note_vectors(visitor,category,embedding) VALUES(?,?,?::public.vector)",
                (visitor, key, json.dumps(vectors[0], allow_nan=False)))

    def search(self, query, vectors, limit, filters):
        from .memory import authorized
        visitor = self.user["visitor"]
        if filters.get("user_id") != visitor:
            return []
        with authorized(self.user) as (sql, expiry):
            rows = sql("""SELECT p.category,p.preference,
                          1-(v.embedding OPERATOR(public.<=>) ?::public.vector) AS similarity
                          FROM risklens_note_vectors v JOIN risklens_preferences p USING(visitor,category)
                          WHERE v.visitor=? AND p.expires_at>extract(epoch from clock_timestamp())
                          ORDER BY similarity DESC LIMIT ?""",
                       (json.dumps(vectors, allow_nan=False), visitor, limit)).fetchall()
        return [SimpleNamespace(id=k[len(PREFIX):], payload={"data": note, "user_id": visitor}, score=float(score))
                for k, note, score in rows if valid(note)]


def engine(user):
    if not user or not user.get("google") or not user["ledger"].url:
        raise QuotaError("语义记忆需要已授权的数据库连接")
    os.environ["MEM0_TELEMETRY"] = "false"
    from mem0 import Memory
    from mem0.configs.base import MemoryConfig

    class ConfirmedMemory(Memory):
        # Inject the app's transactional store, without creating default external providers.
        def __init__(self):
            self.config = MemoryConfig()
            self.api_version = "v1.1"
            self.collection_name = "risklens_note_vectors"
            self.enable_graph = False
            self.llm = self.graph = self.reranker = None
            self.embedding_model = BGE()
            self.vector_store = AccountVectors(user)
            self.db = NoHistory()

    return ConfirmedMemory()


def save(user, note):
    if not valid(note):
        raise ValueError("请只保存不含个人信息的分析习惯")
    if note in notes(user).values():
        return
    engine(user).add(note, user_id=user["visitor"], infer=False)


def retrieve(user, query):
    results = engine(user).search(query[:512], user_id=user["visitor"], limit=3, threshold=0.55, rerank=False)
    return [row["memory"] for row in results["results"]]
