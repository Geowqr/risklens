import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from streamlit.runtime.scriptrunner import StopException
from risklens.turn import checkpoint, running_turn
from risklens.usage import Ledger, meter_call


class TurnTests(unittest.TestCase):
    def test_stop_during_reservation(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Ledger(path=Path(folder)/"test.sqlite")
            user = dict(visitor="a", task="b", network="c", admin=False, rates=(2,8,2), ledger=db)
            event = Event()
            reserve = db.reserve
            def stop_before_send(*args):
                result = reserve(*args)
                event.set()
                return result
            client = Mock()
            with patch.object(db, "reserve", stop_before_send), self.assertRaises(StopException), running_turn(event):
                meter_call(client, dict(messages=[], max_tokens=3000), user, "chat")
            client.chat.completions.create.assert_not_called()
            self.assertEqual(db.read("a")["turns"], 0)

    def test_late_result_and_next_turn(self):
        import provider
        event = Event()
        def late(*args):
            event.set()
            return "late"
        cfg = dict(MODEL_BASE_URL="https://example.invalid", MODEL_NAME="mock",
                   MODEL_API_KEY="mock", MODEL_PROVIDER="mock")
        with patch.object(provider, "settings", return_value=cfg), patch.object(provider, "OpenAI"), \
             patch("risklens.runtime.reserve_model_call", return_value=10), \
             patch("risklens.usage.meter_call", side_effect=late):
            with self.assertRaises(StopException), running_turn(event):
                provider._call([])
                self.fail("late response escaped")
        with running_turn(Event()):
            checkpoint()
