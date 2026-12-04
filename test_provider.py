import io
import json
import os
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

import chat_provider
import check_answers


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER":"openai","ATLAS_CHAT_MODEL":"test","OPENAI_API_KEY":"fixture"}))
        self.transport=self.enterContext(patch.object(chat_provider,"urlopen"))

    def test_two_sources_then_missing_supplier(self):
        def respond(request, timeout):
            self.assertEqual(request.full_url,"https://api.openai.com/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"),"Bearer fixture")
            body=json.loads(request.data)
            self.assertFalse(body["store"])
            evidence=json.loads(body["messages"][-1]["content"])["sources"]
            refs={r["source"]:r["id"] for r in evidence}
            answer=f"Lot L-204 [{refs['Maintenance log.md']}]. "
            answer+=(f"Northline Supply [{refs['Purchasing ledger.csv']}]." if "Purchasing ledger.csv" in refs else "Supplier unknown.")
            return io.BytesIO(json.dumps({"choices":[{"message":{"content":answer}}]}).encode())
        self.transport.side_effect=respond
        check_answers.run()
        self.assertEqual(self.transport.call_count,2)

    def test_missing_key(self):
        os.environ.pop("OPENAI_API_KEY")
        self.assertEqual(chat_provider.check()["reason"],"Missing OPENAI_API_KEY")
        self.transport.assert_not_called()

    def test_provider_errors(self):
        for status, phrase in [(401,"key rejected"),(404,"unavailable"),(429,"rate limit")]:
            self.transport.side_effect=HTTPError("url",status,"",{},None)
            self.assertIn(phrase,chat_provider.check()["reason"])

    def test_bad_response(self):
        self.transport.return_value=io.BytesIO(b'{"choices":[]}')
        self.assertFalse(chat_provider.check()["ready"])

    def test_existing_ollama_configuration(self):
        os.environ.pop("ATLAS_CHAT_PROVIDER")
        self.transport.return_value=io.BytesIO(b'{"message":{"content":"OK"}}')
        self.assertTrue(chat_provider.check()["ready"])
        req=self.transport.call_args.args[0]
        self.assertEqual(req.full_url,"http://127.0.0.1:11434/api/chat")
        self.assertIsNone(req.get_header("Authorization"))

    def test_default_model_is_local(self):
        os.environ.pop("ATLAS_CHAT_PROVIDER")
        os.environ.pop("ATLAS_CHAT_MODEL")
        self.assertEqual(chat_provider.configuration(),("ollama","qwen3.5:4b"))
        self.transport.return_value=io.BytesIO(b'{"message":{"content":"OK"}}')
        self.assertTrue(chat_provider.check()["ready"])
        payload=json.loads(self.transport.call_args.args[0].data)
        self.assertEqual(payload["options"]["num_ctx"],8192)
        self.assertFalse(payload["think"])

    def test_openrouter_free_only(self):
        with patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openrouter", "ATLAS_CHAT_MODEL": "paid/model", "OPENROUTER_API_KEY": "fixture"}):
            self.assertFalse(chat_provider.check()["ready"])
            self.transport.assert_not_called()
            os.environ["ATLAS_CHAT_MODEL"] = "openrouter/free"
            self.transport.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}')
            self.assertTrue(chat_provider.check()["ready"])
            request = self.transport.call_args.args[0]
            self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(json.loads(request.data)["model"], "openrouter/free")
