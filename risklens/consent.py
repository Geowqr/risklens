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

线上版本由 Streamlit Community Cloud 托管，本地版本在本机运行。我们使用 Neon PostgreSQL 保存协议、用量和授权的账号偏好。使用模型时，问题、相关对话、字段、样例、汇总结果及偏好可能发送给配置的模型服务商。相关服务可能在境外处理数据，请仅用合成数据。Google 登录不会授权读取 Gmail 邮件或云端硬盘。

**3　身份、额度与保存期限**

默认游客每天 10 次任务，Google 账号每天 30 次。实际任务和 API 限额以侧栏为准。按北京时间每日零点重置。一次任务可含多次模型调用，本地操作不扣模型任务额度。个人及全站费用上限和请求频率限制仍然生效。登录会结束当前会话，当日游客任务计入账号额度，不迁移访客对话或上传文件。

我们使用 30 天的签名 Cookie 识别浏览器。选择登录时，Google 验证账号，Streamlit 使用身份 Cookie 维持登录，最长 30 天。RiskLens 只请求身份标识和邮箱，数据库仅使用带密钥的账号标识摘要，邮箱仅用于界面显示。请在共用设备上退出并关闭所有标签页。

数据库保存协议版本、确认及到期时间，30 天后需重新确认。游客不保存个人偏好。Google 用户可在登录时选择开启偏好记忆，也可在「记忆管理」随时开启或关闭，关闭时删除偏好；到期后停止读取并在协议核验时清理。普通用户不保存历史对话。语义记忆仅保存你确认的分析习惯及其向量，最多 20 条，可单条删除，随偏好授权失效。相关内容可能发给模型，请勿保存个人信息或真实业务数据。「主动建议」需单独开启，仅按固定分析习惯记录每项最多 3 个随机对话标识，不存问句，确认后才写入偏好。关闭建议删除统计，关闭记忆或授权到期时一并清理。登录无需开启记忆。登录时，当前标签页临时保存一次性凭据，数据库记录凭据和访客标识的摘要、协议版本、选择及时间。凭据 10 分钟内有效，使用后失效，过期记录在后续核验时清理。

为计算额度、控制成本和防止滥用，应用记录访客与 IP 地址的摘要、请求时间、任务标识、调用用途、次数、Token 和费用等。用量表不保存原始 IP、对话正文或上传文件。另按匿名标识统计登录活跃、消息数量和质疑类别，不保存反馈原文。应用在核验协议时清理过期同意和满 30 天的用量明细，按日汇总与活动记录保留约 31 天。服务休眠期间可能延迟至恢复访问时清理。结束会话不代表第三方日志或已下载的副本同步删除。

**4　AI 局限与风险承担**

**AI 可能生成错误、遗漏、过时或虚构的内容。所有输出均不构成投资建议、授信意见或其他专业意见，也不保证收益。** 请核对原始数据、指标口径和计算结果，不得仅凭本工具作出投资、放贷、拒贷或催收决定。在法律允许的范围内，您自行承担依据输出作出决策、使用或传播结果的风险。本条款不免除依法不得免除的责任。

**5　知识产权与使用限制**

未经相应权利人事先书面许可，不得复制、改编、转载、分发、出售、出租本应用的受保护代码、设计、文档或知识库，不得将本应用或其输出用于商业服务、商业部署、转售或其他直接、间接牟利活动。依法享有的权利、您自有材料的权利及第三方许可另有规定的除外。

**6　撤回与联系**

您可以拒绝并退出，或在侧栏「免责声明」中撤回同意并结束当前会话。撤回会删除当前身份的同意记录及关联偏好，不影响撤回前已完成的处理和必要的额度记录。游客清除 Cookie 或换浏览器，或使用协议到期、变更时，需要重新确认。

