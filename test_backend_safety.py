import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import app as service
import ingest


class BackendSafetyTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(service, DB=Path(folder) / "test.sqlite", EMBED_MODEL="", GRAPH_MODEL=""))
        service.init()
        self.client = service.app.test_client()
        self.headers = {"X-Workspace-Request": "1"}

    def test_failed_import_removes_partial_index_and_retries_cleanly(self):
        def interrupted(*args):
            yield "Lines 1-2", "Project ORCHID-42"
            raise ValueError("Simulated reader failure")

        service.enqueue(1, "brief.md", b"Project ORCHID-42")
        with patch.object(service, "extract", interrupted):
            service.process_one()
        with service.db() as conn:
            self.assertEqual(conn.execute("select status from source").fetchone()[0], "Failed")
            for table in ("span", "link", "idx"):
                self.assertEqual(conn.execute(f"select count(*) from {table}").fetchone()[0], 0)
        reply = self.client.patch("/api/w/1/source/1", json={"retry": True}, headers=self.headers)
        self.assertEqual(reply.status_code, 200)
        service.process_one()
        self.assertEqual(self.client.get("/api/w/1/sources").json[0]["spans"], 1)

    def test_restart_removes_only_unpublished_passages(self):
        service.enqueue(1, "published.md", b"Published ALPHA-1")
        service.enqueue(1, "interrupted.md", b"Interrupted BETA-2")
        service.process_one()
        service.process_one()
        with service.db() as conn:
            conn.execute("update source set status='Processing' where id=2")
        service.init()
        service.process_one()
        with service.db() as conn:
            passages = conn.execute("select s,count(*) from span group by s order by s").fetchall()
            self.assertEqual([tuple(row) for row in passages], [(1, 1), (2, 1)])
            self.assertEqual(conn.execute("select count(*) from idx").fetchone()[0], 2)

    def test_partial_settings_and_stale_retries_preserve_approvals(self):
        path = "/api/w/1/settings"
        self.client.post(path, headers=self.headers, json={"approved_only": True, "instructions": "Quote passages"})
        self.client.post(path, headers=self.headers, json={"rules": "Show units"})
        self.assertEqual(self.client.post(path, headers=self.headers, json=[]).status_code, 400)
        workspace = self.client.get("/api/workspaces").json[0]
        self.assertTrue(workspace["approved_only"])
        self.assertEqual(workspace["instructions"], "Quote passages")
        service.enqueue(1, "notes.md", b"Notes")
        service.process_one()
        path = "/api/w/1/source/1"
        self.client.patch(path, headers=self.headers, json={"approved": True})
        self.assertEqual(self.client.patch(path, headers=self.headers, json={"retry": True}).status_code, 409)
        self.assertEqual(self.client.patch(path, headers=self.headers, json={}).status_code, 400)
        sources = self.client.get("/api/w/1/sources")
        self.assertTrue(sources.json[0]["approved"])
        self.assertEqual(sources.headers["Cache-Control"], "no-store")

    def test_multipage_tiff_continues_after_unreadable_frame(self):
        image = io.BytesIO()
        pages = [Image.new("RGB", (12, 12), color) for color in ("white", "red", "blue")]
        pages[0].save(image, format="TIFF", save_all=True, append_images=pages[1:])
        warnings = []
        with patch.object(ingest, "ocr", side_effect=["First", ValueError("unavailable"), "Third"]):
            result = list(ingest.extract("scan.tiff", image.getvalue(), warnings))
        self.assertEqual(result, [("Image 1", "First"), ("Image 3", "Third")])
        self.assertIn("Image 2", warnings[0])

    def test_batch_import_is_atomic_and_reviewed_link_can_be_resubmitted(self):
        path = "/api/w/1/sources"
        files = [(io.BytesIO(b"Notes"), "notes.md"), (io.BytesIO(b"More"), "")]
        self.assertEqual(self.client.post(path, headers=self.headers, data={"files": files}).status_code, 400)
        self.assertEqual(self.client.get(path).json, [])
        service.enqueue(1, "brief.md", b"April service record")
        service.process_one()
        payload = {"subject": "April", "relation": "covers", "object": "service"}
        link_path = "/api/w/1/evidence/1/links"
        for _ in range(2):
            response = self.client.post(link_path, headers=self.headers, json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json), 1)
