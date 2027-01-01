"""Local fixtures only. No real login, cloud or model request."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from risklens.accounts import GOOGLE, register, subject, memory_permission
from risklens.consent import VERSION
from risklens.usage import Ledger, QuotaError
from risklens.memory import command, recall
from tests.consent_helper import fresh_app, agree


class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(path=Path(tmp.name)/"test.sqlite")
        self.guest = dict(visitor="guest", network="", google=False, ledger=self.db)
        self.account = dict(self.guest, visitor="google:a", google=True)
        self.db.consent("google:a", VERSION, decision=True)
        register(self.db,"google:a","guest")

    def call(self, user, task):
        self.db.reserve(dict(user, task=task), 20, 250, (2, 8, 2), "chat")

    def test_subject(self):
        claims = dict(is_logged_in=True, sub="42", iss=GOOGLE)
        self.assertIsNone(subject({}, "k"))
        self.assertEqual(subject(claims,"k"), subject(dict(claims,email="other"),"k"))
        self.assertNotEqual(subject(claims,"k"), subject(dict(claims,sub="43"),"k"))
        for bad in (dict(iss="fake"),dict(sub="")):
            with self.assertRaises(ValueError):
                subject(dict(claims, **bad),"k")

    def test_limits_transfer_and_reset(self):
        with patch("risklens.usage.time.time") as clock:
            clock.return_value = 96000
            for i in range(10):
                clock.return_value += 65
                for _ in range(3):
                    self.call(self.guest, str(i))
            self.assertEqual(self.db.read("guest")["calls"], 30)
            with self.assertRaises(QuotaError):
                self.call(self.guest,"over")
            for _ in range(2):
                register(self.db,"google:a","guest")
            register(self.db,"google:b","guest")
            self.assertEqual(self.db.read("google:a")["turns"],10)
            self.assertEqual(self.db.read("google:b")["turns"],0)
            for i in range(20):
                clock.return_value += 65
                self.call(self.account, "account"+str(i))
            self.call(self.account, "account19")
            with self.assertRaises(QuotaError):
                self.call(self.account, "over")
            clock.return_value += 86400
            self.assertEqual(self.db.read("google:a")["turns"],0)

    def test_denied_until_granted_and_deleted_on_revoke(self):
        self.assertIn("游客",command("记住：先说结论",self.guest))
        self.assertIn("尚未开启",command("记住：先说结论",self.account))
        memory_permission(self.account,True)
        self.assertIn("已记住",command("记住：先说结论",self.account))
        self.assertEqual(recall(self.guest),{})
        self.assertEqual(recall(dict(self.account,visitor="google:b")),{})
        memory_permission(self.account,False)
        memory_permission(self.account,True)
        self.assertEqual(recall(self.account),{})
        self.db.consent("google:a",VERSION,decision=False)
        with self.assertRaises(QuotaError):
            memory_permission(self.account)

    def test_shared_consent_gate(self):
        cfg = {"redirect_uri": "http://127.0.0.1:8501/oauth2callback"}
        with patch("risklens.accounts.enabled", return_value=True), \
             patch("risklens.accounts.config", return_value=(cfg, {})):
            app = fresh_app(self).run()
            self.assertFalse(app.exception)
            self.assertTrue(app.button(key="google_login").disabled)
            self.assertTrue(app.button(key="terms_accept").disabled)
            for key in ("google_check", "data_check", "privacy_check", "terms_check"):
                self.assertFalse(app.checkbox(key=key).value)
            copy = " ".join(m.value for m in app.markdown)
            for title in ("默认每天 :violet[30 次]任务", "偏好最长保留 :violet[30 天]", "记忆可:violet[自主开启]"):
                self.assertIn(title, copy)
            from itertools import product
            keys = ("data_check", "privacy_check", "terms_check", "google_check")
            for flags in product((False, True), repeat=4):
                for key, value in zip(keys, flags):
                    app.checkbox(key=key).set_value(value)
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(app.button(key="terms_accept").disabled, not all(flags[:3]), flags)
                self.assertEqual(app.button(key="google_login").disabled, not all(flags), flags)
            app.checkbox(key="privacy_check").uncheck().run()
            self.assertTrue(app.button(key="google_login").disabled)
            self.assertTrue(app.button(key="terms_accept").disabled)

    def test_login_choice_survives_redirect_once(self):
        from risklens.accounts import prepare_login
        import time
        guest = dict(self.guest, guest="guest")
        for opt in (False, True):
            account = "google:new" + str(opt)
            user = dict(self.account, visitor=account)
            token = prepare_login(guest, opt)
            ticket = (token, int(time.time()))
            def accept(key, browser="guest"):
                return self.db.consent(key, VERSION, guest=browser, handoff=ticket)
            self.assertFalse(accept(account, "other"))
            self.assertTrue(accept(account))
            self.assertEqual(memory_permission(user), opt)
            self.assertFalse(accept("google:other"))
            memory_permission(user, True)
            other = prepare_login(guest, False)
            self.assertTrue(self.db.consent(account, VERSION, guest="guest",
                                          handoff=(other, int(time.time()))))
            self.assertTrue(memory_permission(user))
        with patch("time.time", return_value=10000):
            token = prepare_login(guest, True)
            self.assertFalse(self.db.consent("google:old",VERSION,guest="guest",handoff=(token,9000)))
        with patch("time.time", return_value=10601):
            self.assertFalse(self.db.consent("google:expired",VERSION,guest="guest",handoff=(token,10010)))

    def test_login_opt_in_gate(self):
        cfg = {"redirect_uri": "http://127.0.0.1:8501/oauth2callback"}
        with patch("risklens.accounts.enabled",return_value=True), patch("risklens.accounts.config",
                return_value=(cfg, {})), patch("risklens.usage_view.login_ticket",return_value="saved") as bridge, \
                patch("risklens.usage_view.st.login") as login:
            app = fresh_app(self).run()
            self.assertFalse(app.checkbox(key="login_memory").value)
            app.checkbox(key="login_memory").check().run()
            self.assertTrue(app.button(key="google_login").disabled)
            for key in ("terms_check","privacy_check","data_check","google_check"):
                app.checkbox(key=key).check()
            app.run()
            app.button(key="google_login").click().run()
            self.assertFalse(app.exception)
            login.assert_called_once()
            self.assertEqual(len(bridge.call_args.args[0]),64)

    def test_return_without_second_confirmation(self):
        import time
        import streamlit as st
        from risklens.accounts import prepare_login
        cfg = {"redirect_uri": "http://127.0.0.1:8501/oauth2callback"}
        with patch("risklens.accounts.enabled", return_value=True), patch(
                "risklens.accounts.config", return_value=(cfg, {"identity_key":"demo-key"})):
            app = fresh_app(self).run()
            visitor = app.session_state.meter
            cookie = app.session_state.visitor_token
            ticket = prepare_login(visitor, True)
            with patch.object(type(st.context), "cookies", property(lambda self: {"risklens_v1":cookie})), \
                 patch("risklens.usage_view.login_ticket", return_value=ticket) as bridge:
                app.user = {"is_logged_in":True, "sub":"fake", "iss":GOOGLE, "iat":int(time.time())}
                app.run()
                self.assertFalse(app.exception)
                self.assertTrue(app.button(key="account_memory"))
                self.assertTrue(memory_permission(app.session_state.meter))
                app.button(key="account_memory").click().run()
                self.assertTrue(app.button(key="memory_disable"))
                bridge.assert_called_once()

    def test_pending_consent_keeps_single_job(self):
        from concurrent.futures import Future
        app = fresh_app(self).run()
        job = Future()
        with patch("risklens.consent._workers.submit", return_value=job) as submit, patch("concurrent.futures.wait"):
            agree(app)
            self.assertFalse(app.exception)
            self.assertTrue(app.warning)
            self.assertFalse(app.sidebar.button)
            job.set_result((False, {}))
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.button(key="terms_accept"))
            submit.assert_called_once()

    def test_login_gate(self):
        with patch("risklens.accounts.enabled",return_value=True), patch("risklens.accounts.config",return_value=(
            {"redirect_uri":"http://localhost:8501/oauth2callback"}, {"identity_key":"test"})):
            app=fresh_app(self)
            app.user={"is_logged_in":True,"iss":GOOGLE,"sub":"demo"}
            app.run()
            self.assertFalse(app.exception)
            self.assertFalse(app.checkbox(key="terms_check").value)
            app.checkbox(key="terms_check").check().run()
            self.assertTrue(app.button(key="terms_accept").disabled)
            agree(app)
            self.assertFalse(app.exception)
            self.assertTrue(app.session_state.meter["google"])
            app.button(key="account_memory").click().run()
            self.assertTrue(app.button(key="memory_enable").disabled)
            app.checkbox(key="memory_check").check().run()
            app.button(key="memory_enable").click().run()
            self.assertTrue(memory_permission(app.session_state.meter))
            app.session_state.chat_display=[{"id":"abc","role":"user","text":"private"}]
            app.button(key="google_logout").click().run()
            self.assertFalse(app.exception)
            app.run()
            self.assertFalse(app.session_state.chat_display)
            self.assertFalse(app.session_state.meter["google"])

