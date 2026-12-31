import tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from risklens.usage import Ledger, QuotaError, meter_call
from risklens.scope import unrelated


class UsageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Ledger(path=Path(tmp.name)/"test.db")
        self.user=dict(visitor="a",network="test",task="task",admin=False,ledger=self.db,rates=(2,8,2))

    def call(self,**changes):
        return self.db.reserve({**self.user,**changes},10,200,(2,8,2),"chat")[0]

    def test_consent_window_and_cleanup(self):
        start = 1800000000
        with patch("risklens.usage.time.time", return_value=start) as clock:
            self.assertFalse(self.db.consent("a", "v1"))
            self.db.consent("a", "v1", decision=True)
            self.call()
            self.assertFalse(self.db.consent("b", "v1"))
            self.assertFalse(self.db.consent("a", "v2"))
            clock.return_value += 30 * 86400 - 1
            self.assertTrue(self.db.consent("a", "v1"))
            self.db.consent("b", "v1", decision=True)
            self.call(visitor="b")
            clock.return_value += 1
            self.assertFalse(self.db.consent("a", "v1"))
            with self.db.transaction() as sql:
                for table in ("risklens_consent", "risklens_usage"):
                    self.assertEqual(sql(f"SELECT visitor FROM {table}").fetchall(), [("b",)])
            self.assertTrue(self.db.consent("a", "v1", decision=True))
            self.db.consent("a", "v1", decision=False)
            self.assertFalse(self.db.consent("a", "v1"))

    def test_consent_required(self):
        from tests.consent_helper import fresh_app
        app = fresh_app(self).run()
        self.assertTrue(app.button(key="terms_accept").disabled)
        self.assertFalse(app.sidebar.button)
        app.button(key="terms_decline").click().run()
        self.assertFalse(app.sidebar.button)
        app.button[0].click().run()
        self.assertTrue(app.button(key="terms_accept").disabled)
        app.checkbox(key="terms_check").check(); app.checkbox(key="privacy_check").check(); app.checkbox(key="data_check").check().run()
        app.button(key="terms_accept").click().run()
        self.assertTrue(app.button(key="terms_open"))
        app.button(key="terms_open").click().run()
        app.button(key="terms_revoke").click().run()
        self.assertFalse(app.sidebar.button)
        self.assertFalse(app.exception)

    def test_consent_unavailable(self):
        from tests.consent_helper import fresh_app
        with patch.object(Ledger, "consent", side_effect=QuotaError):
            app = fresh_app(self).run()
            # Fresh visitors only need the ledger when submitting consent.
            app.checkbox(key="terms_check").check(); app.checkbox(key="privacy_check").check(); app.checkbox(key="data_check").check().run()
            app.button(key="terms_accept").click().run()
            self.assertTrue(app.error)
            self.assertFalse(app.sidebar.button)
            app.session_state.new_visitor = False
            app.run()
            self.assertTrue(app.error)
            self.assertFalse(app.sidebar.button)

    def test_one_turn(self):
        client=Mock()
        client.chat.completions.create.return_value=SimpleNamespace(usage=SimpleNamespace(
            prompt_tokens=100,completion_tokens=40))
        for _ in range(4):
            meter_call(client,dict(messages=[],max_tokens=3000),self.user,"chat")
        self.call(task="clarify",followup=True)
        stats=self.db.read("a")
        self.assertEqual((stats["calls"],stats["turns"],stats["tokens"],stats["cost"]),(5,1,770,3700))

    def test_concurrent(self):
        def run(i):
            try:
                self.call(task=str(i))
                return True
            except QuotaError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(run,range(12))),5)

    def test_concurrent_site_budget(self):
        self.call()
        with self.db.transaction() as sql:
            sql("UPDATE risklens_usage SET micro_yuan=9998380")
        def run(i):
            try:
                self.call(visitor=str(i))
                return True
            except QuotaError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(run,range(12))),1)
        self.assertEqual(self.db.read("a",True)["all"]["cost"],10000000)

    def test_midnight(self):
        with patch("risklens.usage.time.time",return_value=57599):
            self.call()
            self.assertEqual(self.db.read("a")["turns"],1)
        with patch("risklens.usage.time.time",return_value=57601):
            self.assertEqual(self.db.read("a")["turns"],0)

    def test_admin_and_global_budget(self):
        for i in range(10):
            with patch("risklens.usage.time.time",return_value=96000+61*i):
                self.call(task=str(i))
        with patch("risklens.usage.time.time",return_value=98000):
            with self.assertRaises(QuotaError):self.call(task="21")
            with self.db.transaction() as q:q("UPDATE risklens_usage SET micro_yuan=1000000")
            with self.assertRaises(QuotaError):self.call(visitor="b")
            client=Mock()
            for _ in range(25):
                meter_call(client,dict(messages=[],max_tokens=3000),dict(self.user,admin=True),"chat")
            self.assertEqual(client.chat.completions.create.call_count,25)
            self.assertNotIn("max_tokens",client.chat.completions.create.call_args.kwargs)
            self.assertEqual(self.db.read("a")["calls"],10)

    def test_developer_ui(self):
        from tests.consent_helper import agreed_app
        password="test-only-secret-password"
        with patch("risklens.usage_view.setting",side_effect=lambda k:password if k=="ADMIN_PASSWORD" else ""):
            app=agreed_app(self,45)
            def click(label):
                next(b for b in app.button if b.label==label).click().run()
                self.assertFalse(app.exception)
            self.assertFalse(any(b.label=="保存当前对话" for b in app.button))
            app.text_input(key="admin_input").input(password)
            click("验证")
            self.assertTrue(app.session_state.meter["admin"])
            app.session_state.chat_display=[dict(id="a",role="user",text="private",developer_only=True)]
            app.run()
            click("保存当前对话")
            self.assertTrue(app.success)
            click("退出开发者模式")
            self.assertFalse(app.session_state.meter["admin"])
            self.assertFalse(app.session_state.chat_display)
            self.assertFalse(any(b.label=="保存当前对话" for b in app.button))

    def test_private_archive(self):
        admin=dict(self.user,admin=True)
        messages=[dict(id="1",role="user",text="public"),
                  dict(id="2",role="user",text="private",developer_only=True,attachment="file")]
        with self.assertRaises(PermissionError):self.db.developer_chats(self.user,messages)
        self.db.developer_chats(admin,messages)
        messages.append(dict(id="3",role="assistant",text="reply",developer_only=True))
        self.assertEqual(len(self.db.developer_chats(admin,messages)),1)
        with self.assertRaises(PermissionError):self.db.developer_chats(self.user,selected="2")
        self.assertEqual(self.db.developer_chats(admin,selected="2"),
                         [dict(role="user",text="private"),dict(role="assistant",text="reply")])

    def test_budget_reservation_without_token_caps(self):
        self.db.reserve(self.user,300000,3000,(2,8,2),"large")
        self.db.reserve(dict(self.user,visitor="b"),300000,3000,(2,8,2),"large")
        _,out=self.db.reserve(self.user,184000,3000,(2,8,2),"large")
        self.assertEqual(out,1000)
        self.assertEqual(self.db.read("a")["cost"],1000000)
        with self.assertRaises(QuotaError):self.call()
        self.call(visitor="b")

    def test_flash_prices(self):
        from datetime import datetime
        from risklens.usage import CST
        client=Mock()
        client.chat.completions.create.return_value=SimpleNamespace(usage=SimpleNamespace(
            prompt_tokens=2000,completion_tokens=100,prompt_cache_hit_tokens=1000))
        for month,d,hour,cost in [(12,16,9,2840),(12,16,12,1420),(12,16,14,2840),
                                  (12,16,18,1420),(12,19,10,1420),(10,1,10,1420)]:
            now=datetime(2026,month,d,hour,tzinfo=CST).timestamp()
            with patch("risklens.usage.time.time",return_value=now):
                before=self.db.read("a")["cost"]
                meter_call(client,dict(model="deepseek-flash",messages=[],max_tokens=3000),self.user,"chat")
                self.assertEqual(self.db.read("a")["cost"]-before,cost)

    def test_reopen_without_cookie_header(self):
        from risklens import usage_view as view

        class Session(dict):
            __setattr__ = dict.__setitem__
            __getattr__ = dict.__getitem__

        with patch.object(view, "st") as ui, patch.object(view, "setting", return_value=""), \
             patch.object(view, "Ledger", return_value=self.db), \
             patch.object(view, "browser_cookie", return_value="") as browser:
            ui.context.cookies = {}
            ui.session_state = Session()
            view.begin()
            self.db.reserve(ui.session_state.meter, 122000, 750, (2,8,2), "chat")
            token = ui.session_state.visitor_token
            browser.return_value = token
            ui.session_state = Session()
            view.begin()
            view.sidebar()
            self.assertIn("9 / 10", ui.html.call_args.args[0])
            self.assertIn("75%", ui.html.call_args.args[0])
            self.assertIsNone(view.verified_uid("different-secret", token))

    def test_async_landing_before_quota(self):
        from concurrent.futures import Future
        from streamlit.testing.v1 import AppTest
        from risklens.usage_view import digest
        from risklens.consent import VERSION, _lookup
        uid = "a" * 32
        token = uid + "." + digest("local-demo", "cookie:" + uid)
        visitor = digest("local-demo", "id:" + uid)
        self.db.consent(visitor, VERSION, decision=True)
        self.db.reserve(dict(self.user, visitor=visitor), 122000, 750, (2,8,2), "chat")
        future = Future()
        with patch("risklens.usage_view.setting", return_value=""), \
             patch("risklens.usage_view.Ledger", return_value=self.db), \
             patch("risklens.usage_view.browser_cookie", return_value=token), \
             patch("risklens.consent._workers.submit", return_value=future) as submit:
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"), default_timeout=30).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.text_area(key="prompt_draft").disabled)
            self.assertTrue(next(b for b in app.button if b.label=="发送").disabled)
            self.assertNotIn("usage_cache", app.session_state)
            app.text_area(key="prompt_draft").input("保留这段草稿").run()
            future.set_result(_lookup(self.db, visitor, None))
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_area(key="prompt_draft").value, "保留这段草稿")
            self.assertFalse(app.button(key="send_prompt").disabled)
            self.assertEqual(app.session_state.usage_cache[2]["turns"], 1)
            submit.assert_called_once()

    def test_sidebar_percent(self):
        from risklens.usage_view import sidebar
        with patch("risklens.usage_view.st") as st:
            st.session_state.meter=dict(self.user,dirty=True)
            self.db.reserve(self.user,122000,750,(2,8,2),"chat")
            sidebar()
            html=st.html.call_args.args[0]
            self.assertIn("9 / 10",html)
            self.assertIn("75%",html)
            self.assertNotIn("¥",html)

    def test_scope(self):
        for q in ["今天的天空是什么颜色","为什么地球要绕着太阳转","推荐几部电影","今天天气怎么样"]:
            self.assertTrue(unrelated(q))
        for q in ["这个呢","你好","地球自转对金融市场有影响吗","天气影响农业贷款吗","讲讲Python","继续","对比地区天气数据","给报告起标题","如何部署Agent"]:
            self.assertFalse(unrelated(q))
        self.assertFalse(unrelated("那天气呢",previous="农业贷款风险"))
        self.assertFalse(unrelated("分析天气",columns=["天气"]))

