import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class GraphSearchTests(unittest.TestCase):
    def test_search_finds_hidden_tail_and_respects_approval(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "DB", Path(folder) / "graph.sqlite"))
        app.init()
        with app.db() as conn:
            src = conn.execute("insert into source(w,name,status) values(1,'notes','Ready')").lastrowid
            passage = conn.execute("insert into span(s,body,loc) values(?,'text','Page 1')", (src,)).lastrowid
            conn.executemany("insert into link(p,a,rel,b) values(?,'Project','uses',?)",
                             [(passage, f"Item {i}") for i in range(181)])
        client = app.app.test_client()
        url = "/api/w/1/graph?details=1"
        initial = client.get(url).json
        self.assertTrue(initial["truncated"])
        self.assertEqual(len(initial["edges"]), 180)
        result = client.get(url + "&q=ITEM+180").json
        self.assertFalse(result["truncated"])
        self.assertEqual([edge["b"] for edge in result["edges"]], ["Item 180"])
        with app.db() as conn:
            conn.execute("update work set approved_only=1 where id=1")
        self.assertEqual(client.get(url + "&q=Item").json["edges"], [])
