"""Visitor agreement for all RiskLens pages."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import time
import streamlit as st

from .usage import QuotaError, day


TERMS = """
**仅供个人学习和非商业体验。请使用合成数据，不要提交真实客户资料、身份证号、银行账号、征信记录、密码或商业秘密。**

**1　收集与使用**

为提供对话、数据清洗、分析、看板和报告功能，RiskLens 会处理您主动提交的问题、文件、表格、操作指令和相应的分析结果。请确保您有权使用所提交的内容。您可以不上传文件，改用体验数据。

**2　第三方服务与数据流向**

应用由 Streamlit Community Cloud 托管。使用 AI 功能时，问题、相关对话、表格字段、样例值、统计结果或报告片段可能发送给配置的第三方大模型服务商，用于理解指令和生成回答。云端使用 Neon 数据库保存同意和用量记录。相关服务可能在境外处理数据，其日志和保存期限受各自政策约束。请勿提交个人信息或需要保密的数据。

**3　访客识别与保存期限**

应用读取签名 Cookie 识别当前浏览器。同意后，浏览器保存 30 天的随机访客凭证。数据库保存访客标识的带密钥摘要、协议版本、同意时间及到期时间，不以 IP 地址判定您是否同意。自勾选确认起 30 天内无需重复确认，访问不会延长有效期。到期须再次同意。共用浏览器的其他人可能沿用此选择。

为计算额度、控制成本和防止滥用，应用记录访客与 IP 地址的摘要、请求时间、任务标识、调用用途、次数、Token 和费用等。用量表不保存原始 IP、对话正文或上传文件。应用在核验协议时清理已满 30 天的同意和用量记录。服务休眠期间可能延迟至恢复访问时清理。结束会话不代表第三方日志或已下载的副本同步删除。

**4　AI 局限与风险承担**

**AI 可能生成错误、遗漏、过时或虚构的内容。所有输出均不构成投资建议、授信意见或其他专业意见，也不保证收益。** 请核对原始数据、指标口径和计算结果，不得仅凭本工具作出投资、放贷、拒贷或催收决定。在法律允许的范围内，您自行承担依据输出作出决策、使用或传播结果的风险。本条款不免除依法不得免除的责任。

**5　知识产权与使用限制**

未经相应权利人事先书面许可，不得复制、改编、转载、分发、出售、出租本应用的受保护代码、设计、文档或知识库，不得将本应用或其输出用于商业服务、商业部署、转售或其他直接、间接牟利活动。依法享有的权利、您自有材料的权利及第三方许可另有规定的除外。

**6　撤回与联系**

您可以拒绝并退出，或在侧栏「免责声明」中撤回同意并结束当前会话。撤回会删除本浏览器的同意记录，不影响撤回前已完成的处理和必要的额度记录。清除 Cookie、换浏览器、凭证到期或协议变更后需要重新确认。

如需查询、更正、删除相关信息，或咨询授权和条款，请联系 [geowqr@163.com](mailto:geowqr@163.com)。请勿在邮件中发送密码、完整 Cookie 或客户数据。
"""

# Text edits invalidate the previous agreement. App version changes alone do not.
VERSION = "1.0-" + hashlib.sha256(TERMS.encode()).hexdigest()[:16]


_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="visitor")


def _lookup(ledger, visitor, decision):
    # No Streamlit objects or session state in worker threads.
    snapshot = {}
    accepted = ledger.consent(visitor, VERSION, decision=decision, snapshot=snapshot)
    return accepted, snapshot


def start_lookup(*, grant=False):
    state = st.session_state
    user = state.meter
    if not grant and (state.get("new_visitor") or state.get("terms_declined") or state.get("consent_check")):
        return
    key = (user["visitor"], VERSION)
    if state.get("visitor_job", (None,))[0] != key:
        state.visitor_job = (key, _workers.submit(_lookup, user["ledger"], key[0], True if grant else None), grant)


@st.fragment(run_every=0.15)
def _watch_lookup():
    job = st.session_state.get("visitor_job")
    if job and job[1].done():
        st.rerun()


def lookup_pending():
    job = st.session_state.get("visitor_job")
    if job and not job[1].done():
        _watch_lookup()
        return True
    return False


def _record(decision=None):
    user = st.session_state.meter
    state = st.session_state
    visitor = user["visitor"]
    key = (visitor, VERSION)
    if decision is None:
        if state.get("new_visitor") and not state.get("visitor_job"):
            return False
        cached = state.get("consent_check")
        if cached and cached[0] == key and time.time() < cached[1]:
            return True
    state.pop("consent_check", None)
    job = state.get("visitor_job")
    if decision is None and job and job[0] == key:
        try:
            accepted, snapshot = job[1].result()
            if accepted and job[2]:
                state.refresh_visitor_cookie = True
        finally:
            state.pop("visitor_job", None)
    else:
        accepted, snapshot = _lookup(user["ledger"], visitor, decision)
    if not accepted and decision is None:
        state.new_visitor = True
    if accepted:
        state.new_visitor = False
        now = snapshot["now"]
        state.consent_check = (key, min(snapshot["expiry"], now + 30))
        if not user["admin"]:
            state.usage_cache = ((visitor, False, day(now)), now, snapshot["data"])
    return accepted


def _terms():
    st.caption("RiskLens · 协议版本 1.0 · 2026 年 12 月 16 日")
    with st.container(height=340, border=True, key="terms_body"):
        st.markdown(TERMS)


@st.dialog("免责声明与隐私协议", width="medium", dismissible=False)
def _welcome():
    _terms()
    checked = st.checkbox("我已阅读并同意《免责声明与隐私协议》的全部条款", key="terms_check")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("不同意", key="terms_decline"):
            st.session_state.terms_declined = True
            st.rerun()
        if st.button("同意并开始使用", type="primary", disabled=not checked, key="terms_accept") and checked:
            start_lookup(grant=True)
            st.rerun()


@st.dialog("免责声明与隐私协议", width="medium")
def review_terms():
    _terms()
    st.caption("撤回将清空当前会话，请先下载需要保留的文件。")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("撤回同意并退出", key="terms_revoke"):
            try:
                _record(False)
            except QuotaError:
                st.error("撤回未完成，请稍后重试或联系 geowqr@163.com。")
                return
            visitor_id = st.session_state.visitor_id
            st.session_state.clear()
            st.session_state.visitor_id = visitor_id
            st.session_state.terms_declined = True
            st.rerun()
        if st.button("返回", type="primary", key="terms_return"):
            st.rerun()


def require_consent(*, preview=False):
    if st.session_state.get("terms_declined"):
        st.info("您尚未同意当前协议，工作台已关闭。您可以关闭此页面或重新查看条款。")
        if st.button("重新查看协议"):
            st.session_state.pop("terms_declined")
            st.rerun()
        st.stop()
    try:
        accepted = _record()
    except QuotaError:
        st.error("暂时无法核验协议状态，请稍后重试。")
        if st.button("重新核验"):
            st.rerun()
        st.stop()
    if not accepted:
        _welcome()
        st.stop()
    if preview:
        st.rerun()


@st.fragment
def save_cookie():
    if st.session_state.get("refresh_visitor_cookie"):
        from .usage_view import browser_cookie
        saved = browser_cookie(st.session_state.visitor_token)
        if saved is not None:
            st.session_state.pop("refresh_visitor_cookie")
            st.session_state.cookie_blocked = saved != "saved"
    if st.session_state.get("cookie_blocked"):
        st.warning("浏览器未保存访客凭证。重新打开页面可能无法恢复今日额度，请允许本站使用 Cookie。")
