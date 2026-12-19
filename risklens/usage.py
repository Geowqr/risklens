"""One ledger per deployment. No messages, files, credentials or raw addresses."""
import json
from math import ceil
from chinese_calendar import is_holiday
import secrets
import sqlite3
import time
from contextlib import contextmanager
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
TURN_LIMIT = 20


def flash_rates(now):
    local = datetime.fromtimestamp(now, CST)
    peak = local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    if peak:
        try:
            peak = not is_holiday(local.date())
        except NotImplementedError:
            pass  # Unpublished holiday calendar: keep weekday peak pricing.
    return (2, 8, 0.04) if peak else (1, 4, 0.02)


class Ledger:
    def __init__(self, url="", path=None):
        self.url = url
        self.path = Path(path or Path(__file__).resolve().parents[1]/"runtime"/"usage.sqlite3")

    @contextmanager
    def transaction(self):
        db = None
        try:
            if self.url:
                import psycopg
                db = psycopg.connect(self.url, connect_timeout=6, sslmode="require")
                db.execute("SET LOCAL lock_timeout = '5s'")
                db.execute("SELECT pg_advisory_xact_lock(360041781)")
            else:
                self.path.parent.mkdir(exist_ok=True, parents=True)
                db = sqlite3.connect(self.path, timeout=5)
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
            db.commit()
        except QuotaError:
            raise
        except Exception:
            raise QuotaError(UNAVAILABLE) from None
        finally:
            if db is not None:
                db.close()

    def consent(self, visitor, version, *, decision=None, snapshot=None):
        """Read, grant or revoke this visitor's agreement, independently of usage."""
        now = time.time()
        with self.transaction() as sql:
            sql("""CREATE TABLE IF NOT EXISTS risklens_consent(
                visitor TEXT PRIMARY KEY, version TEXT NOT NULL,
                accepted_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL)""")
            sql("CREATE INDEX IF NOT EXISTS risklens_consent_expiry ON risklens_consent(expires_at)")
            # Also run on reads so a quiet deployment catches up on its first visit.
            sql("DELETE FROM risklens_consent WHERE expires_at<=?", (now,))
            sql("DELETE FROM risklens_usage WHERE created<=?", (now-RETENTION,))
            if decision is False:
                sql("DELETE FROM risklens_consent WHERE visitor=?", (visitor,))
                return False
            if decision is True:
                sql("""INSERT INTO risklens_consent(visitor,version,accepted_at,expires_at)
                       VALUES (?,?,?,?) ON CONFLICT(visitor) DO UPDATE SET
                       version=excluded.version, accepted_at=excluded.accepted_at,
                       expires_at=excluded.expires_at""", (visitor, version, now, now+RETENTION))
                expiry = now + RETENTION
            else:
                row = sql("""SELECT expires_at FROM risklens_consent
                          WHERE visitor=? AND version=? AND expires_at>?""",
                       (visitor, version, now)).fetchone()
                if not row:
                    return False
                expiry = row[0]
            if snapshot is not None:
                snapshot.update(expiry=expiry, now=now, data=self.totals(sql, day(now), visitor))
            return True

    @staticmethod
    def totals(sql, today, visitor=None):
        row = sql("""SELECT count(*),coalesce(sum(turns),0),coalesce(sum(input_tokens+output_tokens),0),
                    coalesce(sum(micro_yuan),0),count(distinct visitor)
                    FROM risklens_usage WHERE d=?""" + (" AND visitor=?" if visitor else ""),
                  (today,visitor) if visitor else (today,)).fetchone()
        return dict(zip(("calls","turns","tokens","cost","visitors"),map(int,row)))

    def read(self, visitor, admin=False):
        with self.transaction() as sql:
            today = day(time.time())
            data = self.totals(sql,today,visitor)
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
            mine = self.totals(sql,today,visitor)
            total = self.totals(sql,today)
            n = sql("SELECT count(*) FROM risklens_usage WHERE d=? AND visitor=? AND task=?",
                    (today,visitor,task)).fetchone()[0]
            if n >= 20:
                raise QuotaError("本次任务模型调用过多，请简化要求后重试。")
            turn = int(not n and not user.get("followup"))
            if turn and mine["turns"] >= TURN_LIMIT:
                raise QuotaError(LIMIT)
            if turn:
                recent = sql("""SELECT count(*) FROM risklens_usage
                    WHERE visitor=? AND turns=1 AND created>?""",(visitor,now-60)).fetchone()[0]
                if recent >= 5:
                    raise QuotaError("每分钟最多发起 5 轮模型对话，请稍后再试。")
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
