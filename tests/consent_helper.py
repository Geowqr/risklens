"""Exercise real consent controls against a per-test local ledger."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from risklens.usage import Ledger


def fresh_app(case, timeout=45):
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    db = Ledger(path=Path(folder.name) / "test.sqlite")
    case.enterContext(patch("risklens.usage_view.Ledger", return_value=db))
    # AppTest has no browser to execute the cookie component.
    case.enterContext(patch("risklens.usage_view.browser_cookie", side_effect=lambda token="": "saved" if token else ""))
    # AppTest has no fragment timer. Drain the real worker before checking results.
    def drain():
        import streamlit as st
        from concurrent.futures import wait
        job = st.session_state.get("visitor_job")
        if job:
            wait([job[1]], timeout=timeout)
        return False
    case.enterContext(patch("risklens.consent.lookup_pending", side_effect=drain))
    return AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=timeout)


def agreed_app(case, timeout):
    app = fresh_app(case, timeout).run()
    return agree(app)


def agree(app):
    for key in ("terms_check","privacy_check","data_check"):
        app.checkbox(key=key).check()
    app.run()
    return app.button(key="terms_accept").click().run()
