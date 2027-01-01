import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from risklens import console, evolution
from risklens.usage import Ledger, QuotaError
from tests.consent_helper import fresh_app, agree


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Ledger(path=Path(temp.name)/"test.sqlite")
        self.owner=dict(ledger=self.db,visitor="google:one",verified=True,owner_email=True)
        self.other=dict(self.owner,visitor="google:two",owner_email=False)

    def test_permissions(self):
        self.assertEqual(console.snapshot(self.owner)["role"],"owner")
        for invalid in (self.other,dict(self.owner,verified=False),dict(self.other,owner_email=True)):
            with self.assertRaises(QuotaError):
                console.snapshot(invalid)
        key=console.code(self.other["visitor"])
        console.change(self.owner,"grant",key)
        self.assertEqual(console.snapshot(self.other)["role"],"delegate")
        with self.assertRaises(QuotaError):
            console.change(self.other,"limits",console.DEFAULT)
        console.change(self.owner,"revoke",key)
        with self.assertRaises(QuotaError):
            console.snapshot(self.other)

    def test_feedback_and_evolution(self):
        for i in range(2):
            console.message(self.owner,dict(role="user",text="逾期率算错了",conversation=True,id=str(i)),"session")
        data=console.snapshot(self.owner)
        self.assertEqual(data["issues"][0][:3],("指标口径",1,1))
        self.assertEqual(data["activity"][0][0],str(data["today"]))
        evolution.action(self.owner,"实验","指标口径")
        v=console.snapshot(self.owner)["versions"][0]
        self.assertEqual(v["status"],"待审批")
        self.assertGreater(len(v["rounds"]),1)
        with self.assertRaises(QuotaError):
            evolution.action(self.other,"批准",v["id"])
        evolution.action(self.owner,"批准",v["id"])
        self.assertTrue(evolution.hint("逾期率",console.snapshot(self.owner)["active"]))
        evolution.action(self.owner,"回滚",v["id"])
        self.assertFalse(evolution.hint("逾期率",console.snapshot(self.owner)["active"]))

    def test_limits(self):
        console.change(self.owner,"limits",dict(console.DEFAULT,guest_api=1,google_api=1))
        guest=dict(visitor="guest",network="",task="task")
        self.db.reserve(guest,1,300,(1,4,1),"chat")
        with self.assertRaises(QuotaError):
            self.db.reserve(guest,1,300,(1,4,1),"chat")
        self.db.consent("google:one","v",guest="guest",decision=True)
        with self.assertRaises(QuotaError):
            self.db.reserve(dict(self.owner,task="next",network="",google=True),1,300,(1,4,1),"chat")

    def test_unverified_and_unauthorized(self):
        with patch("risklens.accounts.enabled",return_value=True), patch("risklens.accounts.config",
            return_value=({"redirect_uri":"http://localhost:8501/oauth2callback"},{"identity_key":"test"})), patch(
            "risklens.usage_view.setting",side_effect=lambda k:"owner@example.org" if k=="RISKLENS_OWNER_EMAIL" else ""):
            for email, verified, expiry in [("owner@example.org",False,3600),
                                             ("other@example.org",True,3600),
                                             ("owner@example.org",True,-1)]:
                app=fresh_app(self)
                app.user=dict(is_logged_in=True,iss="https://accounts.google.com",sub="test",
                              email_verified=verified,email=email,exp=time.time()+expiry)
                agree(app.run())
                self.assertFalse(any(b.key=="open_console" for b in app.button))
                app.session_state.console_account=app.session_state.meter["visitor"]
                app.run()
                self.assertFalse(app.exception)
                self.assertFalse(app.metric)
                self.assertTrue(app.warning)

    def test_ui(self):
        with patch("risklens.accounts.enabled",return_value=True), patch("risklens.accounts.config",
            return_value=({"redirect_uri":"http://localhost:8501/oauth2callback"},{"identity_key":"test"})), patch(
            "risklens.usage_view.setting",side_effect=lambda k:"owner@example.org" if k=="RISKLENS_OWNER_EMAIL" else ""):
            self.enterContext(patch("risklens.usage_view.login_ticket",return_value=""))
            app=fresh_app(self)
            app.user=dict(is_logged_in=True,iss="https://accounts.google.com",sub="one",
                          iat=time.time(),email_verified=True,email="owner@example.org",exp=time.time()+3600)
            app.run()
            self.assertTrue(app.checkbox, (app.error,app.warning,app.info,app.exception,app.caption))
            agree(app)
            self.assertFalse(app.session_state.meter["admin"])
            app.button(key="open_console").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value,"1")
            app.segmented_control[0].set_value("本月").run()
            self.assertFalse(app.exception)
            for page in ("账号授权","反馈预警","历史存档","额度管理","RSI 实验与审批"):
                app.radio(key="dev_nav").set_value(page).run()
                self.assertFalse(app.exception)
                if page=="额度管理":
                    app.number_input[1].set_value(8)
                    next(b for b in app.button if b.label=="保存设置").click().run()
                    self.assertFalse(app.exception)
                    self.assertEqual(console.snapshot(app.session_state.meter)["limits"]["guest_api"],8)
            for label in ("运行离线实验","批准并应用到全站","回滚","返回普通 Agent"):
                next(b for b in app.button if b.label==label).click().run()
                self.assertFalse(app.exception)
            self.assertFalse(app.session_state.meter["admin"])
            self.assertNotIn("console_account",app.session_state)

