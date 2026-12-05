import io
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import app as service
import chat_provider
import rag_engine


def _parse_sse(raw_bytes):
    text = raw_bytes.decode("utf-8", "replace")
    events = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        ev_name = "message"
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:"):].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


class RagRouterTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db_path = Path(self.folder) / "rag_router.sqlite"
        self.enterContext(
            patch.multiple(service, DB=self.db_path, EMBED_MODEL="", GRAPH_MODEL="", ranker=None)
        )
        self.enterContext(patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "off", "FOLIO_OFFLINE_TAGGER": "1"}))
        service.init()
        self.client = service.app.test_client()
        self.headers = {"X-Workspace-Request": "1"}

    def upload(self, name, body, category=None, workspace=1):
        data = {"files": (io.BytesIO(body.encode("utf-8")), name)}
        if category:
            data["category"] = category
        res = self.client.post(f"/api/w/{workspace}/sources", headers=self.headers, data=data)
        self.assertEqual(res.status_code, 202)
        while service.process_one():
            pass
        return res.json

    def upload_academic_corpus(self):
        self.upload(
            "Course_Handout.md",
            (
                "# CS302 Database Systems - Course Handout\n"
                "## Unit 1: Relational Algebra and SQL\n"
                "Topics: Relational Algebra, Selection, Projection, SQL Joins\n"
                "## Unit 2: Normalization and Functional Dependencies\n"
                "Topics: BCNF, Third Normal Form, Functional Dependencies, Lossless Join\n"
                "## Unit 3: Transactions and Concurrency Control\n"
                "Topics: ACID Properties, Two-Phase Locking, Serializability\n"
            ),
            category="Course Handout",
        )
        self.upload(
            "Unit1_Slides.md",
            (
                "# Unit 1: Relational Algebra and SQL\n"
                "Selection (sigma) filters tuples satisfying a predicate. Projection (pi) selects columns.\n"
                "Equijoin and natural join combine relations on matching join attributes.\n"
                "Topics: Relational Algebra, SQL Joins\n"
            ),
            category="Unit PPT / Notes",
        )
        self.upload(
            "Unit2_Notes.md",
            (
                "# Unit 2: Normalization and Functional Dependencies\n"
                "A relation is in BCNF if for every non-trivial functional dependency X -> Y, X is a superkey.\n"
                "Third Normal Form (3NF) prevents transitive dependencies while preserving dependencies.\n"
                "Topics: BCNF, Third Normal Form, Functional Dependencies\n"
            ),
            category="Unit PPT / Notes",
        )
        self.upload(
            "Unit1_Practice.md",
            (
                "# Unit 1 Practice Sheet\n"
                "Q1: Write a relational algebra expression using selection and projection to find CS students.\n"
                "Q2: Compare natural join and theta join with an example.\n"
            ),
            category="Practice Questions",
        )
        self.upload(
            "PYQ_2025.md",
            (
                "# CS302 Final Exam 2025\n"
                "## Unit 1\n"
                "Q1 (10 marks): Explain relational algebra selection and SQL joins with a schema example.\n"
                "## Unit 2\n"
                "Q2 (15 marks): Prove whether R(A,B,C) with functional dependencies A->B, B->C is in BCNF or 3NF.\n"
                "## Unit 3\n"
                "Q3 (10 marks): Define Two-Phase Locking and conflict serializability.\n"
            ),
            category="PYQ",
        )

    def test_embeddings_fallback_hierarchy_and_stored_vectors(self):
        v1, m1 = rag_engine.compute_embedding("Relational algebra selection and projection")
        v2, m2 = rag_engine.compute_embedding("Relational algebra selection and projection")
        v3, _ = rag_engine.compute_embedding("Bananas and tropical gardening tips")
        self.assertEqual(m1, "local-hash-256")
        self.assertEqual(m2, "local-hash-256")
        self.assertEqual(len(v1), 256)
        self.assertEqual(v1, v2)
        self.assertAlmostEqual(math.sqrt(sum(x * x for x in v1)), 1.0, places=4)

        v_sim, _ = rag_engine.compute_embedding("Relational algebra projection filters")
        dot_related = sum(a * b for a, b in zip(v1, v_sim))
        dot_unrelated = sum(a * b for a, b in zip(v1, v3))
        self.assertGreater(dot_related, dot_unrelated)

        # OpenRouter embedding endpoint is skipped unless FOLIO_ALLOW_PAID_MODELS=1
        with (
            patch.dict(os.environ, {"OPENROUTER_EMBED_MODEL": "openai/text-embedding-3-small", "OPENROUTER_API_KEY": "sk-or-test123"}),
            patch.object(rag_engine, "urlopen") as mock_or_blocked,
        ):
            vec_free, model_free = rag_engine.compute_embedding("SQL joins")
            self.assertEqual(model_free, "local-hash-256")
            self.assertEqual(len(vec_free), 256)
            mock_or_blocked.assert_not_called()

        # When FOLIO_ALLOW_PAID_MODELS=1, OpenRouter embedding endpoint runs + falls back cleanly on HTTP error
        with (
            patch.dict(os.environ, {"OPENROUTER_EMBED_MODEL": "openai/text-embedding-3-small", "OPENROUTER_API_KEY": "sk-or-test123", "FOLIO_ALLOW_PAID_MODELS": "1"}),
            patch.object(
                rag_engine,
                "urlopen",
                return_value=io.BytesIO(json.dumps({"data": [{"embedding": [0.6, 0.8]}]}).encode()),
            ) as mock_or,
        ):
            vec, model_name = rag_engine.compute_embedding("SQL joins")
            self.assertEqual(model_name, "openai/text-embedding-3-small")
            self.assertEqual(vec, [0.6, 0.8])
            self.assertEqual(mock_or.call_args.args[0].full_url, "https://openrouter.ai/api/v1/embeddings")

        with (
            patch.dict(os.environ, {"OPENROUTER_EMBED_MODEL": "openai/text-embedding-3-small", "OPENROUTER_API_KEY": "sk-or-test123", "FOLIO_ALLOW_PAID_MODELS": "1"}),
            patch.object(rag_engine, "urlopen", side_effect=HTTPError("url", 503, "Down", {}, None)),
        ):
            vec_fb, model_fb = rag_engine.compute_embedding("SQL joins")
            self.assertEqual(model_fb, "local-hash-256")
            self.assertEqual(len(vec_fb), 256)

        # Every uploaded chunk & segmented question stores vectors + metadata in SQLite
        self.upload_academic_corpus()
        with service.db() as conn:
            spans = conn.execute("select vec, model, doc_type from span").fetchall()
            self.assertGreaterEqual(len(spans), 5)
            for row in spans:
                self.assertEqual(row["model"], "local-hash-256")
                arr = json.loads(row["vec"])
                self.assertEqual(len(arr), 256)
            q_rows = conn.execute(
                "select doc_type, course_name, unit_number, unit_title, topics_json, question_type, marks, exam_year, summary_tag, vec, model "
                "from question_index"
            ).fetchall()
            self.assertGreaterEqual(len(q_rows), 4)
            for qr in q_rows:
                self.assertEqual(qr["model"], "local-hash-256")
                self.assertEqual(len(json.loads(qr["vec"])), 256)
                self.assertIn(qr["doc_type"], ("practice_question", "pyq"))
                self.assertTrue(qr["summary_tag"])

    def test_casual_intent_triggers_zero_rag_and_zero_citations(self):
        self.upload_academic_corpus()
        with (
            patch.object(service, "search", side_effect=AssertionError("search must not run on CASUAL")),
            patch.object(rag_engine, "hybrid_retrieve", side_effect=AssertionError("hybrid_retrieve must not run on CASUAL")),
        ):
            res_hi = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "hi"}).json
            self.assertEqual(res_hi["intent"], "CASUAL")
            self.assertEqual(res_hi["candidates"], [])
            self.assertEqual(res_hi["cited_ids"], [])
            self.assertEqual(res_hi["refs"], "[]")

            res_code_off = self.client.post(
                "/api/w/1/chat",
                headers=self.headers,
                json={"question": "write a hello world in python"},
            ).json
            self.assertEqual(res_code_off["intent"], "CASUAL")
            self.assertEqual(res_code_off["candidates"], [])
            self.assertEqual(res_code_off["cited_ids"], [])
            self.assertIn("Hello, world", res_code_off["answer"])

            # Also verify CASUAL with live/mocked OpenRouter does zero retrieval and zero citations
            with (
                patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "sk-or-test123456"}),
                patch.object(
                    chat_provider,
                    "urlopen",
                    return_value=io.BytesIO(
                        json.dumps({"model": "openrouter/free", "choices": [{"message": {"content": "```python\nprint('Hello, world!')\n```"}}]}).encode()
                    ),
                ),
            ):
                res_code_llm = self.client.post(
                    "/api/w/1/chat",
                    headers=self.headers,
                    json={"question": "write a hello world in python"},
                ).json
                self.assertEqual(res_code_llm["intent"], "CASUAL")
                self.assertEqual(res_code_llm["candidates"], [])
                self.assertEqual(res_code_llm["cited_ids"], [])
                self.assertIn("print", res_code_llm["answer"])

    def test_openrouter_llm_intent_router_and_turn_reevaluation(self):
        manifest = [{"name": "Unit1_Slides.md", "doc_type": "unit_ppt", "topics": ["relational algebra"]}]
        rf_err = HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error":{"message":"Provider does not support response_format"}}'),
        )
        with (
            patch.dict(os.environ, {"FOLIO_USE_LLM_ROUTER": "1", "OPENROUTER_API_KEY": "sk-or-test123456"}),
            patch.object(
                rag_engine,
                "urlopen",
                side_effect=[
                    rf_err,
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": '```json\n{"intent":"CASUAL","reason":"general_chat"}\n```'}}]}).encode()),
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"intent":"GRAPH_QUERY","reason":"coverage"}'}}]}).encode()),
                ],
            ) as mock_router,
        ):
            r1 = rag_engine.classify_intent("tell me something fun", manifest, {})
            r2 = rag_engine.classify_intent("which units lack practice?", manifest, {})
            self.assertEqual(r1["intent"], "CASUAL")
            self.assertEqual(r1["method"], "openrouter")
            self.assertEqual(r2["intent"], "GRAPH_QUERY")
            self.assertIn("response_format", json.loads(mock_router.call_args_list[0].args[0].data))
            self.assertNotIn("response_format", json.loads(mock_router.call_args_list[1].args[0].data))

        # Turn-by-turn re-evaluation inside a single conversation
        self.upload_academic_corpus()
        conv = self.client.post("/api/w/1/conversations", headers=self.headers, json={"title": "Mixed"}).json
        cid = conv["id"]
        t1 = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "hi", "conversation_id": cid}).json
        t2 = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "write a hello world in python", "conversation_id": cid}).json
        t3 = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "Which units have PYQs but no practice questions?", "conversation_id": cid}).json
        t4 = self.client.post("/api/w/1/chat", headers=self.headers, json={"question": "Solve the Unit 1 PYQ using my notes", "conversation_id": cid}).json
        self.assertEqual([t1["intent"], t2["intent"], t3["intent"], t4["intent"]], ["CASUAL", "CASUAL", "GRAPH_QUERY", "RAG_STUDY"])

    def test_graph_query_and_rag_study_hybrid_graph_augmentation(self):
        self.upload_academic_corpus()

        # GRAPH_QUERY: Units with PYQs but no practice questions -> Unit 2 and Unit 3
        gq = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "Which units have PYQs but no practice questions?"},
        ).json
        self.assertEqual(gq["intent"], "GRAPH_QUERY")
        self.assertIn("Unit 2", gq["answer"])
        self.assertIn("Unit 3", gq["answer"])
        self.assertNotIn("Unit 1 (", gq["answer"])
        self.assertTrue(gq.get("graph_rows"))

        # Unit 3 inventory GRAPH_QUERY
        gq_u3 = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "List all Unit 3 PYQs"},
        ).json
        self.assertEqual(gq_u3["intent"], "GRAPH_QUERY")
        self.assertIn("Two-Phase Locking", gq_u3["answer"])

        # RAG_STUDY: Solving Unit 1 PYQ pulls BOTH PYQ and connected Unit 1 PPT/Practice via graph augmentation
        rs = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "Solve the Unit 1 PYQ using my notes"},
        ).json
        self.assertEqual(rs["intent"], "RAG_STUDY")
        cand_names = {c["name"] for c in rs["candidates"]}
        self.assertIn("PYQ_2025.md", cand_names)
        self.assertIn("Unit1_Slides.md", cand_names)
        # Verify enriched citation metadata fields
        for c in rs["candidates"]:
            for key in ("id", "s", "name", "loc", "doc_type", "unit_number", "unit_title", "topics", "summary_tag", "page_num", "superseded"):
                self.assertIn(key, c)

        # Scoped RAG_STUDY to Unit 2 stays within Unit 2 sources/nodes
        scoped = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={
                "question": "Explain the key concepts and PYQ here",
                "scope": {"unit_number": 2, "label": "Unit 2: Normalization"},
            },
        ).json
        self.assertEqual(scoped["intent"], "RAG_STUDY")
        self.assertEqual(scoped["scope"], {"unit_number": 2, "label": "Unit 2: Normalization"})
        scoped_names = {c["name"] for c in scoped["candidates"]}
        self.assertTrue({"Unit2_Notes.md", "PYQ_2025.md"} & scoped_names)
        self.assertNotIn("Unit1_Slides.md", scoped_names)
        self.assertNotIn("Unit1_Practice.md", scoped_names)

        # Verify source stages & dual artifacts endpoint & graph/relink
        sources = self.client.get("/api/w/1/sources").json
        self.assertTrue(all(s["stage"] == "Graph Updated" for s in sources))
        pyq_src = next(s for s in sources if s["name"] == "PYQ_2025.md")
        arts = self.client.get(f"/api/w/1/source/{pyq_src['id']}/artifacts").json
        self.assertIn("PYQ_2025.md", arts["md_content"])
        self.assertIsInstance(arts["json_data"], dict)
        self.assertEqual(arts["doc_type"], "pyq")
        relink = self.client.post("/api/w/1/graph/relink", headers=self.headers).json
        self.assertTrue(relink["ok"])

    def test_chat_provider_openrouter_models_and_streaming(self):
        # Paid model blocked unless FOLIO_ALLOW_PAID_MODELS=1
        with patch.dict(
            os.environ,
            {
                "ATLAS_CHAT_PROVIDER": "openrouter",
                "ATLAS_CHAT_MODEL": "paid/model",
                "OPENROUTER_API_KEY": "sk-or-test123",
            },
        ):
            with patch.object(chat_provider, "urlopen") as mock_open:
                self.assertFalse(chat_provider.check()["ready"])
                mock_open.assert_not_called()

        # OPENROUTER_CHAT_MODEL + FOLIO_ALLOW_PAID_MODELS=1 works cleanly
        with (
            patch.dict(
                os.environ,
                {
                    "ATLAS_CHAT_PROVIDER": "openrouter",
                    "OPENROUTER_CHAT_MODEL": "openai/gpt-4o-mini",
                    "FOLIO_ALLOW_PAID_MODELS": "1",
                    "OPENROUTER_API_KEY": "sk-or-test123",
                },
            ),
            patch.object(
                chat_provider,
                "urlopen",
                return_value=io.BytesIO(
                    (
                        'data: {"model":"openai/gpt-4o-mini","choices":[{"delta":{"content":"<think>ignore"}}]}\n\n'
                        'data: {"choices":[{"delta":{"content":" me</think>Hello"}}]}\n\n'
                        'data: {"choices":[{"delta":{"content":" world!"}}]}\n\n'
                        "data: [DONE]\n\n"
                    ).encode()
                ),
            ) as mock_stream,
        ):
            self.assertEqual(chat_provider.configuration(), ("openrouter", "openai/gpt-4o-mini"))
            deltas = list(chat_provider.stream_generate([{"role": "user", "content": "hi"}]))
            self.assertEqual("".join(deltas), "Hello world!")
            self.assertEqual(chat_provider.resolved_model(), "openai/gpt-4o-mini")
            req_body = json.loads(mock_stream.call_args.args[0].data)
            self.assertTrue(req_body["stream"])
            self.assertEqual(req_body["model"], "openai/gpt-4o-mini")

        # Graceful fallback when chat_provider.generate is mocked
        with patch.object(chat_provider, "generate", return_value="Mocked fallback"):
            self.assertEqual(list(chat_provider.stream_generate([{"role": "user", "content": "test"}])), ["Mocked fallback"])

    def test_streaming_sse_endpoint_and_multi_conversation_memory(self):
        self.upload_academic_corpus()

        c1 = self.client.post("/api/w/1/conversations", headers=self.headers, json={"title": "Thread One"}).json["id"]
        c2 = self.client.post("/api/w/1/conversations", headers=self.headers, json={"title": "Thread Two"}).json["id"]

        # Stream CASUAL turn into Thread One (zero RAG, zero citations)
        sse_casual = self.client.post(
            "/api/w/1/chat/stream",
            headers=self.headers,
            json={"question": "write a hello world in python", "conversation_id": c1},
        )
        self.assertEqual(sse_casual.status_code, 200)
        self.assertIn("text/event-stream", sse_casual.mimetype)
        ev_casual = _parse_sse(sse_casual.data)
        names_casual = [name for name, _ in ev_casual]
        self.assertEqual(names_casual[0], "meta")
        self.assertIn("delta", names_casual)
        self.assertEqual(names_casual[-1], "done")
        done_casual = ev_casual[-1][1]
        self.assertEqual(done_casual["intent"], "CASUAL")
        self.assertEqual(done_casual["candidates"], [])
        self.assertEqual(done_casual["cited_ids"], [])

        # Stream RAG_STUDY turn with mocked OpenRouter SSE into Thread Two
        sse_body = (
            'data: {"model":"google/gemini-2.5-flash","choices":[{"delta":{"content":"Relational algebra "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"uses selection and SQL joins [1, 2]."}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        with (
            patch.dict(
                os.environ,
                {
                    "ATLAS_CHAT_PROVIDER": "openrouter",
                    "OPENROUTER_CHAT_MODEL": "google/gemini-2.5-flash",
                    "FOLIO_ALLOW_PAID_MODELS": "1",
                    "OPENROUTER_API_KEY": "sk-or-test123",
                },
            ),
            patch.object(chat_provider, "urlopen", return_value=io.BytesIO(sse_body)),
        ):
            sse_rag = self.client.post(
                "/api/w/1/chat/stream",
                headers=self.headers,
                json={"question": "Solve the Unit 1 PYQ using my notes", "conversation_id": c2},
            )
            self.assertEqual(sse_rag.status_code, 200)
            ev_rag = _parse_sse(sse_rag.data)
            meta_rag = next(d for n, d in ev_rag if n == "meta")
            deltas = "".join(d["text"] for n, d in ev_rag if n == "delta")
            done_rag = next(d for n, d in ev_rag if n == "done")
            self.assertEqual(meta_rag["intent"], "RAG_STUDY")
            self.assertEqual(deltas, "Relational algebra uses selection and SQL joins [1, 2].")
            self.assertEqual(done_rag["resolved_model"], "google/gemini-2.5-flash")
            self.assertEqual(done_rag["cited_ids"], [1, 2])
            self.assertEqual(done_rag["conversation_id"], c2)

        # Multi-conversation isolation & reload
        h1 = self.client.get(f"/api/w/1/chat?conversation_id={c1}").json
        h2 = self.client.get(f"/api/w/1/chat?conversation_id={c2}").json
        self.assertEqual(len(h1), 1)
        self.assertEqual(len(h2), 1)
        self.assertEqual(h1[0]["intent"], "CASUAL")
        self.assertEqual(h2[0]["intent"], "RAG_STUDY")

        convs = self.client.get("/api/w/1/conversations").json
        self.assertEqual(len(convs), 2)
        del_res = self.client.delete(f"/api/w/1/conversations/{c1}", headers=self.headers)
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(len(self.client.get("/api/w/1/conversations").json), 1)
        self.assertEqual(self.client.get(f"/api/w/1/chat?conversation_id={c1}").json, [])

    def test_ollama_ndjson_streaming_and_node_scoping_and_out_of_order_relink(self):
        # Ollama NDJSON streaming + HTTP 400 think-retry
        err_body = io.BytesIO(b'{"error":"model does not support think"}')
        ndjson = (
            '{"model":"llama3.2","message":{"content":"Step 1: "},"done":false}\n'
            '{"model":"llama3.2","message":{"content":"Step 2."},"done":true}\n'
        ).encode()
        with (
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "ollama", "ATLAS_CHAT_MODEL": "llama3.2"}),
            patch.object(
                chat_provider,
                "urlopen",
                side_effect=[HTTPError("http://127.0.0.1:11434/api/chat", 400, "Bad Request", {}, err_body), io.BytesIO(ndjson)],
            ) as mock_ollama,
        ):
            out = "".join(chat_provider.stream_generate([{"role": "user", "content": "hi"}]))
            self.assertEqual(out, "Step 1: Step 2.")
            self.assertEqual(chat_provider.resolved_model(), "llama3.2")
            second_body = json.loads(mock_ollama.call_args_list[1].args[0].data)
            self.assertNotIn("think", second_body)

        # Out-of-order upload: PYQ first -> pending -> Course Handout later -> auto re-linked
        self.upload(
            "PYQ_2025.md",
            "# CS302 Exam 2025\n## Unit 2\nQ1 (15 marks): Check BCNF decomposition.\n",
            category="PYQ",
        )
        g_pending = self.client.get("/api/w/1/graph?details=1").json
        self.assertGreater(g_pending["stats"]["pending_count"], 0)

        self.upload(
            "Course_Handout.md",
            "# CS302 Database Systems\n## Unit 1: SQL\nTopics: SQL\n## Unit 2: Normalization\nTopics: BCNF\n",
            category="Course Handout",
        )
        self.upload(
            "Unit2_Notes.md",
            "# Unit 2: Normalization\nBCNF eliminates redundancy from functional dependencies.\n",
            category="Unit PPT / Notes",
        )
        g_linked = self.client.get("/api/w/1/graph?details=1").json
        self.assertEqual(g_linked["stats"]["pending_count"], 0)
        self.assertEqual(g_linked["stats"]["fallback_units"], [2])

        # Node-ID scoped chat directly from graph node
        unit2_ppt = next(n for n in g_linked["nodes"] if n["node_type"] == "unit_ppt")
        scoped_node = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={
                "question": "Summarize this node",
                "scope": {"node_id": unit2_ppt["node_id"], "label": unit2_ppt["label"]},
            },
        ).json
        self.assertEqual(scoped_node["intent"], "RAG_STUDY")
        self.assertEqual(scoped_node["scope"]["node_id"], unit2_ppt["node_id"])
        self.assertTrue(any(c["name"] == "Unit2_Notes.md" for c in scoped_node["candidates"]))

        # Source deletion cleans dual-storage artifacts on disk & updates graph
        pyq_src = next(s for s in self.client.get("/api/w/1/sources").json if s["name"] == "PYQ_2025.md")
        md_file = Path(pyq_src["md_path"])
        json_file = Path(pyq_src["json_path"])
        self.assertTrue(md_file.is_file() and json_file.is_file())
        self.assertEqual(self.client.delete(f"/api/w/1/source/{pyq_src['id']}", headers=self.headers).status_code, 200)
        self.assertFalse(md_file.exists())
        self.assertFalse(json_file.exists())
        g_after_del = self.client.get("/api/w/1/graph?details=1").json
        self.assertEqual(g_after_del["stats"]["fallback_units"], [])

    def test_free_openrouter_auto_selection_and_workspace_model_override(self):
        # When ATLAS_CHAT_PROVIDER is unset and OPENROUTER_API_KEY is set, auto-select OpenRouter free route
        env_clean = {k: v for k, v in os.environ.items() if k not in ("ATLAS_CHAT_PROVIDER", "ATLAS_CHAT_MODEL", "OPENROUTER_CHAT_MODEL")}
        env_clean["OPENROUTER_API_KEY"] = "sk-or-env1234567890"
        with patch.dict(os.environ, env_clean, clear=True):
            self.assertEqual(chat_provider.configuration(), ("openrouter", "openrouter/free"))
            os.environ["OPENROUTER_CHAT_MODEL"] = "meta-llama/llama-3.3-70b-instruct:free"
            self.assertEqual(chat_provider.configuration(), ("openrouter", "meta-llama/llama-3.3-70b-instruct:free"))

        # PUT /api/w/1/model supports optional free model, rejects non-free without opt-in, isolates workspace_model
        other_w = self.client.post("/api/workspaces", headers=self.headers, json={"name": "Second"}).json["id"]
        bad_put = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"key": "sk-or-testkey12345678", "model": "openai/gpt-4o-mini"},
        )
        self.assertEqual(bad_put.status_code, 400)
        self.assertIn("free OpenRouter model", bad_put.json["error"])

        ok_put = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"key": "sk-or-testkey12345678", "model": "meta-llama/llama-3.3-70b-instruct:free"},
        )
        self.assertEqual(ok_put.status_code, 200)
        self.assertEqual(ok_put.json["model"], "meta-llama/llama-3.3-70b-instruct:free")
        self.assertEqual(self.client.get("/api/w/1/model").json["model"], "meta-llama/llama-3.3-70b-instruct:free")
        self.assertEqual(self.client.get(f"/api/w/{other_w}/model").json["provider"], "off")

        with patch.object(
            chat_provider,
            "urlopen",
            return_value=io.BytesIO(b'{"model":"meta-llama/llama-3.3-70b-instruct:free","choices":[{"message":{"content":"OK"}}]}'),
        ) as mock_check:
            chk = self.client.post("/api/w/1/model/check", headers=self.headers).json
            self.assertTrue(chk["ready"])
            self.assertEqual(json.loads(mock_check.call_args.args[0].data)["model"], "meta-llama/llama-3.3-70b-instruct:free")

        # DELETE restores default and clears workspace_model
        self.assertEqual(self.client.delete("/api/w/1/model", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/api/w/1/model").json["provider"], "off")
        self.assertEqual(self.client.get("/api/w/1/model").json["source"], "default")

    def test_workspace_ollama_switcher_persistence_ollama_api_and_intent_router(self):
        # 1. /api/ollama/models reachable and unreachable
        tags_payload = {
            "models": [
                {"name": "qwen3.5:4b", "size": 2500000000, "details": {"parameter_size": "4.0B"}},
                {"name": "llama3.2:3b", "size": 2000000000, "details": {"parameter_size": "3.2B"}},
            ]
        }
        with patch.object(chat_provider, "urlopen", return_value=io.BytesIO(json.dumps(tags_payload).encode())):
            res = self.client.get("/api/ollama/models")
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.json["reachable"])
            self.assertEqual([m["name"] for m in res.json["models"]], ["qwen3.5:4b", "llama3.2:3b"])
            self.assertEqual(res.json["models"][0]["parameter_size"], "4.0B")

        with patch.object(chat_provider, "urlopen", side_effect=OSError("Connection refused")):
            res_down = self.client.get("/api/ollama/models")
            self.assertEqual(res_down.status_code, 200)
            self.assertFalse(res_down.json["reachable"])
            self.assertEqual(res_down.json["models"], [])
            self.assertTrue(res_down.json["error"])

        # 2. Switch OpenRouter -> Local Ollama (qwen3.5:4b) -> Off -> OpenRouter (reusing session key) -> Reset
        put_or = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"provider": "openrouter", "key": "sk-or-persist1234567", "model": "meta-llama/llama-3.3-70b-instruct:free"},
        )
        self.assertEqual(put_or.status_code, 200)
        m_or = self.client.get("/api/w/1/model").json
        self.assertEqual(m_or["provider"], "openrouter")
        self.assertEqual(m_or["source"], "workspace")
        self.assertTrue(m_or["session_key"])
        self.assertFalse(m_or["has_env_openrouter_key"])

        put_ol = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"provider": "ollama", "model": "qwen3.5:4b"},
        )
        self.assertEqual(put_ol.status_code, 200)
        self.assertEqual(put_ol.json["provider"], "ollama")
        self.assertEqual(put_ol.json["model"], "qwen3.5:4b")

        # Simulate restart by clearing in-memory workspace_keys/workspace_models: DB persists Ollama selection!
        with service.workspace_keys_lock:
            saved_keys = dict(service.workspace_keys)
            service.workspace_keys.clear()
            service.workspace_models.clear()
        m_ol = self.client.get("/api/w/1/model").json
        self.assertEqual(m_ol["provider"], "ollama")
        self.assertEqual(m_ol["model"], "qwen3.5:4b")
        self.assertEqual(m_ol["mode"], "local")
        self.assertEqual(m_ol["source"], "workspace")

        # Restore session_key and verify switching back to OpenRouter works without re-entering key
        with service.workspace_keys_lock:
            service.workspace_keys.update(saved_keys)
        put_back = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"provider": "openrouter", "model": "openrouter/free"},
        )
        self.assertEqual(put_back.status_code, 200)
        self.assertEqual(self.client.get("/api/w/1/model").json["provider"], "openrouter")

        # Switch to Off
        put_off = self.client.put("/api/w/1/model", headers=self.headers, json={"provider": "off"})
        self.assertEqual(put_off.status_code, 200)
        self.assertEqual(self.client.get("/api/w/1/model").json["provider"], "off")
        self.assertEqual(self.client.get("/api/w/1/model").json["source"], "workspace")

        # Delete / Reset restores server default
        self.assertEqual(self.client.delete("/api/w/1/model", headers=self.headers).status_code, 200)
        m_reset = self.client.get("/api/w/1/model").json
        self.assertEqual(m_reset["provider"], "off")
        self.assertEqual(m_reset["source"], "default")
        self.assertFalse(m_reset["session_key"])

        # 3. Ollama LLM intent classification with num_ctx=8192, think=False, and HTTP 400 think retry
        manifest = [{"name": "Unit1.md", "doc_type": "unit_ppt", "topics": ["sql"]}]
        think_err = HTTPError(
            "http://127.0.0.1:11434/api/chat",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error":"think is not supported"}'),
        )
        ok_resp = io.BytesIO(
            json.dumps({"message": {"content": '```json\n{"intent":"GRAPH_QUERY","reason":"unit coverage"}\n```'}}).encode()
        )
        with (
            patch.dict(os.environ, {"FOLIO_USE_LLM_ROUTER": "1"}),
            patch.object(rag_engine, "urlopen", side_effect=[think_err, ok_resp]) as mock_ol_router,
        ):
            res_intent = rag_engine.classify_intent(
                "Which units lack practice?",
                sources_manifest=manifest,
                graph_stats={},
                provider="ollama",
                model="qwen3.5:4b",
            )
            self.assertEqual(res_intent["intent"], "GRAPH_QUERY")
            self.assertEqual(res_intent["method"], "ollama")
            first_req = mock_ol_router.call_args_list[0].args[0]
            first_body = json.loads(first_req.data)
            second_body = json.loads(mock_ol_router.call_args_list[1].args[0].data)
            self.assertEqual(first_req.full_url, "http://127.0.0.1:11434/api/chat")
            self.assertEqual(first_body["model"], "qwen3.5:4b")
            self.assertFalse(first_body["think"])
            self.assertEqual(first_body["options"]["num_ctx"], 8192)
            self.assertNotIn("think", second_body)

    def test_routing_precedence_followup_evidence_and_graph_fallback_status(self):
        self.upload_academic_corpus()
        manifest = [
            {"name": "May_2026_DSA_Paper.pdf", "role": "exam", "doc_type": "pyq", "course_name": "DSA", "topics": ["trees"]},
            {"name": "Unit1_Slides.md", "role": "lecture", "doc_type": "unit_ppt", "course_name": "DSA", "topics": ["relational algebra"]},
        ]

        # Casual regex ("lol") and optional LLM classification must NEVER override explicit paper/question/scope anchors.
        with patch.object(
            rag_engine,
            "_llm_classify_intent",
            return_value={"intent": "CASUAL", "confidence": 0.99, "reason": "mock_casual", "method": "openrouter"},
        ):
            r_doc = rag_engine.classify_intent("lol, explain Q23 from my May 2026 paper", manifest, {}, enable_llm=True)
            self.assertEqual(r_doc["intent"], "RAG_STUDY")
            self.assertEqual(r_doc["method"], "deterministic")

            r_scoped = rag_engine.classify_intent("why?", manifest, {}, scope={"node_id": "unit:dsa:1"}, enable_llm=True)
            self.assertEqual(r_scoped["intent"], "RAG_STUDY")
            self.assertEqual(r_scoped["method"], "deterministic")

        # Pure greeting handled locally, casual chitchat separated from graph and doc queries
        self.assertEqual(rag_engine.classify_intent("hello!", manifest, {}, enable_llm=False)["intent"], "CASUAL")
        self.assertEqual(rag_engine.classify_intent("lol ok", manifest, {}, enable_llm=False)["intent"], "CASUAL")
        self.assertEqual(
            rag_engine.classify_intent("Which units have PYQs but no practice questions?", manifest, {}, enable_llm=False)["intent"],
            "GRAPH_QUERY",
        )

        # Follow-up "explain that again" stays RAG_STUDY and reuses prior cited passage evidence
        conv = self.client.post("/api/w/1/conversations", headers=self.headers, json={"title": "Followup"}).json
        t1 = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "Solve the Unit 1 PYQ using my notes", "conversation_id": conv["id"]},
        ).json
        self.assertEqual(t1["intent"], "RAG_STUDY")
        self.assertTrue(t1["cited_passage_ids"])

        t2 = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "explain that again", "conversation_id": conv["id"]},
        ).json
        self.assertEqual(t2["intent"], "RAG_STUDY")
        self.assertTrue(set(t1["cited_passage_ids"]) & set(t2["cited_passage_ids"]))

        # Graph retrieval exceptions must surface graph_status='fallback_error' instead of silent empty swallow
        import graph_engine as ge
        with patch.object(ge, "get_graph_context_for_rag", side_effect=RuntimeError("simulated graph failure")):
            res_err = self.client.post(
                "/api/w/1/chat",
                headers=self.headers,
                json={"question": "Explain Relational Algebra from Unit 1", "conversation_id": conv["id"]},
            ).json
            self.assertEqual(res_err["graph_status"], "fallback_error")
            self.assertIn("simulated graph failure", res_err["graph_error"])
            self.assertTrue(res_err["candidates"])


if __name__ == "__main__":
    unittest.main()
