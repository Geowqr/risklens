"""Anonymous identity, one logical task per submission, and sidebar metering."""
import hashlib
import hmac
import os
import re
import secrets
import time
import streamlit as st
from datetime import datetime
from . import accounts
from .usage import CST, PERSONAL_LIMIT, task_limit, Ledger, QuotaError, day, UNAVAILABLE


def setting(key):
    try:
        return str(st.secrets.get(key,os.getenv(key,""))).strip()
    except (FileNotFoundError,RuntimeError):
        return os.getenv(key,"").strip()


def digest(secret,value):
    return hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest()


_cookie_component = st.components.v2.component("risklens_visitor", js="""
export default function({data, setStateValue}) {
    const read = () => document.cookie.split(";").map(s => s.trim())
        .find(s => s.startsWith("risklens_v1="))?.slice("risklens_v1=".length) || "";
    let value = "";
    try {
        if (data.token) {
            const base = "risklens_v1=" + data.token + "; Path=/; Max-Age=" + data.age;
            const secure = location.protocol === "https:";
            document.cookie = base + "; SameSite=Lax" + (secure ? "; Secure" : "");
            if (secure && read() !== data.token)
                document.cookie = base + "; SameSite=None; Secure; Partitioned";
        }
        value = read();
    } catch {}
    setStateValue("result", data.token ? (value === data.token ? "saved" : "blocked") : value);
}
""")


def browser_cookie(token=""):
    from .usage import RETENTION
    result = _cookie_component(key="visitor_save" if token else "visitor_read",
                               data={"token": token, "age": RETENTION},
                               on_result_change=lambda: None)
    return result.result


_login_bridge = st.components.v2.component("risklens_login_choice", js="""
export default function({data, setStateValue, parentElement}) {
    const key = "risklens_login_ticket";
    let result = "";
    try {
        if (data.ticket) {
            sessionStorage.setItem(key, data.ticket);
            result = sessionStorage.getItem(key) === data.ticket ? "saved" : "blocked";
        } else {
            const el = parentElement.host || parentElement;
            if (el.__returned) return;
            el.__returned = true;
            result = sessionStorage.getItem(key) || "";
            sessionStorage.removeItem(key);
        }
    } catch { result = "blocked"; }
    setStateValue("result", result);
}
""")


def login_ticket(ticket=""):
    return _login_bridge(key="login_write" if ticket else "login_read",
                         data={"ticket": ticket}, on_result_change=lambda: None).result


def verified_uid(secret, cookie):
    if not isinstance(cookie, str) or not re.fullmatch(r"[0-9a-f]{32}\.[0-9a-f]{64}", cookie):
        return None
    uid, sig = cookie.split(".")
    return uid if hmac.compare_digest(digest(secret, "cookie:" + uid), sig) else None


def begin():
    from dotenv import load_dotenv
    from pathlib import Path
    load_dotenv(Path(__file__).resolve().parents[1]/".env",override=False)
    state = st.session_state
    url = setting("NEON_DATABASE_URL")
    secret = setting("VISITOR_SECRET") or setting("MODEL_API_KEY") or "local-demo"
    _, local = accounts.config()
    try:
        account = accounts.identity()
    except ValueError as error:
        st.error(str(error))
        if st.button("退出登录", key="google_invalid"):
            accounts.logout()
        st.stop()
    if "account_key" in state and state.account_key != account:
        event = state.get("turn_event")
        if event is not None:
            event.set()
        state.clear()
        st.rerun()
    state.account_key = account
    if "visitor_id" not in state:
        uid = verified_uid(secret, st.context.cookies.get("risklens_v1"))
        if not uid:
            cookie = browser_cookie()
            if cookie is None:
                return False
            uid = verified_uid(secret, cookie)
        state.new_visitor = not uid and not account
        state.visitor_id = uid or secrets.token_hex(16)
    uid = state.visitor_id
    state.visitor_token = uid+"."+digest(secret,"cookie:"+uid)
    if not account and state.get("login_departure"):
        ticket = state.login_departure
        saved = browser_cookie(state.visitor_token)
        stored = login_ticket(ticket)
        if saved is None or stored is None:
            st.caption("正在准备 Google 登录…")
            st.stop()
        state.pop("login_departure", None)
        if saved == stored == "saved":
            st.login()
            st.stop()
        st.warning("浏览器未能保存本次选择。请允许本站 Cookie 和标签页存储后重试。")
    if account and "login_return" not in state:
        issued = st.user.get("iat")
        token = login_ticket() if issued and st.context.cookies.get("risklens_v1") else ""
        if token is None:
            return False
        state.login_return = (token, issued) if token and token != "blocked" else None
    ip = str(st.context.ip_address or "")
    previous = state.get("meter",{})
    password = setting("ADMIN_PASSWORD")
    admin = len(password)>=16 and hmac.compare_digest(state.get("developer",""),digest(secret,"admin:"+password))
    model = setting("MODEL_NAME").lower()
    base = (2,8) if "flash" in model else (9,27)
    rates = tuple(int(setting(key)) if setting(key).isdigit() and 0<int(setting(key))<=100000 else value
                  for key,value in zip(("PRICE_INPUT_CNY_M","PRICE_OUTPUT_CNY_M"),base))
    guest = digest(secret,"id:"+uid)
    ledger = Ledger(url, local_neon=bool(local.get("neon_schema")))
    state.meter = dict(ledger=ledger, rates=(*rates,rates[0]), visitor=account or guest,
                       google=bool(account), guest=guest,
                       network=digest(secret,"ip:"+ip) if ip else "", task=secrets.token_hex(16),
                       admin=admin, dirty=previous.get("dirty",False))
    if previous.get("notice"):
        state.usage_notice = previous["notice"]
    return True