如需查询、更正、删除相关信息，或咨询授权和条款，请联系 [geowqr@163.com](mailto:geowqr@163.com)。请勿在邮件中发送密码、完整 Cookie 或客户数据。
"""

# Text edits invalidate the previous agreement. App version changes alone do not.
VERSION = "2.1-" + hashlib.sha256(TERMS.encode()).hexdigest()[:16]


_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="visitor")


def _lookup(ledger, visitor, decision, guest=None, handoff=None, issued=None):
    # No Streamlit objects or session state in worker threads.
    snapshot = {}
    accepted = ledger.consent(visitor, VERSION, decision=decision, snapshot=snapshot, guest=guest, handoff=handoff, issued=issued)
    return accepted, snapshot


def start_lookup(*, grant=False):
    state = st.session_state
    user = state.meter
    if not grant and (state.get("new_visitor") or state.get("terms_declined") or state.get("consent_check")):
        return
    key = (user["visitor"], VERSION)
    if state.get("visitor_job", (None,))[0] != key:
        state.visitor_job = (key, _workers.submit(_lookup, user["ledger"], key[0], True if grant else None,
                                                 user["guest"] if user.get("google") else None,
                                                 state.get("login_return"),user.get("issued")), grant)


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
            state.login_return = None
            if accepted and job[2]:
                state.refresh_visitor_cookie = True
        finally:
            state.pop("visitor_job", None)
    else:
        accepted, snapshot = _lookup(user["ledger"], visitor, decision, user.get("guest") if user.get("google") else None, issued=user.get("issued"))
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
    from . import __version__
    st.caption(f"RiskLens v{__version__} · 协议版本 2.1 · 2027 年 1 月 1 日")
    with st.container(height=205, border=True, key="terms_body"):
        st.markdown(TERMS)


def _agreement(google):
    from .accounts import logout
    _terms()
    terms = st.checkbox("我已阅读并同意使用协议和免责声明", key="terms_check")
    privacy = st.checkbox("我同意上述提供基础服务所需的数据处理", key="privacy_check")
    data = st.checkbox("我确认仅使用有权处理的合成数据，不上传客户资料或商业秘密", key="data_check")
    checked = terms and privacy and data
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("不同意", key="terms_decline"):
            if google:
                logout()
            st.session_state.terms_declined = True
            st.rerun()
        if st.button("进入工作空间" if google else "以游客身份体验", type="primary",
                     disabled=not checked, key="terms_accept") and checked:
            start_lookup(grant=True)
            st.rerun()
    return checked


def _google_panel(terms_ok):
    from .accounts import login_controls
    with st.container(key="google_benefits", border=True, height="stretch",
                      vertical_alignment="distribute", gap="small"):
        st.subheader("Google 登录", anchor=False)
        for icon, title, detail in (
            ("bolt", "默认每天 :violet[30 次]任务", "含当天已用的游客任务，北京时间零点重置。"),
            ("history", "偏好最长保留 :violet[30 天]", "随本次协议到期失效，换设备也能沿用。"),
            ("tune", "记忆可:violet[自主开启]", "可记住回答详略、表达顺序和关注指标。"),
        ):
            with st.container(gap=None):
                st.markdown(f":violet[:material/{icon}:]  **{title}**")
                st.caption(detail)
        with st.container(gap="small"):
            st.caption("左侧三项和 Google 身份授权必选，记忆可选。")
            login_controls(welcome=True, terms_ok=terms_ok)


@st.dialog("免责声明与隐私协议", width=1060, dismissible=False)
def _welcome():
    if st.session_state.meter.get("google"):
        from .accounts import logout
        st.subheader("Google 账号 · 默认每天 30 次任务", anchor=False)
        _agreement(True)
        if st.button("退出 Google 登录", key="welcome_logout"):
            logout()
        return
    left, right = st.columns([1.65, 1], gap="medium")
    with left, st.container(gap="small", key="guest_agreement"):
        st.subheader("基础协议 · 两种方式均需确认", anchor=False)
        st.caption("游客默认每天 10 次任务，不保存历史对话和偏好。同一任务多次调用只计一次。")
        terms_ok = _agreement(False)
    with right:
        _google_panel(terms_ok)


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
            if st.session_state.meter.get("google"):
                from .accounts import logout
                logout()
            visitor_id = st.session_state.visitor_id
            st.session_state.clear()
            st.session_state.visitor_id = visitor_id
            st.session_state.terms_declined = True
            st.rerun()
        if st.button("返回", type="primary", key="terms_return"):
            st.rerun()


def require_consent():
    if st.session_state.get("terms_declined"):
        st.info("您尚未同意当前协议，工作台已关闭。您可以关闭此页面或重新查看条款。")
        if st.button("重新查看协议"):
            st.session_state.pop("terms_declined")
            st.rerun()
        st.stop()
    job = st.session_state.get("visitor_job")
    if job and not job[1].done():
        from concurrent.futures import wait
        with st.spinner("正在核验登录与协议状态…"):
            wait([job[1]], timeout=12)
        if not job[1].done():
            state = st.session_state
            if (not state.meter.get("google") and not job[2] and not state.get("consent_check")
                    and state.workspace is None and not state.chat_display
                    and not state.get("task_skill") and not state.get("queued_prompt")):
                from .ui import workspace_page
                workspace_page(pending=True)
            st.warning("核验时间较长，请稍后重试。")
            if st.button("重新核验"):
                st.rerun()
            st.stop()
    try:
        accepted = _record()
    except QuotaError:
        st.error("暂时无法核验协议状态，请稍后重试。")
        if st.session_state.meter.get("google") and st.button("退出登录", key="logout_error"):
            from .accounts import logout
            logout()
        if st.button("重新核验"):
            st.rerun()
        st.stop()
    if not accepted:
        _welcome()
        st.stop()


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
