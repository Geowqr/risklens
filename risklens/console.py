"""Developer controls. Store only aggregates, opaque identifiers and bounded rules."""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta

from .usage import CST, day, QuotaError

DEFAULT = dict(guest=10, google=30, guest_api=0, google_api=0, repeats=3, people=2)
TOPICS = ("指标口径", "工具调用", "前后矛盾", "意图理解", "其他质疑")


def schema(sql):
    sql("""CREATE TABLE IF NOT EXISTS rl_expired(
        d TEXT PRIMARY KEY, calls BIGINT, tokens BIGINT, pending BIGINT)""")
    sql("""CREATE TABLE IF NOT EXISTS rl_controls(
        k TEXT PRIMARY KEY, v TEXT NOT NULL)""")
    sql("""CREATE TABLE IF NOT EXISTS rl_activity(
        d TEXT, actor TEXT, kind TEXT, ref TEXT, n INTEGER NOT NULL,
        PRIMARY KEY(d,actor,kind,ref))""")


def read(sql, key, default=None):
    row = sql("SELECT v FROM rl_controls WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(sql, key, value):
    sql("""INSERT INTO rl_controls VALUES (?,?)
        ON CONFLICT(k) DO UPDATE SET v=excluded.v""", (key,json.dumps(value,ensure_ascii=False)))


def code(account):
    return hashlib.sha256(account.encode()).hexdigest()


def access(sql, user):
    if not user.get("verified") or not user["visitor"].startswith("google:"):
        return ""
    key = code(user["visitor"])
    if user.get("owner_email"):
        if read(sql, "owner") is None:
            put(sql, "owner", key)
        if read(sql, "owner") == key:
            return "owner"
    return "delegate" if key in read(sql, "delegates", []) else ""


def check(sql, user, owner=False):
    role = access(sql,user)
    if not role or (owner and role != "owner"):
        raise QuotaError("无权执行此操作。")
    return role


def change(user, key, value):
    with user["ledger"].transaction() as sql:
        schema(sql)
        check(sql,user,True)
        if key == "limits":
            if (value.keys()!=DEFAULT.keys() or any(type(n)!=int or not
                    (0 if k.endswith("_api") else 1)<=n<=10000 for k,n in value.items())):
                raise QuotaError("额度或阈值无效。")
            put(sql,key,value)
        elif key in ("grant","revoke"):
            if not re.fullmatch("[0-9a-f]{64}",value) or value==code(user["visitor"]):
                raise QuotaError("请输入另一位 Google 用户的完整授权码。")
            ids = set(read(sql,"delegates",[]))
            (ids.add if key=="grant" else ids.discard)(value)
            put(sql,"delegates",sorted(ids))
        else:
            raise QuotaError("未知设置。")


def classify(text):
    if not re.search("不对|错了|有误|有问题|不一致|矛盾|算错|确定吗|质疑|不一样|是不是没|没调用|理解错|不正确|不合理|不准确|算重|重复统计",text):
        return ""
    for topic, words in zip(TOPICS,("计算|指标|分母|分子|逾期|口径|统计|算|DPD","工具|调用","不一致|矛盾|不一样","理解|意思")):
        if re.search(words,text,re.I):
            return topic
    return TOPICS[-1]


def event(sql, actor, kind, ref="", today=None):
    sql("""INSERT INTO rl_activity VALUES (?,?,?,?,1)
        ON CONFLICT(d,actor,kind,ref) DO NOTHING""",(today or day(time.time()),actor,kind,ref))


def message(user, item, conversation):
    if not user or not user.get("ledger"):
        return
    try:
        with user["ledger"].transaction() as sql:
            schema(sql)
            actor = user["visitor"]
            event(sql,actor,item["role"],item["id"])
            if item["role"]=="user" and item.get("conversation"):
                topic = classify(item["text"])
                if topic:
                    event(sql,actor,topic,conversation)
    except QuotaError:
        user["stats_failed"] = True


def snapshot(user):
    now = datetime.fromtimestamp(time.time(),CST).date()
    start = min(now.replace(day=1),now-timedelta(days=now.weekday()))
    with user["ledger"].transaction() as sql:
        schema(sql)
        role = check(sql,user)
        stats = sql("""SELECT d, count(*), sum(input_tokens+output_tokens),
            sum(CASE WHEN status='reserved' THEN 1 ELSE 0 END)
            FROM risklens_usage WHERE d>=? GROUP BY d
            UNION ALL SELECT d,calls,tokens,pending FROM rl_expired WHERE d>=?""",
            (start.isoformat(),start.isoformat())).fetchall()
        activity = sql("""SELECT d,kind,count(*) FROM rl_activity
            WHERE d>=? GROUP BY d,kind""",(start.isoformat(),)).fetchall()
        issues = sql("""SELECT kind,count(*),count(distinct actor),max(d) FROM rl_activity
            WHERE kind NOT IN ('user','assistant','login','active') AND d>=? GROUP BY kind
            ORDER BY count(*) DESC""",((now-timedelta(days=29)).isoformat(),)).fetchall()
        return dict(role=role,limits=read(sql,"limits",DEFAULT), stats=stats,activity=activity,
                    issues=issues,delegates=read(sql,"delegates",[]) if role=="owner" else [],
                    versions=read(sql,"versions",[]), active=read(sql,"active",{}),today=now)

