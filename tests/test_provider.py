import unittest
from types import SimpleNamespace
from unittest.mock import patch
import provider

def response(text,reason="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text),finish_reason=reason)])

class ProviderTests(unittest.TestCase):
    def test_json_valid_and_no_raw_prompt_logging(self):
        with patch("provider._call",return_value=response('{"cards":[]}')) as call:
            self.assertEqual(provider.request_json("schema",{"rows":0}),{"cards":[]})
            self.assertTrue(call.call_args.kwargs["json_mode"])
    def test_json_empty_rejected(self):
        with patch("provider._call",return_value=response("")):
            with self.assertRaises(ValueError):provider.request_json("x",{})
    def test_json_truncated_rejected(self):
        with patch("provider._call",return_value=response('{"cards":[]}',"length")):
            with self.assertRaises(ValueError):provider.request_json("x",{})
    def test_json_invalid_rejected(self):
        with patch("provider._call",return_value=response("not json")):
            with self.assertRaises(ValueError):provider.request_json("x",{})
    def test_missing_config_does_not_call_sdk(self):
        with patch("provider.settings",return_value={"MODEL_BASE_URL":"","MODEL_NAME":"","MODEL_API_KEY":""}),patch("provider.OpenAI") as sdk:
            with self.assertRaises(ValueError):provider.request([])
            sdk.assert_not_called()
    def test_sdk_budget_timeout_and_client_close(self):
        cfg={"MODEL_PROVIDER":"qwen","MODEL_BASE_URL":"https://unit.invalid/v1","MODEL_NAME":"unit","MODEL_API_KEY":"unit-test-only"}
        with patch("provider.settings",return_value=cfg),patch("risklens.runtime.claim_call") as budget,patch("provider.OpenAI") as sdk:
            provider.request([],timeout=7,session_id="test")
            budget.assert_called_once_with("test")
            self.assertEqual(sdk.call_args.kwargs["max_retries"],0)
            self.assertEqual(sdk.call_args.kwargs["timeout"],7)
            sdk.return_value.close.assert_called_once()
