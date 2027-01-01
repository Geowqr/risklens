"""Google identity comes exclusively from Streamlit's validated OIDC session."""
import hashlib
import hmac
import time
import secrets

import streamlit as st

from .usage import QuotaError, day

GOOGLE = "https://accounts.google.com"


def config():
    try:
        auth = st.secrets.get("auth", {})
        local = st.secrets.get("risklens_local", {})
        return auth, local
    except (FileNotFoundError, RuntimeError):
        return {}, {}


def enabled():
    auth, _ = config()
    return bool(auth.get("client_id") and auth.get("client_secret") and
                auth.get("server_metadata_url") == GOOGLE + "/.well-known/openid-configuration")


def subject(claims, key):
    if claims.get("is_logged_in") is not True:
        return None
    sub = claims.get("sub")
    if (claims.get("iss") not in (GOOGLE, "accounts.google.com")
            or not isinstance(sub, str) or not sub.strip() or not key):
        raise ValueError("无法核验 Google 身份，请退出并重新登录。")
    return "google:" + hmac.new(key.encode(), ("google:" + sub).encode(), hashlib.sha256).hexdigest()


def identity():
    if not enabled() or not st.user.get("is_logged_in", False):
        return None
    _, local = config()
    key = local.get("identity_key") or st.secrets.get("ACCOUNT_IDENTITY_KEY", "")
    return subject(st.user, key)


def login_schema(sql):
    sql("""CREATE TABLE IF NOT EXISTS risklens_login_choices(
        ticket TEXT PRIMARY KEY, guest TEXT NOT NULL, version TEXT NOT NULL,
        created DOUBLE PRECISION NOT NULL, remember INTEGER NOT NULL)""")


