import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class WorkspaceKeyTests(unittest.TestCase):
    def test_use_replace_isolate_and_remove(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "DB", Path(folder) / "test.sqlite"))
        self.enterContext(patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "off"}))
        app.init()
        client = app.app.test_client()
        headers = {"X-Workspace-Request": "1"}
        route = "/api/w/1/model"
        other = client.post("/api/workspaces", headers=headers, json={"name":"Other"}).json["id"]
        self.assertEqual(client.put(route, headers=headers, json={"key":"invalid"}).status_code, 400)
        for key in ["sk-or-fixture01234567", "sk-or-replacement01234567"]:
            res = client.put(route, headers=headers, json={"key":key})
            self.assertEqual(res.status_code, 200)
            config = client.get(route)
            self.assertNotIn(key, config.get_data(as_text=True))
            self.assertEqual(config.json["provider"], "openrouter")
            self.assertEqual(client.get(f"/api/w/{other}/model").json["provider"], "off")
            with patch("chat_provider.urlopen", return_value=io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}')) as send:
                self.assertTrue(client.post(route + "/check", headers=headers).json["ready"])
                request = send.call_args.args[0]
                self.assertEqual(json.loads(request.data)["model"], "openrouter/free")
                self.assertEqual(request.get_header("Authorization"), "Bearer " + key)
        self.assertEqual(client.delete(route, headers=headers).status_code, 200)
        self.assertFalse(client.get(route).json["session_key"])
        self.assertEqual(client.get(route).json["provider"], "off")
