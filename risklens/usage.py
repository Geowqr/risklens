"""One ledger per deployment. No messages, files, credentials or raw addresses."""
import json
from math import ceil
from chinese_calendar import is_holiday
import secrets
import sqlite3
import time
from contextlib import contextmanager, ExitStack
from functools import lru_cache
from datetime import datetime, timezone, timedelta
from pathlib import Path

CST = timezone(timedelta(hours=8))
RETENTION = 30 * 86400
LIMIT = "今日体验额度不足，北京时间次日 00:00 恢复。仍可浏览知识库、查看结果和下载已有报告。"
UNAVAILABLE = "用量服务暂时不可用，已暂停付费调用。仍可使用本地功能。"


class QuotaError(ValueError):
    pass


def day(now):
    return datetime.fromtimestamp(now, CST).date().isoformat()


# Ledger units are micro-yuan. Rates are CNY per million tokens.
PERSONAL_LIMIT = 1_000_000
SITE_LIMIT = 10_000_000
TURN_LIMIT = 10
GOOGLE_LIMIT = 30


def task_limit(user):
    if user.get("limits"):
        return user["limits"]["google" if user.get("google") else "guest"]
    return GOOGLE_LIMIT if user.get("google") else TURN_LIMIT


def flash_rates(now):
    local = datetime.fromtimestamp(now, CST)
    peak = local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    if peak:
        try:
            peak = not is_holiday(local.date())
        except NotImplementedError:
            pass  # Unpublished holiday calendar: keep weekday peak pricing.
    return (2, 8, 0.04) if peak else (1, 4, 0.02)


@lru_cache(maxsize=2)
def _pool(url):
    import atexit
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(url, min_size=0, max_size=4, timeout=14, max_idle=90,
                          kwargs={"connect_timeout": 8, "sslmode": "require",
                                  "prepare_threshold": None}, open=True)
    atexit.register(pool.close)
    return pool


