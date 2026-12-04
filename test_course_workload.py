import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from PyPDF2 import PageObject, PdfWriter
from PyPDF2.generic import DecodedStreamObject, DictionaryObject, NameObject

import app as service
import chat_provider
import ingest


def make_text_pdf(pages):
    """Build a multi-page native-text PDF bytes buffer from a list of page line lists."""
    writer = PdfWriter()
    font_dict = DictionaryObject(
        {
            NameObject("/F1"): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
        }
    )
    for lines in pages:
        page = PageObject.create_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): font_dict})
        commands = ["BT", "/F1 12 Tf", "40 740 Td", "16 TL"]
        for idx, line in enumerate(lines):
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if idx == 0:
                commands.append(f"({safe}) Tj")
            else:
                commands.append(f"T* ({safe}) Tj")
        commands.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(commands).encode("latin-1", "replace"))
        page[NameObject("/Contents")] = stream
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class CourseWorkloadTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(folder)
        self.db_path = self.folder / "course.sqlite"
        self.enterContext(
            patch.multiple(service, DB=self.db_path, EMBED_MODEL="", GRAPH_MODEL="", ranker=None)
        )
        self.enterContext(patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "off"}))
        service.init()
        self.client = service.app.test_client()
        self.headers = {"X-Workspace-Request": "1"}

    def upload(self, name, content, workspace=1):
        data = content.encode("utf-8") if isinstance(content, str) else content
        res = self.client.post(
            f"/api/w/{workspace}/sources",
            headers=self.headers,
            data={"files": (io.BytesIO(data), name)},
        )
        self.assertEqual(res.status_code, 202)
        while service.process_one():
            pass
        return res.json

    def upload_course_pack(self, order=None, include_2025=True, workspace=1):
        handout = (
            "# Course Handout 2024\n"
            "Boundary Value Analysis -> teaches -> Equivalence Partitioning\n"
            "State Transition Testing -> practices -> Coverage Criterion\n"
            "BOUNDARY conditions and PART notes are covered in Week 2.\n"
        )
        lecture = (
            "# Lecture 4: Testing Strategies\n"
            "Regression Suite -> verifies -> Boundary Value Analysis\n"
            "Mutation Testing -> measures -> Fault Detection\n"
            "Code Q1 -> maps to -> Boundary Value Analysis\n"
        )
        tutorial = (
            "# Tutorial 3 Practice Sheet\n"
            "AND THE FOR NOT ALL OUT PART NOTE PAGE PDF HTTP\n"
            + "\n".join(f"Exercise CODE-{i:03d} discusses general principles." for i in range(60))
        )
        exam_2024_pdf = make_text_pdf(
            [
                [
                    "CS301 Final Examination 2024",
                    "Part A",
                    "Question A1: Define black-box testing.",
                    "Question A2: Explain smoke testing.",
                ],
                [
                    "Part B",
                    "Question B1 (20 marks): Design a boundary test suite for input [1, 100].",
                    "Question B2 (15 marks): Compare statement and branch coverage.",
                ],
            ]
        )
        exam_2025_pdf = make_text_pdf(
            [
                [
                    "CS301 Final Examination 2025",
                    "Part A",
                    "Question A1: List three CI pipeline stages.",
                    "Question A2: What is a test oracle?",
                ],
                [
                    "Part B",
                    "Question B1 (25 marks): Derive minimal test cases using Boundary Value Analysis.",
                    "Question B2 (20 marks): Construct a state transition table for login retries.",
                ],
                [
                    "Question B3 (15 marks): Evaluate mutation score on the payment module.",
                    "Part C",
                    "Question C1 (Bonus): Describe fuzzing harnesses.",
                ],
            ]
        )
        catalog = {
            "handout": ("Course_Handout.md", handout),
            "lecture": ("Lecture_04.md", lecture),
            "tutorial": ("Tutorial_03.md", tutorial),
            "exam2024": ("2024/Exam.pdf", exam_2024_pdf),
            "exam2025": ("2025/Exam.pdf", exam_2025_pdf),
        }
        seq = order or ["handout", "lecture", "tutorial", "exam2024", "exam2025"]
        for key in seq:
            if key == "exam2025" and not include_2025:
                continue
            name, body = catalog[key]
            self.upload(name, body, workspace=workspace)

    def test_health_and_json_errors_and_page_close(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json["ok"])
        self.assertEqual(health.json["db"], str(self.db_path))
        self.assertEqual(health.json["pid"], os.getpid())
        self.assertTrue(health.json["build"])

        # Verify 400, 403, 404, 409, 415 return JSON on /api/*
        err_400 = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": ""})
        self.assertEqual(err_400.status_code, 400)
        self.assertIn("error", err_400.json)

        err_403 = self.client.post("/api/w/1/chat", json={"question": "hi"})
        self.assertEqual(err_403.status_code, 403)
        self.assertIn("error", err_403.json)

        err_404 = self.client.get("/api/w/999/sources")
        self.assertEqual(err_404.status_code, 404)
        self.assertIn("error", err_404.json)

        self.upload("note.md", "Ready note")
        sid = self.client.get("/api/w/1/sources").json[0]["id"]
        err_409 = self.client.patch(f"/api/w/1/source/{sid}", headers=self.headers, json={"retry": True})
        self.assertEqual(err_409.status_code, 409)
        self.assertIn("error", err_409.json)

        err_415 = self.client.post(
            "/api/w/1/settings",
            headers={**self.headers, "Content-Type": "text/plain"},
            data="not json",
        )
        self.assertEqual(err_415.status_code, 415)
        self.assertIn("error", err_415.json)

        # Verify page_preview closes PdfPage in finally even if render fails
        pdf_bytes = make_text_pdf([["Hello PDF Page"]])
        self.upload("sample.pdf", pdf_bytes)
        pdf_sid = next(s["id"] for s in self.client.get("/api/w/1/sources").json if s["name"] == "sample.pdf")
        eid = self.client.get(f"/api/w/1/source/{pdf_sid}/passages").json["items"][0]["id"]
        mock_page = MagicMock()
        mock_page.get_size.return_value = (612, 792)
        mock_page.render.side_effect = RuntimeError("render boom")
        mock_doc = MagicMock()
        mock_doc.__enter__.return_value = mock_doc
        mock_doc.__len__.return_value = 1
        mock_doc.__getitem__.return_value = mock_page
        with patch("pypdfium2.PdfDocument", return_value=mock_doc):
            err_page = self.client.get(f"/api/w/1/evidence/{eid}/page")
            self.assertEqual(err_page.status_code, 500)
        mock_page.close.assert_called_once()
        # Also verify real rendering closes PdfPage cleanly and returns PNG
        ok_page = self.client.get(f"/api/w/1/evidence/{eid}/page")
        self.assertEqual(ok_page.status_code, 200)
        self.assertEqual(ok_page.mimetype, "image/png")

    def test_refresh_pdf_model_fallback_parity(self):
        pdf_v1 = make_text_pdf([["Initial digital heading"]])
        with patch.object(ingest, "ocr", side_effect=ValueError("offline")):
            self.upload("scan_refresh.pdf", pdf_v1)
        sid = self.client.get("/api/w/1/sources").json[0]["id"]
        self.assertEqual(
            self.client.patch(f"/api/w/1/source/{sid}", headers=self.headers, json={"refresh_ocr": True}).status_code,
            200,
        )
        with (
            patch.multiple(service, EMBED_MODEL="embed-test", GRAPH_MODEL="graph-test"),
            patch.object(service, "embedding", side_effect=OSError("embed offline")),
            patch.object(service, "model_links", side_effect=OSError("graph offline")),
            patch.object(ingest, "_page_needs_ocr", return_value=True),
            patch.object(ingest, "ocr", return_value="Recovered OCR line 99"),
        ):
            self.assertTrue(service.process_one())
        src = self.client.get("/api/w/1/sources").json[0]
        self.assertEqual(src["refresh_state"], "Complete")
        self.assertEqual(src["spans"], 2)

    def test_schema_migration_and_folder_upload_and_metadata_patch(self):
        legacy_db = self.folder / "legacy.sqlite"
        with closing(sqlite3.connect(legacy_db)) as conn:
            with conn:
                conn.executescript(
                """
                create table work(id integer primary key, name text not null, instructions text default '', rules text default '', approved_only integer default 0);
                create table source(id integer primary key autoincrement, w integer, name text, hash text, content blob, status text, approved integer default 0, warnings text default '[]', created integer, unique(w,name,hash));
                create table span(id integer primary key autoincrement, s integer, loc text, body text, vec text, model text);
                create virtual table idx using fts5(title, body, tokenize='porter unicode61');
                create table link(id integer primary key, p integer, a text, rel text, b text);
                create table message(id integer primary key, w integer, q text, answer text, refs text, mode text);
                create table pdf_refresh(s integer primary key, state text not null, detail text not null default '');
                insert into work(id, name) values(1, 'Legacy');
                insert into source(id, w, name, hash, content, status, approved, warnings, created) values(1, 1, 'old.md', 'h1', X'41', 'Ready', 1, '[]', 1);
                insert into span(id, s, loc, body) values(1, 1, 'Lines 1-1', 'Legacy fact');
                insert into message(id, w, q, answer, refs, mode) values(1, 1, 'Old q', 'Legacy fact [1]', '[{"id":1,"s":1,"name":"old.md","loc":"Lines 1-1"}]', 'Local AI');
                """
            )
        with patch.object(service, "DB", legacy_db):
            service.init()
            history = self.client.get("/api/w/1/chat").json
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["cited_ids"], [1])
            self.assertEqual(history[0]["cited_passage_ids"], [1])

        # Folder subpath uploads should not overwrite each other; duplicates notify cleanly
        pdf24 = make_text_pdf([["2024 Exam Question 1"]])
        pdf25 = make_text_pdf([["2025 Exam Question 1"]])
        res = self.client.post(
            "/api/w/1/sources",
            headers=self.headers,
            data={
                "files": [
                    (io.BytesIO(pdf24), "/2024/Exam.pdf"),
                    (io.BytesIO(pdf25), "2025/Exam.pdf"),
                    (io.BytesIO(b"Shared text"), "../handout/notes.md"),
                ]
            },
        )
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json["queued"], 3)
        while service.process_one():
            pass

        dup_res = self.client.post(
            "/api/w/1/sources",
            headers=self.headers,
            data={"files": [(io.BytesIO(pdf24), "2024/Exam.pdf")]},
        )
        self.assertEqual(dup_res.status_code, 202)
        self.assertEqual(dup_res.json["duplicates"], ["2024/Exam.pdf"])
        self.assertEqual(dup_res.json["skipped"], 1)

        sources = self.client.get("/api/w/1/sources").json
        by_name = {s["name"]: s for s in sources}
        self.assertIn("2024/Exam.pdf", by_name)
        self.assertIn("2025/Exam.pdf", by_name)
        self.assertIn("handout/notes.md", by_name)
        self.assertEqual(by_name["2024/Exam.pdf"]["role"], "exam")
        self.assertEqual(by_name["2024/Exam.pdf"]["year"], 2024)
        self.assertEqual(by_name["2025/Exam.pdf"]["year"], 2025)
        self.assertIn("edge_count", by_name["2024/Exam.pdf"])
        self.assertIsInstance(by_name["2024/Exam.pdf"]["coverage"], dict)

        patch_res = self.client.patch(
            f"/api/w/1/source/{by_name['handout/notes.md']['id']}",
            headers=self.headers,
            json={"role": "syllabus", "year": 2025},
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.json["role"], "syllabus")
        self.assertEqual(patch_res.json["year"], 2025)

    def test_word_boundary_chunking_and_relationships_and_graph_invariance(self):
        # Verify BOUNDARY is never split into BOUNDAR/BOUNDARY in stored chunks
        long_text = ("word " * 335) + "BOUNDARY analysis is essential. " + ("detail " * 80)
        self.upload("boundary_notes.md", long_text)
        with service.db() as conn:
            bodies = [r[0] for r in conn.execute("select body from span").fetchall()]
        self.assertGreater(len(bodies), 1)
        for b in bodies:
            self.assertNotIn("BOUNDAR ", b)
            self.assertNotRegex(b, r"\bBOUNDAR\b")

        # Verify relationships() filters stopwords, handles · and | with blank cells, and preserves explicit triples
        noisy_chunk = (
            "AND THE FOR NOT ALL OUT PART NOTE PAGE PDF HTTP\n"
            + "\n".join(f"ITEM-{i:03d}" for i in range(70))
            + "\nBoundary Value Analysis -> tests -> Edge Cases\n"
            "Lot: L-204 · Notes:  · Supplier: Northline Supply\n"
            "A2 Code: P7 | B2 Blank:  | C2 Owner: Maintenance Team\n"
        )
        triples = service.relationships(noisy_chunk)
        self.assertIn(("Boundary Value Analysis", "tests", "Edge Cases"), triples)
        self.assertIn(("L-204", "Supplier", "Northline Supply"), triples)
        self.assertIn(("P7", "C2 Owner", "Maintenance Team"), triples)
        for bad in ("AND", "THE", "FOR", "NOT", "ALL", "OUT", "PART", "NOTE", "PAGE", "PDF", "HTTP"):
            self.assertNotIn(("", "mentions", bad), triples)

        # Verify import-order permutation invariance & overview balancing across all sources
        w1 = self.client.post("/api/workspaces", headers=self.headers, json={"name": "Order A"}).json["id"]
        w2 = self.client.post("/api/workspaces", headers=self.headers, json={"name": "Order B"}).json["id"]
        # Add extra noisy links (>180 total) and duplicate mentions across pages
        self.upload_course_pack(order=["tutorial", "lecture", "handout", "exam2024", "exam2025"], workspace=w1)
        self.upload_course_pack(order=["exam2025", "exam2024", "handout", "lecture", "tutorial"], workspace=w2)
        # Add one source with 0 semantic edges and 0 mentions
        self.upload("blank_cover.md", "cover page only", workspace=w1)
        self.upload("blank_cover.md", "cover page only", workspace=w2)

        g1 = self.client.get(f"/api/w/{w1}/graph?details=1").json
        g2 = self.client.get(f"/api/w/{w2}/graph?details=1").json
        sig1 = [(e["a"], e["rel"], e["b"], e["support_count"]) for e in g1["edges"]]
        sig2 = [(e["a"], e["rel"], e["b"], e["support_count"]) for e in g2["edges"]]
        self.assertEqual(sig1, sig2)
        represented = {e["name"] for e in g1["edges"]}
        self.assertIn("Course_Handout.md", represented)
        self.assertIn("Lecture_04.md", represented)
        self.assertIn("Tutorial_03.md", represented)
        zero_names = {s["name"] for s in g1["coverage"]["zero_semantic_edge_sources"]}
        self.assertIn("blank_cover.md", zero_names)
        self.assertIn("Tutorial_03.md", zero_names)

        # Node/source click beyond 180 returns all matching source edges
        srcs1 = self.client.get(f"/api/w/{w1}/sources").json
        tut_id = next(s["id"] for s in srcs1 if s["name"] == "Tutorial_03.md")
        tut_graph = self.client.get(f"/api/w/{w1}/graph?details=1&source={tut_id}").json
        self.assertGreaterEqual(len(tut_graph["edges"]), 60)

    def test_greetings_and_dated_exam_enumeration_and_missing_paper(self):
        # Pure greeting in empty workspace: never calls search() or chat_provider.generate()
        with (
            patch.object(service, "search", side_effect=AssertionError("search should not run on greeting")),
            patch.object(chat_provider, "generate", side_effect=AssertionError("generate should not run on greeting")),
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openai", "ATLAS_CHAT_MODEL": "test", "OPENAI_API_KEY": "fixture"}),
        ):
            r_empty = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "hi"}).json
            self.assertEqual(r_empty["mode"], "Greeting")
            self.assertEqual(r_empty["refs"], "[]")
            self.assertIn("no searchable ready sources", r_empty["answer"].lower())

        # Missing-paper control (has 2024 exam, NO 2025 exam)
        self.upload_course_pack(include_2025=False)
        with (
            patch.object(service, "search", side_effect=AssertionError("search should not run on greeting")),
            patch.object(chat_provider, "generate", side_effect=AssertionError("generate should not run on greeting")),
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openai", "ATLAS_CHAT_MODEL": "test", "OPENAI_API_KEY": "fixture"}),
        ):
            r_ready = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "Hey there!"}).json
            self.assertEqual(r_ready["mode"], "Greeting")
            self.assertIn("ready", r_ready["answer"].lower())

        # Missing 2025 paper under Evidence search: does NOT leak 2024/Exam.pdf
        missing_off = self.client.post(
            "/api/w/1/chat", headers=self.headers, json={"question": "Hi, list the 2025 Part B questions"}
        ).json
        self.assertEqual(missing_off["candidates"], [])
        self.assertEqual(missing_off["cited_ids"], [])
        self.assertIn("2025", missing_off["answer"])
        self.assertIn("2024/Exam.pdf", missing_off["answer"])

        # Missing 2025 paper with mocked LLM: explains missing paper using manifest without "invalid citations"
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "sk-or-fixture1234567890"}),
            patch.object(
                chat_provider,
                "urlopen",
                return_value=io.BytesIO(
                    json.dumps(
                        {
                            "model": "meta-llama/llama-3.3-70b-instruct:free",
                            "choices": [
                                {
                                    "message": {
                                        "content": "No 2025 exam paper is uploaded in this workspace; only 2024/Exam.pdf is present."
                                    }
                                }
                            ],
                        }
                    ).encode()
                ),
            ),
        ):
            missing_llm = self.client.post(
                "/api/w/1/chat", headers=self.headers, json={"question": "List the 2025 Part B questions"}
            ).json
            self.assertEqual(missing_llm["mode"], "OpenRouter")
            self.assertEqual(missing_llm["cited_ids"], [])
            self.assertEqual(missing_llm["resolved_model"], "meta-llama/llama-3.3-70b-instruct:free")

        # Now upload 2025/Exam.pdf and verify mixed greeting + Part B isolation in sequential order
        self.upload_course_pack(order=["exam2025"])
        part_b = self.client.post(
            "/api/w/1/chat", headers=self.headers, json={"question": "Hi, list the 2025 Part B questions"}
        ).json
        refs = part_b["candidates"]
        self.assertTrue(refs)
        self.assertTrue(all(r["name"] == "2025/Exam.pdf" for r in refs))
        self.assertEqual([r["loc"] for r in refs], ["Page 2", "Page 3"])
        self.assertEqual(part_b["cited_ids"], [1, 2])
        self.assertIn("Question B1", part_b["answer"])
        self.assertIn("Question B3", part_b["answer"])
        self.assertNotIn("Question A1", part_b["answer"])

    def test_citations_followups_hardest_and_revision_history(self):
        self.upload_course_pack()

        # Hardest question out of all: clarifying question accepted cleanly without "invalid citations"
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "sk-or-fixture1234567890"}),
            patch.object(
                chat_provider,
                "urlopen",
                return_value=io.BytesIO(
                    json.dumps(
                        {
                            "model": "qwen/qwen3-coder:free",
                            "choices": [
                                {
                                    "message": {
                                        "content": "Could you clarify which paper (2024 or 2025) and what criterion defines 'hardest' (marks, steps, or topic)?"
                                    }
                                }
                            ],
                        }
                    ).encode()
                ),
            ),
        ):
            hard = self.client.post(
                "/api/w/1/chat", headers=self.headers, json={"question": "What is the hardest question out of all?"}
            ).json
            self.assertEqual(hard["mode"], "OpenRouter")
            self.assertEqual(hard["cited_ids"], [])

        # Comma-separated citations [1, 2] and follow-up state ("What about Part B?")
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openai", "ATLAS_CHAT_MODEL": "gpt-test", "OPENAI_API_KEY": "fixture"}),
            patch.object(
                chat_provider,
                "urlopen",
                side_effect=[
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": "Part A covers CI stages and test oracles [1]."}}]}).encode()),
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": "Part B covers Boundary Value Analysis, state transitions, and mutation score [1, 2]."}}]}).encode()),
                ],
            ) as mock_http,
        ):
            t1 = self.client.post(
                "/api/w/1/chat", headers=self.headers, json={"question": "List 2025 exam Part A questions"}
            ).json
            self.assertEqual(t1["mode"], "OpenAI")
            self.assertEqual(t1["cited_ids"], [1])
            t2 = self.client.post(
                "/api/w/1/chat", headers=self.headers, json={"question": "What about Part B?"}
            ).json
            self.assertEqual(t2["mode"], "OpenAI")
            self.assertEqual(t2["cited_ids"], [1, 2])
            self.assertEqual([r["loc"] for r in t2["candidates"]], ["Page 2", "Page 3"])
            payload2 = json.loads(json.loads(mock_http.call_args_list[1].args[0].data)["messages"][-1]["content"])
            self.assertEqual(payload2["previous_question"], "List 2025 exam Part A questions")
            self.assertIn("2025/Exam.pdf", payload2["active_sources"])

        # Wait: verify invalid citations [99] are still caught
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openai", "ATLAS_CHAT_MODEL": "gpt-test", "OPENAI_API_KEY": "fixture"}),
            patch.object(
                chat_provider,
                "urlopen",
                return_value=io.BytesIO(json.dumps({"choices": [{"message": {"content": "Claim [99]."}}]}).encode()),
            ),
        ):
            bad = self.client.post(
                "/api/w/1/chat", headers=self.headers, json={"question": "What does Boundary Value Analysis teach?"}
            ).json
            self.assertEqual(bad["mode"], "Evidence search · model returned invalid citations")

        # Revision persistence: updating Course_Handout.md does NOT hide prior chat turns, and marks superseded=True
        self.upload("Course_Handout.md", "# Course Handout Revised\nUpdated syllabus policy.")
        history = self.client.get("/api/w/1/chat").json
        self.assertTrue(any(m["q"] == "What does Boundary Value Analysis teach?" for m in history))
        handout_turn = next(m for m in history if m["q"] == "What does Boundary Value Analysis teach?")
        superseded_ref = next(c for c in handout_turn["candidates"] if c["name"] == "Course_Handout.md")
        self.assertTrue(superseded_ref["superseded"])

        # Clicking superseded citation from preserved chat history still inspects evidence & links (200)
        ev = self.client.get(f"/api/w/1/evidence/{superseded_ref['id']}")
        self.assertEqual(ev.status_code, 200)
        self.assertTrue(ev.json["superseded"])
        self.assertEqual(ev.json["role"], "handout")
        self.assertEqual(ev.json["year"], 2024)
        self.assertEqual(self.client.get(f"/api/w/1/evidence/{superseded_ref['id']}/links").status_code, 200)

        # Superseded PDF revision also keeps /evidence/<id>, /links, and /page inspectable, while /source/<s>/passages stays 404
        pdf_v1_ref = next(
            r for r in self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "List 2024 exam Part A questions"}).json["candidates"]
        )
        self.upload("2024/Exam.pdf", make_text_pdf([["CS301 Final Examination 2024", "Part A", "Question A1: Revised question."]]))
        pdf_ev = self.client.get(f"/api/w/1/evidence/{pdf_v1_ref['id']}")
        self.assertEqual(pdf_ev.status_code, 200)
        self.assertTrue(pdf_ev.json["superseded"])
        self.assertEqual(pdf_ev.json["role"], "exam")
        self.assertEqual(pdf_ev.json["year"], 2024)
        self.assertEqual(self.client.get(f"/api/w/1/evidence/{pdf_v1_ref['id']}/page").status_code, 200)
        self.assertEqual(self.client.get(f"/api/w/1/source/{pdf_v1_ref['s']}/passages").status_code, 404)

        # Deleting the old revision still returns 404 on /evidence/<id>
        self.assertEqual(self.client.delete(f"/api/w/1/source/{superseded_ref['s']}", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(f"/api/w/1/evidence/{superseded_ref['id']}").status_code, 404)

    def test_chat_provider_ollama_general_ctx_and_http_error_detail(self):
        # Any Ollama model receives num_ctx=8192 and retries without think if HTTP 400 rejects think
        err_body = io.BytesIO(b'{"error":"model does not support thinking"}')
        ok_body = io.BytesIO(b'{"model":"llama3.2","message":{"content":"<think>hidden</think>Answer here"}}')
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "ollama", "ATLAS_CHAT_MODEL": "llama3.2"}),
            patch.object(
                chat_provider,
                "urlopen",
                side_effect=[HTTPError("http://127.0.0.1:11434/api/chat", 400, "Bad Request", {}, err_body), ok_body],
            ) as mock_send,
        ):
            out = chat_provider.generate([{"role": "user", "content": "hello"}])
            self.assertEqual(out, "Answer here")
            first_payload = json.loads(mock_send.call_args_list[0].args[0].data)
            second_payload = json.loads(mock_send.call_args_list[1].args[0].data)
            self.assertEqual(first_payload["options"]["num_ctx"], 8192)
            self.assertFalse(first_payload["think"])
            self.assertNotIn("think", second_payload)

        # HTTP error detail extraction
        rate_err = HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Too Many Requests",
            {},
            io.BytesIO(b'{"error":{"message":"Free tier quota exceeded for today"}}'),
        )
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "sk-or-test1234567890"}),
            patch.object(chat_provider, "urlopen", side_effect=rate_err),
        ):
            status = chat_provider.check()
            self.assertFalse(status["ready"])
            self.assertIn("Free tier quota exceeded for today", status["reason"])

    def test_retrieval_hyphen_short_id_bridge_dominance_and_excerpt_alignment(self):
        # Hyphenated ID B-17 shouldn't be matched by unrelated B + 17 pages; 2-char Q1 bridges from top-3 hits
        self.upload("exact_part.md", "Part B-17 handles voltage surge protection via module Q1.")
        self.upload("distractor.md", "Section B lists 17 unrelated administrative rules.")
        self.upload("q1_spec.md", "Module Q1 specification: rated at 24V DC.")
        with service.db() as conn:
            hits = [r["name"] for r in service.search(conn, 1, 0, "voltage B-17 specification")]
        self.assertIn("exact_part.md", hits)
        self.assertIn("q1_spec.md", hits)
        self.assertLess(hits.index("exact_part.md"), hits.index("distractor.md") if "distractor.md" in hits else len(hits))

        # Per-source dominance cap: 1 huge file with 8 sections shouldn't crowd out 4 distinct matching files
        big_md = "\n".join(f"# Section {i}\nBranch coverage metric details {i}." for i in range(1, 9))
        self.upload("big_notes.md", big_md)
        self.upload("extra_a.md", "Branch coverage threshold is 80%.")
        self.upload("extra_b.md", "Branch coverage applies to core modules.")
        self.upload("extra_c.md", "Branch coverage report generated nightly.")
        self.upload("extra_d.md", "Branch coverage gate blocks unsafe merges.")
        res = self.client.post(
            "/api/w/1/chat", headers=self.headers, json={"question": "branch coverage"}
        ).json
        names = [r["name"] for r in res["candidates"]]
        self.assertLessEqual(names.count("big_notes.md"), 2)
        self.assertTrue({"extra_a.md", "extra_b.md", "extra_c.md", "extra_d.md"} <= set(names))
        # Evidence search excerpt count matches displayed cited_ids
        self.assertEqual(res["cited_ids"], list(range(1, len(res["candidates"]) + 1)))
        for idx in res["cited_ids"]:
            self.assertIn(f"[{idx}]", res["answer"])


if __name__ == "__main__":
    unittest.main()
