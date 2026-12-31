"""Explicit, account-scoped preferences. No free text crosses the store boundary."""
from .usage import QuotaError

OPTIONS = {
    "详略": ("简洁回答", "详细解释"),
    "顺序": ("先说结论", "先讲过程"),
    "指标": ("DPD30+本金占比", "DPD30+账户占比", "Vintage", "迁徙率"),
}
HELP = ("在主对话发送「记住：先说结论」即可保存，同类新值覆盖旧值。"
        "发送「查看记忆」「忘记：顺序」或「清空记忆」管理偏好。\n\n"
        + "\n\n".join(f"{k} · {' / '.join(v)}" for k, v in OPTIONS.items())
        + "\n\n同一账号共享，随本次同意到期或撤回失效。仅用于模型回答，不能改变计算口径。")


def cleanup(sql, now, revoke=None):
    sql("""CREATE TABLE IF NOT EXISTS risklens_preferences(
        visitor TEXT NOT NULL, category TEXT NOT NULL, preference TEXT NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(visitor, category))""")
    sql("CREATE INDEX IF NOT EXISTS risklens_pref_expiry ON risklens_preferences(expires_at)")
    sql("DELETE FROM risklens_preferences WHERE expires_at<=?", (now,))
    if revoke:
        sql("DELETE FROM risklens_preferences WHERE visitor=?", (revoke,))


def access(user, operation="read", category="", value=""):
    from .consent import VERSION
    import time
    if not user or not user.get("google"):
        raise QuotaError("游客不可使用偏好记忆。")
    visitor = user["visitor"]
    with user["ledger"].transaction() as sql:
        now = time.time()
        row = sql("""SELECT c.expires_at FROM risklens_consent c
                     JOIN risklens_accounts a ON a.account=c.visitor AND a.memory_version=c.version
                     WHERE c.visitor=? AND c.version=? AND c.expires_at>?""", (visitor, VERSION, now)).fetchone()
        if not visitor or not row:
            raise QuotaError("请重新确认使用条款。")
        if operation == "save" and value in OPTIONS.get(category, ()):
            sql("""INSERT INTO risklens_preferences(visitor,category,preference,expires_at)
                   VALUES(?,?,?,?) ON CONFLICT(visitor,category) DO UPDATE SET
                   preference=excluded.preference, expires_at=excluded.expires_at""",
                (visitor, category, value, row[0]))
        elif operation == "forget" and category in OPTIONS:
            sql("DELETE FROM risklens_preferences WHERE visitor=? AND category=?", (visitor, category))
        elif operation == "clear":
            sql("DELETE FROM risklens_preferences WHERE visitor=?", (visitor,))
        elif operation != "read":
            raise ValueError("不支持的偏好")
        rows = sql("SELECT category,preference FROM risklens_preferences WHERE visitor=? AND expires_at>?",
                   (visitor, now)).fetchall()
        return {k: v for k, v in rows if v in OPTIONS.get(k, ())}


def command(text, user):
    text = text.strip().rstrip("。")
    if text in ("/记忆", "记忆帮助", "查看记忆", "我的记忆", "清空记忆") or text.startswith(("记住：", "记住:", "忘记：", "忘记:")):
        if not user or not user.get("google"):
            return "游客不保存长期记忆。请使用 Google 登录后，在「记忆管理」中开启偏好记忆。"
        from .accounts import memory_permission
        try:
            if not memory_permission(user):
                return "偏好记忆尚未开启。你可以在侧栏「记忆管理」中自主开启。"
        except QuotaError:
            return "暂时无法核验记忆授权，请稍后重试。"
    if text in ("/记忆", "记忆帮助"):
        return HELP
    if text in ("查看记忆", "我的记忆", "清空记忆"):
        op = "clear" if text == "清空记忆" else "read"
        key = value = ""
    elif text.startswith(("记住：", "记住:", "忘记：", "忘记:")):
        op = "save" if text.startswith("记住") else "forget"
        value = text[3:].strip().replace(" ", "")
        key = next((k for k, values in OPTIONS.items() if value in values), "")
        if op == "forget" and value in OPTIONS:
            key = value
        if not key or (op == "forget" and value != key):
            return "未修改记忆。请使用以下固定选项。\n\n" + HELP
    else:
        return None
    try:
        prefs = access(user, op, key, value)
    except QuotaError:
        return "记忆服务暂不可用，请刷新后查看记忆并重试。"
    if op == "clear":
        return "已清空本账号的偏好记忆。当前聊天记录仍保留。"
    if op == "forget":
        return f"已移除「{key}」偏好。"
    if op == "save":
        return f"已记住「{value}」。本账号的新对话也会使用，直到撤回同意或同意到期。"
    return "已保存的偏好：" + "、".join(prefs[k] for k in OPTIONS if k in prefs) if prefs else "暂无偏好记忆。\n\n" + HELP


def recall(user):
    if not user or not user.get("google"):
        return {}
    try:
        return access(user)
    except QuotaError:
        return {}


def hint(prefs):
    values = [prefs[k] for k in OPTIONS if prefs and prefs.get(k) in OPTIONS[k]]
    if not values:
        return ""
    return ("\n用户偏好（仅供回答时参考）：" + "、".join(values)
            + "。本轮明确要求优先。关注指标仅在相关时用于组织解读，不能替代用户指定指标、"
              "触发工具、改变口径或审批，也不能作为数据证据。")
