import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class SourceReaderTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(app,DB=Path(folder)/"test.sqlite",GRAPH_MODEL="",EMBED_MODEL=""))
        app.init()
        self.client = app.app.test_client()
        self.headers = {"X-Workspace-Request":"1"}

    def upload(self, content):
        upload = self.client.post("/api/w/1/sources", data={"files":(io.BytesIO(content),"rows.csv")},headers=self.headers)
        self.assertEqual(upload.status_code,202)
        self.assertTrue(app.process_one())
        return self.client.get("/api/w/1/sources").json[0]["id"]

    def test_pagination_filter_and_evidence(self):
        rows = "Name,Spec\n" + "\n".join(f"Entry,{i}%" for i in range(23))
        source = self.upload(rows.encode())
        url = f"/api/w/1/source/{source}/passages"
        first = self.client.get(url).json
        second = self.client.get(url,query_string={"after":first["next_after"]}).json
        items = first["items"] + second["items"]
        self.assertEqual([len(first["items"]),len(second["items"])],[20,3])
        self.assertIsNone(second["next_after"])
        self.assertEqual(len({item["id"] for item in items}),23)
        found = self.client.get(url,query_string={"q":"22%"}).json["items"]
        self.assertEqual([item["loc"] for item in found],["Row 24"])
        evidence = self.client.get(f"/api/w/1/evidence/{found[0]['id']}").json
        self.assertIn("22%",evidence["body"])
        self.assertEqual(self.client.get(url+"?after=-5").status_code,400)

    def test_source_visibility(self):
        first = self.upload(b"Name\nOld entry\n")
        second = self.upload(b"Name\nNew entry\n")
        other = self.client.post("/api/workspaces",json={"name":"Other"},headers=self.headers).json["id"]
        self.assertEqual(self.client.get(f"/api/w/{other}/source/{second}/passages").status_code,404)
        old = f"/api/w/1/source/{first}/passages"
        new = f"/api/w/1/source/{second}/passages"
        self.assertEqual(self.client.get(old).status_code,404)
        self.assertEqual(self.client.get(new).status_code,200)
        self.client.post("/api/w/1/settings",json={"approved_only":True},headers=self.headers)
        self.assertEqual(self.client.get(new).status_code,404)
        self.client.patch(f"/api/w/1/source/{second}",json={"approved":True},headers=self.headers)
        self.assertEqual(self.client.get(new).status_code,200)