def new_task(followup=False):
    if "meter" in st.session_state:
        st.session_state.meter.update(task=secrets.token_hex(16),followup=followup)


def authenticate():
    now=time.monotonic()
    attempts=[t for t in st.session_state.get("dev_attempts",[]) if now-t<300]
    if len(attempts)>=5:
        st.session_state.usage_notice="验证次数过多，请五分钟后重试。"
        return
    password = setting("ADMIN_PASSWORD")
    secret = setting("VISITOR_SECRET") or setting("MODEL_API_KEY") or "local-demo"
    value = st.session_state.pop("admin_input","")
    if len(password)>=16 and hmac.compare_digest(value.encode(),password.encode()):
        st.session_state.developer = digest(secret,"admin:"+password)
        st.session_state.dev_attempts=[]
    else:
        st.session_state.dev_attempts=attempts+[now]
        st.session_state.usage_notice = "开发者验证未通过。"


def private_archive(user):
    if not user.get("admin"):
        return
    ledger = user["ledger"]
    with st.popover("我的对话"):
        st.caption("只保存开发者模式下的主对话文字，不含上传文件。再次保存会更新同一对话。")
        if not ledger.url:
            st.caption("当前使用本机 SQLite，实例重建后存档可能丢失。")
        messages = st.session_state.get("chat_display", [])
        save = st.button("保存当前对话", disabled=not any(m.get("developer_only") for m in messages))
        try:
            entries = ledger.developer_chats(user, messages if save else ())
            if save:
                st.success("对话已保存")
            if entries:
                labels = {key: datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d %H:%M:%S") + " · " + key[:6]
                          for key, ts in entries}
                selected = st.selectbox("查看已保存对话", list(labels), index=None, format_func=labels.get)
                if selected:
                    for m in ledger.developer_chats(user, selected=selected):
                        st.text(("我" if m["role"] == "user" else "RiskLens") + "  " + m["text"])
        except QuotaError:
            st.error("无法访问对话存档，请检查数据库连接和权限。")


def sidebar():
    user = st.session_state.meter
    admin = user["admin"]
    if admin:
        st.caption("开发者模式 · 对话和 Token 不限")
        private_archive(user)
        if st.button("退出开发者模式"):
            from .ui import reset
            reset()
            st.session_state.pop("developer", None)
            st.rerun()
    if not admin:
        accounts.controls(user)
    now = time.time()
    cache = st.session_state.get("usage_cache")
    try:
        if not cache or cache[0] != (user["visitor"],admin,day(now)) or user["dirty"] or now-cache[1]>30:
            data = user["ledger"].read(user["visitor"],admin)
            st.session_state.usage_cache = ((user["visitor"],admin,day(now)),now,data)
            user["dirty"] = False
        else:
            data = cache[2]
        if admin:
            total = data["all"]
            st.caption(f"全站 {total['visitors']} 人 · {total['turns']} 轮 · {total['calls']} 次调用")
            st.caption(f"{total['tokens']:,} Token")
            with st.popover("用量明细"):
                st.caption("Neon PostgreSQL" if user["ledger"].url else "临时 SQLite · 重启可能重置")
                for purpose,n,a,b,c in data["details"]:
                    st.text(f"{purpose} · {n} 次 · 输入 {a} / 输出 {b}")
                st.caption("含未结算预留，返回用量后结算。")
            return
        limit = task_limit(user)
        left = max(0,limit-data["turns"])
        percent = max(0, PERSONAL_LIMIT - data["cost"]) * 100 // PERSONAL_LIMIT
        st.html(f"""
            <section class="rl-quota" aria-label="今日体验额度">
                <b>今日体验额度</b>
                <label>剩余任务 <span>{left} / {limit}</span>
                    <meter max="{limit}" value="{left}"></meter>
                </label>
                <label>剩余费用预算 <span>{percent}%</span>
                    <meter max="100" value="{percent}"></meter>
                </label>
                <small>一次任务可含多次调用 · 北京时间 00:00 重置</small>
            </section>
        """)
        if not user["ledger"].url:
            st.caption("临时计量 · 实例重建后可能重置")
    except QuotaError:
        st.caption(UNAVAILABLE)


def developer_access():
    if st.session_state.meter["admin"] or len(setting("ADMIN_PASSWORD")) < 16:
        return
    with st.popover("", icon=":material/lock:", help="开发者登录", type="tertiary", key="developer_lock"):
        with st.form("developer_mode", clear_on_submit=True):
            st.text_input("开发者密码", type="password", key="admin_input", max_chars=256)
            st.form_submit_button("验证", on_click=authenticate)