class Ledger:
    def __init__(self, url="", path=None, *, local_neon=False):
        self.local_neon = local_neon
        self.url = url
        self.path = Path(path or Path(__file__).resolve().parents[1]/"runtime"/"usage.sqlite3")

    @contextmanager
    def transaction(self):
        try:
            with ExitStack() as stack:
                if self.local_neon and not self.url:
                    raise QuotaError("本地测试缺少 Neon 配置，已停止连接。")
                if self.url:
                    db = stack.enter_context(_pool(self.url).connection())
                    # Pipeline setup and writes. Fetches synchronize before quota decisions.
                    stack.enter_context(db.pipeline())
                    db.execute("SET LOCAL lock_timeout = '5s'")
                    if self.local_neon:
                        db.execute("SET LOCAL search_path TO risklens_v5_local")
                        db.execute("SELECT pg_advisory_xact_lock(360041785)")
                    else:
                        db.execute("SELECT pg_advisory_xact_lock(360041781)")
                else:
                    self.path.parent.mkdir(exist_ok=True, parents=True)
                    db = sqlite3.connect(self.path, timeout=5)
                    stack.callback(db.close)
                    db.execute("BEGIN IMMEDIATE")
                def sql(q, args=()):
                    return db.execute(q.replace("?", "%s") if self.url else q, args)
                sql("""CREATE TABLE IF NOT EXISTS risklens_usage(
                    id TEXT PRIMARY KEY, d TEXT NOT NULL, created DOUBLE PRECISION NOT NULL,
                    visitor TEXT NOT NULL, network TEXT NOT NULL, task TEXT NOT NULL,
                    turns INTEGER NOT NULL, purpose TEXT NOT NULL, input_tokens BIGINT NOT NULL,
                    output_tokens BIGINT NOT NULL, micro_yuan BIGINT NOT NULL, status TEXT NOT NULL)""")
                sql("CREATE INDEX IF NOT EXISTS risklens_day ON risklens_usage(d,visitor)")
                sql("CREATE INDEX IF NOT EXISTS risklens_usage_created ON risklens_usage(created)")
                yield sql
                if not self.url:
                    db.commit()
        except QuotaError:
            raise
        except Exception:
            raise QuotaError(UNAVAILABLE) from None

    def consent(self, visitor, version, *, decision=None, snapshot=None, guest=None, handoff=None, issued=None):
        """Read, grant or revoke this visitor's agreement, independently of usage."""
        now = time.time()
        with self.transaction() as sql:
            sql("""CREATE TABLE IF NOT EXISTS risklens_consent(
                visitor TEXT PRIMARY KEY, version TEXT NOT NULL,
                accepted_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL)""")
            sql("CREATE INDEX IF NOT EXISTS risklens_consent_expiry ON risklens_consent(expires_at)")
            from .accounts import schema, login_schema, consume_login
            schema(sql)
            login_schema(sql)
            sql("DELETE FROM risklens_login_choices WHERE created<=?", (now-600,))
            if decision is False:
                sql("DELETE FROM risklens_login_choices WHERE guest=?", (visitor,))
            choice = None
            if handoff and guest and visitor.startswith("google:") and decision is None:
                choice = consume_login(sql, guest, version, now, handoff)
            sql("""DELETE FROM risklens_accounts WHERE account IN
                   (SELECT visitor FROM risklens_consent WHERE expires_at<=?)""", (now,))
            if decision is False:
                sql("DELETE FROM risklens_accounts WHERE account=?", (visitor,))
            from .memory import cleanup
            cleanup(sql, now, visitor if decision is False else None)
            # Also run on reads so a quiet deployment catches up on its first visit.
            sql("DELETE FROM risklens_consent WHERE expires_at<=?", (now,))
            from . import console
            console.schema(sql)
            sql("DELETE FROM rl_activity WHERE d<?", (day(max(0,now-30*86400)),))
            # Preserve month-to-date sums without extending raw ledger retention.
            sql("""INSERT INTO rl_expired
                SELECT d,count(*),sum(input_tokens+output_tokens),
                       sum(CASE WHEN status='reserved' THEN 1 ELSE 0 END)
                FROM risklens_usage WHERE created<=? GROUP BY d
                ON CONFLICT(d) DO UPDATE SET calls=rl_expired.calls+excluded.calls,
                    tokens=rl_expired.tokens+excluded.tokens,pending=rl_expired.pending+excluded.pending""",
                (now-RETENTION,))
            sql("DELETE FROM rl_expired WHERE d<?",(day(max(0,now-31*86400)),))
            sql("DELETE FROM risklens_usage WHERE created<=?", (now-RETENTION,))
            if decision is False:
                sql("DELETE FROM risklens_consent WHERE visitor=?", (visitor,))
                return False
            # A returning account keeps its original expiry, including when opting in.
            if decision is None:
                row = sql("""SELECT expires_at FROM risklens_consent
                             WHERE visitor=? AND version=? AND expires_at>?""",
                          (visitor,version,now)).fetchone()
                if row:
                    expiry = row[0]
                elif choice is not None:
                    decision = True
                else:
                    return False
            if decision is True:
                sql("""INSERT INTO risklens_consent(visitor,version,accepted_at,expires_at)
                       VALUES (?,?,?,?) ON CONFLICT(visitor) DO UPDATE SET
                       version=excluded.version, accepted_at=excluded.accepted_at,
                       expires_at=excluded.expires_at""", (visitor, version, now, now+RETENTION))
                expiry = now + RETENTION
            if guest and visitor.startswith("google:"):
                from .accounts import attach
                attach(sql, visitor, guest, now)
                if choice:
                    sql("UPDATE risklens_accounts SET memory_version=?,memory_since=? WHERE account=?",
                        (version,now,visitor))
            if visitor.startswith("google:"):
                console.event(sql,visitor,"active",today=day(now))
                if isinstance(issued,(float,int)) and 0<issued<=now+60 and day(issued)==day(now):
                    console.event(sql,visitor,"login",today=day(now))
            if snapshot is not None:
                snapshot.update(expiry=expiry, now=now, data=self.config(sql,self.totals(sql, day(now), visitor),visitor))
            return True

    @staticmethod
    def totals(sql, today, visitor=None):
        row = sql("""SELECT count(*),coalesce(sum(turns),0),coalesce(sum(input_tokens+output_tokens),0),
                    coalesce(sum(micro_yuan),0),count(distinct visitor)
                    FROM risklens_usage WHERE d=?""" + (" AND visitor=?" if visitor else ""),
                  (today,visitor) if visitor else (today,)).fetchone()
        result = dict(zip(("calls","turns","tokens","cost","visitors"),map(int,row)))
        if visitor and visitor.startswith("google:"):
            result["calls"] += sql("""SELECT count(*) FROM risklens_usage u
                JOIN risklens_guest_tasks g ON u.task=g.task AND u.d=g.d
                WHERE g.d=? AND g.account=? AND u.visitor<>?""",(today,visitor,visitor)).fetchone()[0]
            result["turns"] += sql("SELECT count(*) FROM risklens_guest_tasks WHERE d=? AND account=?",
                                   (today,visitor)).fetchone()[0]
        return result

    @staticmethod
    def config(sql, data, visitor=""):
        from . import console
        console.schema(sql)
        data["limits"] = console.read(sql,"limits",console.DEFAULT)
        data["active"] = console.read(sql,"active",{})
        if visitor.startswith("google:"):
            data["invited"] = console.code(visitor) in console.read(sql,"delegates",[])
        return data

    def read(self, visitor, admin=False):
        with self.transaction() as sql:
            today = day(time.time())
            data = self.config(sql,self.totals(sql,today,visitor),visitor)
            if admin:
                data["all"] = self.totals(sql,today)
                data["details"] = sql("""SELECT purpose,count(*),sum(input_tokens),sum(output_tokens),sum(micro_yuan)
                      FROM risklens_usage WHERE d=? GROUP BY purpose""",(today,)).fetchall()
            return data

    def developer_chats(self, user, messages=(), selected=None):
        """Private text snapshots, separate from anonymous usage and consent records."""
        if not user.get("admin") or user.get("ledger") is not self:
            raise PermissionError("仅限开发者")
        transcript = [{"role": m["role"], "text": m["text"]} for m in messages
                      if m.get("developer_only") and m.get("role") in ("user", "assistant")
                      and isinstance(m.get("text"), str)]
        with self.transaction() as sql:
            sql("""CREATE TABLE IF NOT EXISTS risklens_developer_chats(
                id TEXT PRIMARY KEY, updated DOUBLE PRECISION NOT NULL, transcript TEXT NOT NULL)""")
            if transcript:
                key = next(m["id"] for m in messages if m.get("developer_only"))
                sql("""INSERT INTO risklens_developer_chats(id,updated,transcript) VALUES (?,?,?)
                       ON CONFLICT(id) DO UPDATE SET updated=excluded.updated, transcript=excluded.transcript""",
                    (key, time.time(), json.dumps(transcript, ensure_ascii=False)))
            if selected:
                row = sql("SELECT transcript FROM risklens_developer_chats WHERE id=?", (selected,)).fetchone()
                return json.loads(row[0]) if row else []
            return sql("SELECT id,updated FROM risklens_developer_chats ORDER BY updated DESC").fetchall()

    def reserve(self, user, prompt, output, rates, purpose):
        now = time.time()
        today = day(now)
        visitor, task, network = user["visitor"],user["task"],user["network"]
        with self.transaction() as sql:
            from . import console
            mine = self.totals(sql,today,visitor)
            sql("CREATE TABLE IF NOT EXISTS rl_controls(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            user["limits"] = console.read(sql,"limits",console.DEFAULT)
            cap = user["limits"]["google_api" if user.get("google") else "guest_api"]
            if cap and mine["calls"] >= cap:
                raise QuotaError("今日 API 调用次数已用完。"+LIMIT)
            total = self.totals(sql,today)
            n = sql("SELECT count(*) FROM risklens_usage WHERE d=? AND visitor=? AND task=?",
                    (today,visitor,task)).fetchone()[0]
            if n >= 20:
                raise QuotaError("本次任务模型调用过多，请简化要求后重试。")
            turn = int(not n and not user.get("followup"))
            if turn and mine["turns"] >= task_limit(user):
                raise QuotaError(LIMIT)
            if turn:
                recent = sql("""SELECT count(*) FROM risklens_usage
                    WHERE visitor=? AND turns=1 AND created>?""",(visitor,now-60)).fetchone()[0]
                if recent >= 5:
                    raise QuotaError("每分钟最多发起 5 个模型任务，请稍后再试。")
                if network:
                    count = sql("""SELECT count(*) FROM risklens_usage
                        WHERE network=? AND created>? AND turns=1""",(network,now-60)).fetchone()[0]
                    if count >= 60:
                        raise QuotaError("当前网络请求量较高，请稍后再试。")
            remaining = min(PERSONAL_LIMIT - mine["cost"], SITE_LIMIT - total["cost"])
            output = min(output, (remaining - prompt * rates[0]) // rates[1])
            if output < 128:
                raise QuotaError("本次请求预计超过可用额度，请缩短输入或开启新对话。"+LIMIT)
            rid = secrets.token_hex(16)
            sql("INSERT INTO risklens_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid,today,now,visitor,network,task,turn,purpose,prompt,output,
                 prompt*rates[0]+output*rates[1],"reserved"))
            return rid,output

    def settle(self,rid,usage,rates):
        # Retain the reservation on timeout, missing usage or accounting failure.
        if usage is None:
            return
        a,b = usage.prompt_tokens,usage.completion_tokens
        if not isinstance(a,int) or not isinstance(b,int) or min(a,b)<0 or a+b==0:
            return
        cached = getattr(usage,"prompt_cache_hit_tokens",0) or 0
        cached = min(a,max(0,cached)) if isinstance(cached,int) else 0
        cost = (a-cached)*rates[0]+b*rates[1]+ceil(cached*rates[2])
        with self.transaction() as sql:
            sql("""UPDATE risklens_usage SET input_tokens=?,output_tokens=?,micro_yuan=?,status='settled'
                   WHERE id=? AND status='reserved'""",(a,b,cost,rid))


def meter_call(client, kwargs, user, purpose):
    if user and user["admin"]:
        # Let the provider apply its native output limit. No public budget reservation.
        if purpose != "memory-extract":
            kwargs.pop("max_tokens", None)
        return client.chat.completions.create(**kwargs)
    if user is None:
        return client.chat.completions.create(**kwargs)
    ledger = user["ledger"]
    model = kwargs.get("model", "").lower()
    rates = flash_rates(time.time()) if model in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp") else user["rates"]
    payload = json.dumps([kwargs["messages"],kwargs.get("tools")],ensure_ascii=False,default=str)
    # Reserve uncached input conservatively, including message framing and tool schemas.
    prompt = len(payload.encode("utf-8")) + 100 + 16 * len(kwargs["messages"])
    try:
        rid,kwargs["max_tokens"] = ledger.reserve(user,prompt,kwargs["max_tokens"],rates,purpose)
        user["dirty"] = True
        from .turn import cancelled, checkpoint
        if cancelled():
            # This particular reservation never reached the model provider.
            with ledger.transaction() as sql:
                sql("DELETE FROM risklens_usage WHERE id=? AND status='reserved'", (rid,))
            checkpoint()
        result = client.chat.completions.create(**kwargs)
        ledger.settle(rid,getattr(result,"usage",None),rates)
        return result
    except QuotaError as exc:
        user["notice"] = str(exc)
        raise