def prepare_login(user, remember, *, upgrade=False):
    from .consent import VERSION
    now = time.time()
    token = secrets.token_hex(32)
    with user["ledger"].transaction() as sql:
        login_schema(sql)
        if upgrade and not sql("""SELECT 1 FROM risklens_consent
                WHERE visitor=? AND version=? AND expires_at>?""",
                (user["visitor"], VERSION, now)).fetchone():
            return None
        sql("DELETE FROM risklens_login_choices WHERE created<=?", (now-600,))
        sql("INSERT INTO risklens_login_choices VALUES(?,?,?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), user["guest"], VERSION, now, int(remember)))
    return token


def consume_login(sql, guest, version, now, handoff):
    # Called inside the same transaction as account consent. Never trust client flags.
    token, issued = handoff
    if not isinstance(token, str) or len(token) != 64 or not isinstance(issued, (int, float)):
        return None
    row = sql("""DELETE FROM risklens_login_choices
        WHERE ticket=? AND guest=? AND version=? AND created>? AND created<=?
        RETURNING remember""", (hashlib.sha256(token.encode()).hexdigest(),
                               guest, version, now-600, issued+1)).fetchone()
    return bool(row[0]) if row else None


def schema(sql):
    sql("""CREATE TABLE IF NOT EXISTS risklens_accounts(
        account TEXT PRIMARY KEY, created_at DOUBLE PRECISION NOT NULL,
        memory_version TEXT NOT NULL DEFAULT '', memory_since DOUBLE PRECISION)""")
    sql("""CREATE TABLE IF NOT EXISTS risklens_guest_tasks(
        task TEXT PRIMARY KEY, d TEXT NOT NULL, account TEXT NOT NULL)""")
    sql("CREATE INDEX IF NOT EXISTS risklens_guest_tasks_day ON risklens_guest_tasks(d,account)")


def register(ledger, account, guest):
    """Transfer quota only. Never copy anonymous messages, preferences or approvals."""
    now = time.time()
    with ledger.transaction() as sql:
        schema(sql)
        attach(sql, account, guest, now)


def attach(sql, account, guest, now):
    today = day(now)
    sql("INSERT INTO risklens_accounts(account,created_at) VALUES (?,?) ON CONFLICT(account) DO NOTHING",
        (account, now))
    sql("DELETE FROM risklens_guest_tasks WHERE d<?", (today,))
    sql("""INSERT INTO risklens_guest_tasks(task,d,account)
        SELECT task,d,? FROM risklens_usage WHERE visitor=? AND d=? AND turns=1
        ON CONFLICT(task) DO NOTHING""", (account, guest, today))


def memory_permission(user, decision=None):
    from .consent import VERSION
    if not user.get("google"):
        return False
    account = user["visitor"]
    with user["ledger"].transaction() as sql:
        now = time.time()
        row = sql("""SELECT a.memory_version FROM risklens_accounts a
            JOIN risklens_consent c ON c.visitor=a.account
            WHERE a.account=? AND c.version=? AND c.expires_at>?""", (account, VERSION, now)).fetchone()
        if not row:
            raise QuotaError("请重新确认使用协议。")
        if decision is None:
            return row[0] == VERSION
        sql("UPDATE risklens_accounts SET memory_version=?,memory_since=? WHERE account=?",
            (VERSION if decision else "", now if decision else None, account))
        if not decision:
            sql("DELETE FROM risklens_preferences WHERE visitor=?", (account,))
        return decision


def logout():
    event = st.session_state.get("turn_event")
    if event is not None:
        event.set()
    st.session_state.clear()
    st.logout()
    st.stop()


def login_controls(*, welcome, terms_ok):
    if not enabled():
        st.caption("当前环境未配置 Google 登录。")
        return
    auth, _ = config()
    origin = auth["redirect_uri"].split("/oauth2callback")[0]
    if st.context.url and not (st.context.url == origin or st.context.url.startswith(origin + "/")):
        st.link_button("前往登录地址", origin)
        return
    ok = st.checkbox("同意使用 Google 账号标识和邮箱验证身份", key="google_check")
    remember = st.checkbox("登录后开启偏好记忆（可选）", key="login_memory",
        help="仅保存你主动指定的固定偏好，可跨设备使用，回答时可能发给模型。"
             "可在侧栏关闭并删除。未勾选保留原设置，新账号默认关闭。")
    st.caption("账号标识以摘要保存，邮箱仅用于显示。")
    if not welcome:
        st.caption("登录会结束当前会话，请先下载文件。")
    ready = terms_ok and ok
    if st.button("使用 Google 登录", key="google_login", disabled=not ready, width="stretch",
                 type="primary" if welcome else "secondary") and ready:
        try:
            ticket = prepare_login(st.session_state.meter, remember, upgrade=not welcome)
        except QuotaError:
            st.error("暂时无法记录登录选择，请稍后重试。")
            return
        if ticket:
            st.session_state.login_departure = ticket
        else:
            st.session_state.pop("consent_check", None)
        st.rerun()


@st.dialog("升级至 Google 账号")
def upgrade():
    st.write("默认每天 30 次任务，实际以侧栏为准，扣除本浏览器今天已用的游客任务。不会迁移访客对话和文件。")
    login_controls(welcome=False, terms_ok=True)


@st.dialog("账号与偏好记忆")
def preferences():
    user = st.session_state.meter
    if not user.get("google"):
        st.stop()
    try:
        active = memory_permission(user)
        st.write("偏好记忆已开启" if active else "偏好记忆未开启")
        st.caption("开启后，可保存固定偏好和你确认的分析习惯。偏好可跨设备使用，"
                   "回答时可能发送给模型，最晚随本次协议到期失效。关闭后删除已保存偏好。")
        if active:
            from .memory import OPTIONS, SINGLE, settings, suggestions, update_settings
            selected, active_suggestions = settings(user)
            with st.form("memory_preferences", border=False):
                choices = {}
                for key, options in OPTIONS.items():
                    single = key in SINGLE
                    default = next(iter(selected[key]), None) if single else selected[key]
                    choices[key] = st.pills(key, options, default=default,
                                            selection_mode="single" if single else "multi")
                if st.form_submit_button("保存偏好"):
                    update_settings(user, selected, choices)
                    st.session_state.pop("memory_offer", None)
                    st.rerun()
            from .semantic_memory import notes, forget
            saved = notes(user)
            st.markdown(f"**语义记忆 · {len(saved)}/20**")
            st.caption("主对话示例「记住，我分析逾期时习惯先排查客群结构变化」。模型仅提取当前候选文字，消耗一次模型任务，确认后写入。")
            for key, note in saved.items():
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.write(note)
                    if st.button("删除", key="drop_" + key, help="删除这条语义记忆"):
                        forget(user, key)
                        st.rerun()
            st.caption("主动建议默认关闭。开启后仅统计渠道、产品、月度环比请求，每项最多保留 3 个随机对话标识。"
                       "在 3 个不同对话中提出相同需求后询问，确认才保存为偏好。关闭建议会删除统计。")
            if st.button("关闭主动建议并删除统计" if active_suggestions else "开启主动建议", key="memory_suggest"):
                suggestions(user, not active_suggestions)
                st.session_state.pop("memory_offer", None)
                st.rerun()
            if st.button("关闭并删除偏好", key="memory_disable"):
                st.session_state.pop("semantic_offer", None)
                memory_permission(user, False)
                st.session_state.pop("memory_offer", None)
                st.rerun()
        else:
            ok = st.checkbox("我同意保存并使用账号偏好", key="memory_check")
            if st.button("开启偏好记忆", key="memory_enable", disabled=not ok) and ok:
                memory_permission(user, True)
                st.rerun()
    except QuotaError:
        st.warning("暂时无法管理偏好，请重新核验授权或稍后重试。")
    st.caption("普通账号不保存历史对话。")


def controls(user):
    if user.get("google"):
        email = st.user.get("email", "") if st.user.get("email_verified") is True else ""
        st.caption("Google 账号" + (f" · {email}" if email else ""))
        with st.container(horizontal=True, gap="small"):
            if st.button("记忆管理", key="account_memory"):
                preferences()
            if st.button("退出登录", key="google_logout"):
                logout()
    elif enabled():
        if st.button("Google 登录 · 默认每日 30 次", key="upgrade_google", width="stretch"):
            upgrade()

