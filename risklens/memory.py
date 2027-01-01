"""Account-scoped, allowlisted preferences and opt-in suggestion counters."""
from contextlib import contextmanager
import json
import re
import time

from .usage import QuotaError

OPTIONS = {
    "详略": ("简洁回答", "详细解释"),
    "顺序": ("先说结论", "先讲过程"),
    "指标": ("DPD30+", "DPD30+本金占比", "DPD30+账户占比", "Vintage", "迁徙率"),
    "分析习惯": ("按渠道分析", "按产品分析", "月度环比"),
    "报告偏好": ("管理层汇报", "突出异常", "附改进建议"),
}
SINGLE = {"详略", "顺序"}
CATEGORY = {v: k for k, values in OPTIONS.items() for v in values}
HELP = ("发送「记住，我比较关注 DPD30+ 和 Vintage」可同时保存多项。详略和顺序各选一项。"
        "发送「查看记忆」「忘记：Vintage」「忘记：指标」或「清空记忆」管理偏好。\n\n"
        + "\n\n".join(f"{k} · {' / '.join(v)}" for k, v in OPTIONS.items())
        + "\n\n也可发送「记住，我分析逾期时习惯先排查客群结构变化」，模型从本条文字提取习惯，消耗一次模型任务，确认后保存，侧栏可逐条删除。同一账号共享，随本次同意到期或撤回失效。偏好仅供回答参考，不能改变计算口径。")
# Reserved category, never exposed to the model. Presence means suggestions are enabled.
SUGGEST = "_suggest"


def cleanup(sql, now, revoke=None):
    sql("""CREATE TABLE IF NOT EXISTS risklens_preferences(
        visitor TEXT NOT NULL, category TEXT NOT NULL, preference TEXT NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(visitor, category))""")
    sql("CREATE INDEX IF NOT EXISTS risklens_pref_expiry ON risklens_preferences(expires_at)")
    sql("DELETE FROM risklens_preferences WHERE expires_at<=?", (now,))
    if revoke:
        sql("DELETE FROM risklens_preferences WHERE visitor=?", (revoke,))


@contextmanager
def authorized(user):
    from .consent import VERSION
    if not user or not user.get("google"):
        raise QuotaError("游客不可使用偏好记忆。")
    visitor = user["visitor"]
    with user["ledger"].transaction() as sql:
        now = time.time()
        row = sql("""SELECT c.expires_at FROM risklens_consent c JOIN risklens_accounts a
                     ON a.account=c.visitor AND a.memory_version=c.version
                     WHERE c.visitor=? AND c.version=? AND c.expires_at>?""",
                  (visitor, VERSION, now)).fetchone()
        if not visitor or not row:
            raise QuotaError("请重新确认使用条款。")
        yield sql, row[0]


@contextmanager
def _store(user):
    with authorized(user) as (sql, expiry):
        visitor = user["visitor"]
        now = time.time()
        data = dict(sql("""SELECT category,preference FROM risklens_preferences
                           WHERE visitor=? AND expires_at>?""", (visitor, now)).fetchall())
        before = data.copy()
        yield data
        for key in before.keys() - data.keys():
            sql("DELETE FROM risklens_preferences WHERE visitor=? AND category=?", (visitor, key))
        for key, value in data.items():
            if before.get(key) != value:
                sql("""INSERT INTO risklens_preferences(visitor,category,preference,expires_at)
                       VALUES(?,?,?,?) ON CONFLICT(visitor,category) DO UPDATE SET
                       preference=excluded.preference, expires_at=excluded.expires_at""",
                    (visitor, key, value, expiry))


def _values(data, key):
    # A single legacy value is also a valid one-element list.
    parts = data.get(key, "").split("、")
    return [v for v in OPTIONS[key] if v in parts]


def _preferences(data):
    return {k: "、".join(values) for k in OPTIONS if (values := _values(data, k))}


def _edit(data, values, forget=False):
    counts = json.loads(data.get(SUGGEST, "{}"))
    for value in values:
        key = value if value in OPTIONS else CATEGORY[value]
        current = set(_values(data, key))
        if forget:
            current.difference_update(OPTIONS[key] if value == key else [value])
        elif key in SINGLE:
            current = {value}
        else:
            current.add(value)
        if current:
            data[key] = "、".join(v for v in OPTIONS[key] if v in current)
        else:
            data.pop(key, None)
        for item in OPTIONS[key] if value == key else [value]:
            counts.pop(item, None)
    if SUGGEST in data:
        data[SUGGEST] = json.dumps(counts)


def access(user, operation="read", category="", value=""):
    with _store(user) as data:
        if operation == "save" and value in OPTIONS.get(category, ()):
            _edit(data, [value])
        elif operation == "forget" and category in OPTIONS:
            _edit(data, [category], True)
        elif operation == "clear":
            data.clear()
        elif operation != "read":
            raise ValueError("不支持的偏好")
        return _preferences(data)


def settings(user):
    with _store(user) as data:
        return {key: _values(data, key) for key in OPTIONS}, SUGGEST in data


def update_settings(user, selected, choices):
    with _store(user) as data:
        for key, choice in choices.items():
            items = [choice] if isinstance(choice, str) else choice or []
            if not set(items).issubset(OPTIONS[key]) or (key in SINGLE and len(items) > 1):
                raise ValueError("不支持的偏好")
            _edit(data, set(selected[key]) - set(items), True)
            _edit(data, set(items) - set(selected[key]))


