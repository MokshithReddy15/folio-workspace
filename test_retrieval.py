import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app


class IdentifierRetrievalTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(app, DB=Path(folder) / "test.sqlite",
                                        EMBED_MODEL="", GRAPH_MODEL="", ranker=None))
        app.init()

    def upload(self, name, body, workspace=1):
        app.enqueue(workspace, name, body.encode())
        self.assertTrue(app.process_one())

    def search(self, question, approved_only=False):
        with app.db() as conn:
            rows = app.search(conn, 1, int(approved_only), question)
        return [row["name"] for row in rows[:5]]

    def test_find_owner_without_query_naming_the_shared_code(self):
        self.upload("brief.md", "The Finch Workshop has record FW-0184.")
        for index in range(7):
            self.upload(f"register-{index}.csv", f"Reference,Custodian\nOTHER-{index},Unrelated")
        self.upload("inventory.csv", "Reference,Custodian\nFW-0184,Operations")
        hits = self.search("Who is the custodian for the Finch Workshop?")
        self.assertIn("brief.md", hits)
        self.assertIn("inventory.csv", hits)

    def test_bridge_respects_approval_revisions_and_workspace(self):
        self.upload("brief.md", "Obsidian Bridge uses ticket OP-4177.")
        self.upload("old-code.md", "Assigned OP-4177.")
        self.upload("old-code.md", "Reassigned to OP-8562.")
        self.upload("pending.md", "Assigned OP-4177.")
        with app.db() as conn:
            conn.execute("update source set approved=1 where name <> 'pending.md'")
            other = conn.execute("insert into work(name) values('Other')").lastrowid
        self.upload("foreign.md", "Assigned OP-4177.", other)
        self.assertEqual(self.search("Obsidian Bridge", approved_only=True), ["brief.md"])
        self.assertEqual(set(self.search("Obsidian Bridge")), {"brief.md", "pending.md"})

    def test_widely_reused_code_does_not_expand_to_arbitrary_sources(self):
        self.upload("brief.md", "Citrine Annex uses COMMON-101.")
        for index in range(10):
            self.upload(f"other-{index}.md", "Filed under COMMON-101.")
        self.assertEqual(self.search("Citrine Annex"), ["brief.md"])

    def test_damaged_embeddings_leave_valid_vectors_searchable(self):
        vectors = ["[1,0]", "[0,0]", "[1,2,3]", "bad json", "[NaN,0]"]
        for index, vector in enumerate(vectors):
            name = f"record-{index}.md"
            self.upload(name, f"Fixture entry {index}")
            with app.db() as conn:
                conn.execute("update span set vec=?,model='test' where s=(select id from source where name=?)",
                             (vector, name))
        with patch.object(app, "EMBED_MODEL", "test"), patch.object(app, "embedding", return_value=[1, 0]):
            self.assertEqual(self.search("semantics"), ["record-0.md"])

    def test_failed_or_incomplete_reranker_preserves_lexical_evidence(self):
        self.upload("brief.md", "Citrine Annex signed the agreement.")
        ranker = Mock()
        with patch.object(app, "ranker", ranker):
            ranker.predict.side_effect = RuntimeError("runtime unavailable")
            self.assertEqual(self.search("Citrine Annex"), ["brief.md"])
            ranker.predict.side_effect = None
            ranker.predict.return_value = []
            self.assertEqual(self.search("Citrine Annex"), ["brief.md"])
