import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import rag_engine


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "DB", Path(folder) / "test.sqlite"))
        self.enterContext(patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "off", "FOLIO_OFFLINE_TAGGER": "1"}))
        app.init()
        self.client = app.app.test_client()
        self.headers = {"X-Workspace-Request": "1"}

    def ask(self, **payload):
        return self.client.post("/api/w/1/chat", headers=self.headers, json=payload)

    def test_manual_modes_bypass_classifier_and_general_skips_indexes(self):
        with patch.object(rag_engine, "classify_intent", side_effect=AssertionError), patch.object(
            app.graph_engine, "get_graph_payload", side_effect=AssertionError
        ), patch.object(app, "_searchable_sources", side_effect=AssertionError):
            res = self.ask(question="Find my documents", mode="general")
            self.assertEqual(res.json["intent"], "CASUAL")
            self.assertEqual(res.json["candidates"], [])
        self.assertEqual(self.ask(question="Show coverage", mode="graph").json["intent"], "GRAPH_QUERY")
        self.assertEqual(self.ask(question="Hi", mode="sources").json["intent"], "RAG_STUDY")

    def test_prompt_validation_and_readiness(self):
        for payload in (dict(question=None), dict(question="x"*4001), dict(question="hi", mode="invalid")):
            self.assertEqual(self.ask(**payload).status_code, 400)
        self.assertEqual(self.client.get("/api/ready").status_code, 200)
        with app.db() as c:
            c.execute("drop table kg_edge")
        self.assertEqual(self.client.get("/api/ready").status_code, 503)

    def test_section_listing_preserves_boundaries_and_citations(self):
        paper = b"Part A\n1. Skip me.\nPart B\n21. Explain paging.\n22. Describe deadlock.\nPart C\n23. Skip this too."
        res = self.client.post("/api/w/1/sources", headers=self.headers,
                               data={"files": (io.BytesIO(paper), "May 2026 exam.md"), "category": "PYQ"})
        self.assertEqual(res.status_code, 202)
        while app.process_one():
            pass
        result = self.ask(question="List all Part B questions from May 2026", mode="sources").json
        self.assertIn("21. Explain paging.", result["answer"])
        self.assertIn("22. Describe deadlock.", result["answer"])
        self.assertNotIn("Skip", result["answer"])
        self.assertTrue(result["cited_ids"])
        self.assertEqual(result["mode"], "Paper section")

    def test_questions_after_first_200_are_searchable(self):
        with app.db() as c:
            sid = c.execute("insert into source(w,name,status) values(1,'Exam','Ready')").lastrowid
            for i in range(215):
                pid = c.execute("insert into span(s,loc,body) values(?,?,?)", (sid,str(i),"body")).lastrowid
                question = "xylophone" if i == 214 else "unrelated"
                c.execute("insert into question_index(w,s,span_id,text) values(1,?,?,?)", (sid,pid,question))
            hits = rag_engine._question_index_candidates(c,1,0,None,None,[],None,"xylophone",
                                                         app.FIELDS,app.JOIN,app.SCOPE,[1,0])
            self.assertEqual([row["id"] for row in hits], [pid])

    def test_first_request_without_id_keeps_history_in_selected_thread(self):
        with app.db() as c:
            first = app._resolve_or_create_conversation(c,1,None)[0]
            c.execute("insert into conversation(w,title,created,updated) values(1,'second',1,9999999999)")
        self.ask(question="first-thread-marker",mode="general",conversation_id=first)
        with app.db() as c:
            c.execute("update conversation set updated=9999999999 where title='second'")
        with patch.object(app.chat_provider,"configuration",return_value=("ollama","mock")):
            turn = app._prepare_chat_turn(1,{"question":"second-thread-prompt","mode":"general"})
        self.assertNotIn("first-thread-marker", str(turn["messages"]))

    def test_corpus_gate_uses_visible_body_text_even_without_metadata(self):
        with app.db() as c:
            sid = c.execute("insert into source(w,name,status) values(1,'notes','Ready')").lastrowid
            pid = c.execute("insert into span(s,loc,body) values(?,?,?)", (sid,"line","xylophone")).lastrowid
            c.execute("insert into idx(rowid,title,body) values(?,?,?)",(pid,"notes","xylophone"))
            self.assertEqual(rag_engine.corpus_affinity_score(c,1,"xylophone")["fts_hits"],1)
            self.assertEqual(rag_engine.corpus_affinity_score(c,1,"xylophone",approved_only=1)["fts_hits"],0)

    def test_worker_ownership_excludes_second_instance_and_releases_on_exit(self):
        from worker_lock import worker_lock
        with worker_lock(app.DB):
            with self.assertRaises(RuntimeError), worker_lock(app.DB):
                pass
        with worker_lock(app.DB):
            pass

