"""Regression tests for modular app extraction and opt-in multi-user auth/isolation."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import auth
import chat_routes
import db_schema
import retrieval_planner


class AuthIsolationAndModularTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.prev_db = app.DB
        app.DB = Path(self.temp.name) / "multiuser.sqlite"
        app.init()
        self.headers = {"X-Workspace-Request": "1"}

    def tearDown(self):
        app.DB = self.prev_db

    def test_extracted_modules_and_blueprints_are_wired(self):
        self.assertIs(app._prepare_chat_turn, chat_routes._prepare_chat_turn)
        self.assertIs(app._persist_chat_message, chat_routes._persist_chat_message)
        self.assertTrue("auth_bp" in app.app.blueprints)
        self.assertTrue("chat_routes" in app.app.blueprints)
        self.assertTrue(callable(db_schema.init_db))
        self.assertTrue(callable(retrieval_planner.plan_search))

    def test_multiuser_auth_and_cross_tenant_workspace_isolation(self):
        with patch.dict(os.environ, {"FOLIO_AUTH_ENABLED": "1"}):
            self.assertTrue(auth.is_auth_enabled())
            client_a = app.app.test_client()
            client_b = app.app.test_client()

            # Unauthenticated access is blocked (401)
            self.assertEqual(client_a.get("/api/workspaces").status_code, 401)
            self.assertEqual(client_a.get("/api/w/1/sources").status_code, 401)
            self.assertEqual(client_a.get("/api/auth/me").json["authenticated"], False)

            # Register User A -> gets personal workspace + session cookie
            reg_a = client_a.post(
                "/api/auth/register",
                headers=self.headers,
                json={"username": "alice", "password": "Password123!"},
            )
            self.assertEqual(reg_a.status_code, 201)
            ws_a = reg_a.json["default_workspace_id"]
            self.assertEqual(client_a.get("/api/auth/me").json["user"]["username"], "alice")

            # Alice can list and use her workspace
            list_a = client_a.get("/api/workspaces")
            self.assertEqual(list_a.status_code, 200)
            self.assertEqual([w["id"] for w in list_a.json], [ws_a])

            res_chat_a = client_a.post(
                f"/api/w/{ws_a}/chat",
                headers=self.headers,
                json={"question": "hi"},
            )
            self.assertEqual(res_chat_a.status_code, 200)

            # Register User B -> isolated workspace
            reg_b = client_b.post(
                "/api/auth/register",
                headers=self.headers,
                json={"username": "bob", "password": "Password456!"},
            )
            self.assertEqual(reg_b.status_code, 201)
            ws_b = reg_b.json["default_workspace_id"]
            self.assertNotEqual(ws_a, ws_b)

            # Bob cannot list Alice's workspace or access any endpoint on ws_a (403)
            list_b = client_b.get("/api/workspaces")
            self.assertEqual([w["id"] for w in list_b.json], [ws_b])
            self.assertEqual(client_b.get(f"/api/w/{ws_a}/sources").status_code, 403)
            self.assertEqual(client_b.get(f"/api/w/{ws_a}/graph").status_code, 403)
            self.assertEqual(
                client_b.post(f"/api/w/{ws_a}/chat", headers=self.headers, json={"question": "peek"}).status_code,
                403,
            )

            # Wrong password fails with 401; logout invalidates session
            client_c = app.app.test_client()
            bad_login = client_c.post(
                "/api/auth/login",
                headers=self.headers,
                json={"username": "alice", "password": "WrongPassword9"},
            )
            self.assertEqual(bad_login.status_code, 401)

            good_login = client_c.post(
                "/api/auth/login",
                headers=self.headers,
                json={"username": "alice", "password": "Password123!"},
            )
            self.assertEqual(good_login.status_code, 200)
            self.assertEqual(client_c.get(f"/api/w/{ws_a}/sources").status_code, 200)

            client_c.post("/api/auth/logout", headers=self.headers, json={})
            self.assertEqual(client_c.get(f"/api/w/{ws_a}/sources").status_code, 401)


if __name__ == "__main__":
    unittest.main()
