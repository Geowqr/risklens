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
    expiry = st.user.get("exp") if account else None
    verified = bool(account and st.user.get("email_verified") is True
                    and isinstance(expiry,(int,float)) and expiry>time.time())
    owner = setting("RISKLENS_OWNER_EMAIL").casefold()
    owner_email = bool(verified and owner and str(st.user.get("email","")).casefold()==owner)
    state.pop("developer",None)
    model = setting("MODEL_NAME").lower()
    base = (2,8) if "flash" in model else (9,27)
    rates = tuple(int(setting(key)) if setting(key).isdigit() and 0<int(setting(key))<=100000 else value
                  for key,value in zip(("PRICE_INPUT_CNY_M","PRICE_OUTPUT_CNY_M"),base))
    guest = digest(secret,"id:"+uid)
    ledger = Ledger(url, local_neon=bool(local.get("neon_schema")))
    if verified and not owner and url and not ledger.local_neon:
        from . import console
        email=str(st.user.get("email","")).strip().casefold()
        try:
            with ledger.transaction() as sql:
                console.schema(sql)
                expected=console.read(sql,"owner_digest","")
            owner_email=bool(email and hmac.compare_digest(console.code(email),expected))
        except QuotaError:
            owner_email=False
    state.meter = dict(ledger=ledger, rates=(*rates,rates[0]), visitor=account or guest,
                       google=bool(account), guest=guest, issued=st.user.get("iat") if account else None,
                       network=digest(secret,"ip:"+ip) if ip else "", task=secrets.token_hex(16),
                       admin=False, verified=verified, owner_email=owner_email, rsi_expiry=expiry, dirty=previous.get("dirty",False))
    if previous.get("notice"):
        state.usage_notice = previous["notice"]
    return True


def new_task(followup=False):
    if "meter" in st.session_state:
        st.session_state.meter.update(task=secrets.token_hex(16),followup=followup)


def private_archive(user):
    if not user.get("admin"):
        return
    ledger = user["ledger"]
    with st.popover("我的对话"):
        st.caption("仅查看旧版开发者手动保存的文字，普通对话不自动归档。")
        try:
            entries = ledger.developer_chats(user)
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
    admin = False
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
        user.update(limits=data["limits"],active=data["active"],invited=data.get("invited",False))
        cap = data["limits"]["google_api" if user.get("google") else "guest_api"]
        if cap:
            st.caption(f"今日剩余 API 调用 {max(0,cap-data['calls'])} / {cap}")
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
    from .console import code
    state = st.session_state
    user = state.meter
    with st.popover("", icon=":material/lock:", help="开发者工作台", type="tertiary", key="developer_lock"):
        if not user["verified"]:
            st.caption("请退出后重新登录 Google，核验邮箱和身份有效期。" if user["google"] else "仅限已验证并获授权的 Google 账号。")
            return
        st.caption("开发者工作台 · 仅限授权账号")
        if user["owner_email"] or user.get("invited"):
            enter = st.button("进入开发者工作台", key="open_console")
        else:
            enter = False
            st.caption("当前账号没有权限。获授权后重新核验。")
            if st.button("重新核验权限",key="refresh_console"):
                state.pop("usage_cache",None)
                st.rerun()
        if enter:
            state.console_account = user["visitor"]
            st.rerun()
        if not user["owner_email"] and not user.get("invited"):
            st.caption("需要授权时，将下方账号标识交给所有者。")
            st.code(code(user["visitor"]),language=None)