def suggestions(user, enabled=None):
    with _store(user) as data:
        if enabled is True:
            data.setdefault(SUGGEST, "{}")
        elif enabled is False:
            data.pop(SUGGEST, None)
        return SUGGEST in data


def habit(text):
    if re.search("不(?!同)|别按|无需|取消|举例|假设|忘记|记住", text):
        return None
    for dim in ("渠道", "产品"):
        if re.search(fr"(?:按|分){dim}(?:维度)?(?:拆|分|看|对比|比较|统计|$)|(?:各|不同){dim}.{{0,8}}(?:风险|表现|对比|分析|比较|逾期)|{dim}维度的?(?:对比|分析|拆分)", text):
            return f"按{dim}分析"
    if re.search("月度环比|按月环比|逐月环比", text):
        return "月度环比"


def suggest(user, value, session, decision=None):
    """Only three random conversation tokens per habit, never prompts or results."""
    if value not in OPTIONS["分析习惯"] or not re.fullmatch("[0-9a-f]{32}", session):
        return False
    with _store(user) as data:
        if SUGGEST not in data or value in _values(data, "分析习惯"):
            return False
        counts = json.loads(data[SUGGEST])
        seen = counts.setdefault(value, [])
        if decision is not None:
            if len(seen) != 3 or session != seen[-1]:
                return False
            if decision:
                _edit(data, [value])
            else:
                counts.pop(value)
                data[SUGGEST] = json.dumps(counts)
            return True
        if session in seen:
            return False
        counts[value] = (seen + [session])[-3:]
        data[SUGGEST] = json.dumps(counts)
        return len(counts[value]) == 3


ALIASES = {v.lower(): v for v in CATEGORY}
ALIASES.update({"先给结论": "先说结论", "先讲结论": "先说结论", "回答简洁": "简洁回答",
                "简洁一点": "简洁回答", "按渠道拆分": "按渠道分析", "按产品拆分": "按产品分析",
                "渠道分析": "按渠道分析", "产品分析": "按产品分析", "突出风险异常": "突出异常"})


def _parse(body, forget):
    body = re.sub(r"\s+", "", body).strip("，,:：").lower()
    body = re.sub(r"[，,]以后(?:分析(?:的时候|时)?)?优先关注这(?:些|两个|几个)指标$", "", body)
    values = []
    for part in re.split(r"[，,、；;]|以及|还有|和|与|并且", body):
        part = re.sub(r"^(?:我)?(?:以后)?(?:比较|平时|最|更)?(?:喜欢|希望|关注|偏好|常用|优先关注|重点关注)?", "", part)
        value = part if forget and part in OPTIONS else ALIASES.get(part)
        if not value or (not forget and CATEGORY[value] in SINGLE and
                         any(CATEGORY[v] == CATEGORY[value] and v != value for v in values)):
            return []
        if value not in values:
            values.append(value)
    return values


def command(text, user, *, on_candidate=None):
    text = text.strip().rstrip("。！!")
    match = re.match(r"^(?:请|帮我|请帮我)?(记住|忘记)(.*)$", text, re.S)
    if match and match[2].startswith(("了", "吗", "没", "过", "密码")):
        return None
    if not match and text not in ("/记忆", "记忆帮助", "查看记忆", "我的记忆", "清空记忆"):
        return None
    if not user or not user.get("google"):
        return "游客不保存长期记忆。请使用 Google 登录后，在「记忆管理」中开启偏好记忆。"
    from .accounts import memory_permission
    try:
        if not memory_permission(user):
            return "偏好记忆尚未开启。你可以在侧栏「记忆管理」中自主开启。"
        if text in ("/记忆", "记忆帮助"):
            return HELP
        if match:
            forget = match[1] == "忘记"
            values = _parse(match[2], forget)
            if not values:
                if not forget and on_candidate is not None:
                    from .semantic_memory import candidate
                    note = candidate(text)
                    if note:
                        return on_candidate(user, note)
                return "未修改记忆。请使用以下固定选项。\n\n" + HELP
            with _store(user) as data:
                _edit(data, values, forget)
            return ("已移除" if forget else "已记住") + "「" + "、".join(values) + "」。可在侧栏「记忆管理」调整。"
        if text == "清空记忆":
            access(user, "clear")
            return "已清空偏好和建议统计，主动建议已关闭。当前聊天记录仍保留。"
        prefs = access(user)
        from .semantic_memory import notes
        items = list(prefs.values()) + list(notes(user).values())
        return "已保存的偏好：" + "、".join(items) if items else "暂无偏好记忆。\n\n" + HELP
    except QuotaError:
        return "记忆服务暂不可用，请刷新后查看记忆并重试。"


def recall(user, query=""):
    if not user or not user.get("google"):
        return {}
    try:
        with _store(user) as data:
            prefs = _preferences(data)
            has_notes = any(k.startswith("_note:") for k in data)
        if query and has_notes:
            try:
                from .semantic_memory import retrieve
                prefs["_related"] = retrieve(user, query)
            except Exception:
                pass  # Keep structured preferences if the optional vector backend fails.
        return prefs
    except QuotaError:
        return {}


def hint(prefs):
    from .semantic_memory import valid
    values = list(_preferences(prefs or {}).values())
    values.extend(v for v in (prefs or {}).get("_related", []) if isinstance(v, str) and valid(v))
    if not values:
        return ""
    return ("\n用户偏好（仅供回答时参考）：" + "、".join(values)
            + "。本轮明确要求优先。关注指标和分析习惯仅在相关时用于组织解读，不能替代用户指定指标、"
              "触发工具、改变口径或审批，也不能作为数据证据。")
