"""End-to-end integration tests for Folio's Academic RAG & Obsidian Knowledge Graph pipeline."""
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from PyPDF2 import PageObject, PdfReader, PdfWriter
from PyPDF2.generic import DecodedStreamObject, DictionaryObject, NameObject
import yaml

import app as service
import chat_provider
import rag_engine


def _make_png_bytes(text, size=(900, 180)):
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        font = ImageFont.load_default(size=40)
    draw.text((24, 56), text, font=font, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf_bytes(text):
    img = Image.open(io.BytesIO(_make_png_bytes(text)))
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=100)
    return buf.getvalue()


def _make_text_pdf_bytes(pages_lines):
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
    for lines in pages_lines:
        page = PageObject.create_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): font_dict})
        commands = ["BT", "/F1 12 Tf", "40 740 Td", "16 TL"]
        for idx, line in enumerate(lines):
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({safe}) Tj" if idx == 0 else f"T* ({safe}) Tj")
        commands.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(commands).encode("latin-1", "replace"))
        page[NameObject("/Contents")] = stream
        writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_hybrid_pdf_bytes(native_lines, scanned_text):
    """Build a 2-page PDF: Page 1 native text, Page 2 scanned raster image."""
    native_bytes = _make_text_pdf_bytes([native_lines])
    scanned_bytes = _make_scanned_pdf_bytes(scanned_text)

    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(native_bytes)).pages:
        writer.add_page(page)
    for page in PdfReader(io.BytesIO(scanned_bytes)).pages:
        writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_pptx_with_diagram(slide_texts, diagram_text, speaker_note=""):
    diagram_png = _make_png_bytes(diagram_text, size=(920, 180))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        paragraphs = "".join(
            f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in slide_texts
        )
        z.writestr(
            "ppt/slides/slide1.xml",
            "<p:sld xmlns:p='urn:p' xmlns:a='urn:a' xmlns:r='urn:r'>"
            "<p:cSld><p:spTree>"
            f"<p:sp><p:txBody>{paragraphs}</p:txBody></p:sp>"
            "<p:pic><p:blipFill><a:blip r:embed='rImg1'/></p:blipFill></p:pic>"
            "</p:spTree></p:cSld></p:sld>",
        )
        rels = (
            "<Relationships>"
            "<Relationship Id='rImg1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image' "
            "Target='../media/diagram1.png'/>"
        )
        if speaker_note:
            rels += (
                "<Relationship Id='rNote1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide' "
                "Target='../notesSlides/notesSlide1.xml'/>"
            )
            z.writestr("ppt/notesSlides/notesSlide1.xml", f"<notes><p><t>{speaker_note}</t></p></notes>")
        rels += "</Relationships>"
        z.writestr("ppt/slides/_rels/slide1.xml.rels", rels)
        z.writestr("ppt/media/diagram1.png", diagram_png)
    return buf.getvalue()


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


def _parse_frontmatter(md_text):
    parts = md_text.split("---", 2)
    if len(parts) < 3 or not md_text.startswith("---"):
        return {}
    return yaml.safe_load(parts[1]) or {}


def _check_js_balance(source_text):
    """Verify balanced (), [], {} outside JS string literals, template literals, regexes, and comments."""
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    i = 0
    n = len(source_text)
    in_line_comment = False
    in_block_comment = False
    quote = None
    tpl_brace_stack = []
    prev_sig = ""

    while i < n:
        ch = source_text[i]
        nxt = source_text[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue

        if quote in ("'", '"'):
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
                prev_sig = ch
            i += 1
            continue

        if quote == "`":
            if ch == "\\":
                i += 2
                continue
            if ch == "`":
                quote = None
                prev_sig = "`"
                i += 1
                continue
            if ch == "$" and nxt == "{":
                stack.append("{")
                tpl_brace_stack.append(len(stack))
                quote = None
                prev_sig = "{"
                i += 2
                continue
            i += 1
            continue

        if quote == "/":
            if ch == "\\":
                i += 2
                continue
            if ch == "[":
                i += 1
                while i < n and source_text[i] != "]":
                    i += 2 if source_text[i] == "\\" else 1
                i += 1
                continue
            if ch == "/":
                quote = None
                prev_sig = ")"
            i += 1
            continue

        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "/" and prev_sig in ("", "(", "[", "{", ",", "=", ":", ";", "!", "&", "|", "?", "+", "-", "*", "%", "<", ">", "~", "^"):
            quote = "/"
            i += 1
            continue

        if ch in ("(", "[", "{"):
            stack.append(ch)
            prev_sig = ch
        elif ch in (")", "]", "}"):
            if not stack or stack[-1] != pairs[ch]:
                raise AssertionError(f"Unbalanced JS closing {ch!r} at offset {i}")
            stack.pop()
            if ch == "}" and tpl_brace_stack and len(stack) + 1 == tpl_brace_stack[-1]:
                tpl_brace_stack.pop()
                quote = "`"
            prev_sig = ch
        elif not ch.isspace():
            prev_sig = ch
        i += 1

    if quote is not None:
        raise AssertionError(f"Unterminated JS string/regex/template literal {quote!r}")
    if in_block_comment:
        raise AssertionError("Unterminated JS block comment")
    if stack:
        raise AssertionError(f"Unclosed JS delimiters remaining: {stack!r}")


class _FakeSseResponse:
    def __init__(self, lines):
        self._lines = [line.encode("utf-8") for line in lines]

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class AcademicE2ETests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.folder)
        self.db_path = self.root / "e2e_academic.sqlite"
        self.enterContext(
            patch.multiple(service, DB=self.db_path, EMBED_MODEL="", GRAPH_MODEL="", ranker=None)
        )
        self.enterContext(patch.dict(service.workspace_keys, {}, clear=True))
        self.enterContext(patch.dict(service.resolved_models, {}, clear=True))
        if hasattr(service, "workspace_models"):
            self.enterContext(patch.dict(service.workspace_models, {}, clear=True))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "ATLAS_CHAT_PROVIDER": "off",
                    "FOLIO_OFFLINE_TAGGER": "1",
                    "FOLIO_USE_LITEPARSE": "0",
                },
            )
        )
        service.init()
        self.client = service.app.test_client()
        self.headers = {"X-Workspace-Request": "1"}

    def _upload_and_process(self, filename, content, category=None, workspace=1):
        raw = content.encode("utf-8") if isinstance(content, str) else content
        data = {"files": (io.BytesIO(raw), filename)}
        if category:
            data["category"] = category
        res = self.client.post(f"/api/w/{workspace}/sources", headers=self.headers, data=data)
        self.assertEqual(res.status_code, 202, res.get_data(as_text=True))
        while service.process_one():
            pass
        return res.json

    def _build_corpus_files(self):
        course_handout = (
            "# CS401 Operating Systems - Course Handout\n"
            "## Unit 1: Process Scheduling\n"
            "Topics: Process Scheduling, Round Robin, Shortest Job First, Turnaround Time\n"
            "Covers CPU scheduling algorithms, quantum selection, and Gantt chart evaluation.\n\n"
            "## Unit 2: Deadlocks and Synchronization\n"
            "Topics: Deadlocks, Coffman Conditions, Banker's Algorithm, Resource Allocation\n"
            "Covers mutual exclusion, hold and wait, circular wait, and safe sequence verification.\n\n"
            "## Unit 3: Virtual Memory\n"
            "Topics: Paging, Page Replacement, Thrashing\n"
            "Covers demand paging, LRU replacement, and working set models.\n"
        )
        unit1_pptx = _make_pptx_with_diagram(
            [
                "Unit 1: Process Scheduling",
                "Round Robin Scheduling uses a fixed time quantum q.",
                "Average turnaround time = completion time minus arrival time.",
                "Topics: Process Scheduling, Round Robin, Shortest Job First",
            ],
            diagram_text="GANTT CHART SJF PREEMPTIVE",
            speaker_note="Unit 1 slide emphasizes time quantum trade-offs.",
        )
        unit2_notes_pdf = _make_hybrid_pdf_bytes(
            native_lines=[
                "CS401 Unit 2: Deadlocks and Synchronization",
                "Topics: Deadlocks, Banker's Algorithm, Resource Allocation",
                "Banker's Algorithm checks whether granting a resource request preserves a safe state.",
            ],
            scanned_text="COFFMAN DEADLOCK MUTUAL EXCLUSION",
        )
        unit1_practice = (
            "# Unit 1 Practice Set: Process Scheduling\n"
            "Topics: Process Scheduling, Round Robin, Turnaround Time\n"
            "Q1 (Short Answer, 5 marks): Compute turnaround time and waiting time for Round Robin scheduling with quantum q = 4 ms.\n"
            "Q2 (Numerical, 8 marks): Draw a Gantt chart comparing Shortest Job First and Round Robin scheduling.\n"
        )
        pyq_2025_pdf = _make_text_pdf_bytes(
            [
                [
                    "CS401 End Semester Examination 2025",
                    "Unit 1: Process Scheduling",
                    "Topics: Process Scheduling, Round Robin, Turnaround Time",
                    "Question 1 (10 marks): Explain Round Robin CPU scheduling and compute average turnaround time for time quantum q = 4 ms.",
                ],
                [
                    "CS401 End Semester Examination 2025",
                    "Unit 2: Deadlocks and Synchronization",
                    "Topics: Deadlocks, Banker's Algorithm, Resource Allocation",
                    "Question 2 (12 marks): State the Coffman deadlock conditions and explain how Banker's Algorithm detects unsafe states.",
                ],
            ]
        )
        return {
            "handout": ("Course_Handout.md", course_handout, "Course Handout"),
            "u1_ppt": ("Unit1_Slides.pptx", unit1_pptx, "Unit PPT / Notes"),
            "u2_pdf": ("Unit2_Notes.pdf", unit2_notes_pdf, "Unit PPT / Notes"),
            "u1_practice": ("Unit1_Practice.md", unit1_practice, "Practice Questions"),
            "pyq_2025": ("PYQ_2025.pdf", pyq_2025_pdf, "PYQ"),
        }

    def test_full_academic_pipeline_out_of_order_graph_rag_sse_and_conversations(self):
        corpus = self._build_corpus_files()

        # 1. Out-of-order upload: upload PYQ_2025.pdf BEFORE Course_Handout.md
        self._upload_and_process(*corpus["pyq_2025"])

        g_pending_res = self.client.get("/api/w/1/graph?details=1")
        self.assertEqual(g_pending_res.status_code, 200)
        g_pending = g_pending_res.json
        pending_nodes = [n for n in g_pending["nodes"] if n["node_type"] == "pending_cluster"]
        self.assertEqual(len(pending_nodes), 1)
        self.assertEqual(pending_nodes[0]["label"], "Unassigned / Pending Syllabus")
        self.assertEqual(pending_nodes[0]["color"], "#64748b")
        self.assertGreaterEqual(g_pending["stats"]["pending_count"], 1)
        self.assertTrue(any(e["rel"] == "pending_syllabus" for e in g_pending["edges"]))

        # 2. Upload Course_Handout.md -> automatic syllabus alignment & pending removal
        self._upload_and_process(*corpus["handout"])

        g_relinked_res = self.client.get("/api/w/1/graph?details=1")
        self.assertEqual(g_relinked_res.status_code, 200)
        g_relinked = g_relinked_res.json
        self.assertEqual(g_relinked["stats"]["pending_count"], 0)
        self.assertFalse(any(e["rel"] == "pending_syllabus" for e in g_relinked["edges"]))
        self.assertEqual(g_relinked["stats"]["unit_count"], 3)
        self.assertTrue(g_relinked["stats"]["has_course_handout"])

        # 3. Upload remaining mixed corpus: PPTX (with embedded diagram), hybrid PDF, Practice Set
        self._upload_and_process(*corpus["u1_ppt"])
        self._upload_and_process(*corpus["u2_pdf"])
        self._upload_and_process(*corpus["u1_practice"])

        # Verify all 5 sources reached Ready / Graph Updated and have dual artifacts
        sources_res = self.client.get("/api/w/1/sources")
        self.assertEqual(sources_res.status_code, 200)
        sources = {row["name"]: row for row in sources_res.json}
        self.assertEqual(
            set(sources.keys()),
            {"Course_Handout.md", "Unit1_Slides.pptx", "Unit2_Notes.pdf", "Unit1_Practice.md", "PYQ_2025.pdf"},
        )
        for name, row in sources.items():
            self.assertEqual(row["status"], "Ready", f"{name} status={row['status']}")
            self.assertEqual(row["stage"], "Graph Updated", f"{name} stage={row['stage']}")
            self.assertTrue(row["md_path"], f"{name} missing md_path")
            self.assertTrue(row["json_path"], f"{name} missing json_path")
            self.assertTrue(Path(row["md_path"]).is_file(), f"{name} md file missing on disk")
            self.assertTrue(Path(row["json_path"]).is_file(), f"{name} json file missing on disk")
            self.assertEqual(
                Path(row["md_path"]).resolve().parent,
                (self.root / "processed" / "w_1").resolve(),
            )

            art_res = self.client.get(f"/api/w/1/source/{row['id']}/artifacts")
            self.assertEqual(art_res.status_code, 200)
            art = art_res.json
            fm = _parse_frontmatter(art["md_content"])
            self.assertEqual(fm.get("source_name"), name)
            self.assertEqual(fm.get("workspace_id"), 1)
            self.assertIsInstance(art["json_data"], dict)
            self.assertTrue(art["json_data"].get("chunks"))

        # Verify local OCR captured diagram text in Unit1_Slides.pptx and scanned page in Unit2_Notes.pdf
        u1_art = self.client.get(f"/api/w/1/source/{sources['Unit1_Slides.pptx']['id']}/artifacts").json
        u2_art = self.client.get(f"/api/w/1/source/{sources['Unit2_Notes.pdf']['id']}/artifacts").json
        pyq_art = self.client.get(f"/api/w/1/source/{sources['PYQ_2025.pdf']['id']}/artifacts").json
        if os.name == "nt":
            self.assertIn("GANTT", u1_art["md_content"].upper())
            self.assertIn("COFFMAN", u2_art["md_content"].upper())
        self.assertGreaterEqual(sources["Unit2_Notes.pdf"]["coverage"].get("ocr_pages", 0), 1)
        pyq_units = {q.get("unit_number") for q in (pyq_art["json_data"].get("questions") or [])}
        self.assertEqual(pyq_units, {1, 2})

        # 4. Verify Knowledge Graph structure: center, Standard Path (Unit 1), Fallback Path (Unit 2), dashed cross-links
        graph_res = self.client.get("/api/w/1/graph?details=1")
        self.assertEqual(graph_res.status_code, 200)
        graph = graph_res.json
        nodes_by_id = {n["node_id"]: n for n in graph["nodes"]}
        edges = graph["edges"]

        # Verify Study Cards API returns extracted PYQs & Practice Questions with related notes
        study_all = self.client.get("/api/w/1/study-cards")
        self.assertEqual(study_all.status_code, 200)
        study_json = study_all.json
        self.assertTrue(study_json["ok"])
        self.assertGreaterEqual(study_json["counts"]["pyq"], 1)
        self.assertGreaterEqual(study_json["counts"]["practice"], 1)
        self.assertEqual(
            len(study_json["cards"]),
            study_json["counts"]["pyq"] + study_json["counts"]["practice"],
        )
        study_pyq = self.client.get("/api/w/1/study-cards?kind=pyq&unit=1").json
        self.assertTrue(study_pyq["cards"])
        self.assertTrue(all(c["kind"] == "pyq" and c["unit_number"] == 1 for c in study_pyq["cards"]))
        self.assertTrue(any(c.get("related_notes") for c in study_pyq["cards"]))

        centers = [n for n in graph["nodes"] if n["node_type"] == "course_handout"]
        self.assertEqual(len(centers), 1)
        self.assertTrue(centers[0]["is_center"])
        self.assertEqual(centers[0]["color"], "#f59e0b")

        expected_palette = {
            "course_handout": "#f59e0b",
            "unit": "#3b82f6",
            "unit_ppt": "#10b981",
            "practice_set": "#06b6d4",
            "practice_question": "#14b8a6",
            "pyq_paper": "#a855f7",
            "pyq_question": "#ec4899",
        }
        for ntype, expected_color in expected_palette.items():
            matched = [n for n in graph["nodes"] if n["node_type"] == ntype]
            self.assertTrue(matched, f"Expected node_type={ntype} in graph")
            for n in matched:
                self.assertEqual(n["color"], expected_color)

        unit_nodes = {n["unit_number"]: n for n in graph["nodes"] if n["node_type"] == "unit"}
        self.assertEqual(set(unit_nodes.keys()), {1, 2, 3})
        for u_node in unit_nodes.values():
            self.assertTrue(
                any(
                    e["src_id"] == centers[0]["node_id"]
                    and e["dst_id"] == u_node["node_id"]
                    and e["rel"] == "has_unit"
                    for e in edges
                )
            )

        # Unit 1 Standard Path: Unit/PPT -> Practice Set -> Practice Questions -> PYQ Paper -> PYQ Questions
        self.assertIn(1, graph["stats"]["standard_units"])
        self.assertNotIn(1, graph["stats"]["fallback_units"])
        self.assertTrue(any(e["rel"] == "taught_in" and e.get("unit_number") == 1 for e in edges))
        self.assertTrue(any(e["rel"] == "practiced_in" and e.get("unit_number") == 1 for e in edges))
        self.assertTrue(any(e["rel"] == "contains_question" and e.get("unit_number") == 1 for e in edges))
        self.assertTrue(any(e["rel"] == "prepares_for" and e.get("unit_number") == 1 for e in edges))
        self.assertTrue(any(e["rel"] == "contains_pyq" and e.get("unit_number") == 1 for e in edges))

        # Unit 2 Fallback Path: Unit/PPT -> PYQ Paper -> PYQ Questions directly (NO Practice Questions for Unit 2)
        self.assertIn(2, graph["stats"]["fallback_units"])
        self.assertTrue(any(e["rel"] == "taught_in" and e.get("unit_number") == 2 for e in edges))
        self.assertTrue(
            any(
                e["rel"] == "direct_pyq_fallback"
                and e.get("unit_number") == 2
                and e["style"] == "solid"
                and nodes_by_id[e["src_id"]]["node_type"] == "unit_ppt"
                and nodes_by_id[e["dst_id"]]["node_type"] == "pyq_paper"
                for e in edges
            )
        )
        self.assertFalse(any(e["rel"] == "practiced_in" and e.get("unit_number") == 2 for e in edges))
        self.assertTrue(any(e["rel"] == "contains_pyq" and e.get("unit_number") == 2 for e in edges))

        # Dashed shares_topic cross-links
        dashed_cross = [e for e in edges if e["rel"] == "shares_topic" and e["style"] == "dashed"]
        self.assertGreaterEqual(len(dashed_cross), 1)
        self.assertGreaterEqual(graph["stats"]["cross_link_count"], 1)
        self.assertTrue(any(e.get("shared_topics") for e in dashed_cross))

        # Unit filter and manual relink endpoints
        u2_graph = self.client.get("/api/w/1/graph?details=1&unit=2")
        self.assertEqual(u2_graph.status_code, 200)
        self.assertTrue(any(n.get("unit_number") == 2 for n in u2_graph.json["nodes"]))
        relink_res = self.client.post("/api/w/1/graph/relink", headers=self.headers)
        self.assertEqual(relink_res.status_code, 200)
        self.assertTrue(relink_res.json["ok"])

        # 5. Verify 3-way intent routing + SSE stream (/api/w/1/chat/stream)
        # 5a. CASUAL greeting -> 0 retrieval, 0 citations
        with patch.object(rag_engine, "hybrid_retrieve", side_effect=AssertionError("CASUAL must not run RAG")):
            hi_res = self.client.post(
                "/api/w/1/chat/stream",
                headers=self.headers,
                json={"question": "hi"},
            )
            self.assertEqual(hi_res.status_code, 200)
            hi_events = _parse_sse(hi_res.data)
        self.assertEqual([ev for ev, _ in hi_events], ["meta", "delta", "done"])
        hi_done = hi_events[-1][1]
        self.assertEqual(hi_done["intent"], "CASUAL")
        self.assertEqual(hi_done["candidates"], [])
        self.assertEqual(hi_done["cited_ids"], [])
        self.assertEqual(hi_done["cited_passage_ids"], [])
        self.assertEqual(json.loads(hi_done["refs"]), [])

        # 5b. CASUAL general coding prompt -> 0 retrieval, 0 citations
        with patch.object(rag_engine, "hybrid_retrieve", side_effect=AssertionError("General coding must not run RAG")):
            code_res = self.client.post(
                "/api/w/1/chat/stream",
                headers=self.headers,
                json={"question": "write a hello world in python"},
            )
            self.assertEqual(code_res.status_code, 200)
            code_events = _parse_sse(code_res.data)
        self.assertEqual([ev for ev, _ in code_events], ["meta", "delta", "done"])
        code_done = code_events[-1][1]
        self.assertEqual(code_done["intent"], "CASUAL")
        self.assertEqual(code_done["candidates"], [])
        self.assertEqual(code_done["cited_ids"], [])
        self.assertEqual(code_done["cited_passage_ids"], [])
        self.assertIn("Hello, world", code_done["answer"])

        # 5c. GRAPH_QUERY -> identifies Unit 2 as having PYQs without practice questions
        gq_res = self.client.post(
            "/api/w/1/chat/stream",
            headers=self.headers,
            json={"question": "Which units have PYQs but no practice questions?"},
        )
        self.assertEqual(gq_res.status_code, 200)
        gq_events = _parse_sse(gq_res.data)
        gq_done = dict(gq_events)["done"]
        self.assertEqual(gq_done["intent"], "GRAPH_QUERY")
        self.assertIn("Unit 2", gq_done["answer"])
        self.assertTrue(any(r.get("unit_number") == 2 for r in (gq_done.get("graph_rows") or [])))

        # 5d. RAG_STUDY via mocked OpenRouter SSE stream -> Unit 1 PYQ + connected Unit 1 PPT/Practice context
        fake_sse_stream = _FakeSseResponse(
            [
                'data: {"model":"google/gemini-2.0-flash-exp:free","choices":[{"delta":{"content":"Round Robin uses a fixed time quantum [1] "}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"to schedule Unit 1 processes and compute turnaround time [2]."}}]}\n\n',
                "data: [DONE]\n\n",
            ]
        )
        with (
            patch.dict(
                os.environ,
                {
                    "ATLAS_CHAT_PROVIDER": "openrouter",
                    "OPENROUTER_API_KEY": "sk-or-test-e2e-1234567890",
                    "OPENROUTER_CHAT_MODEL": "openrouter/free",
                },
            ),
            patch.object(chat_provider, "urlopen", return_value=fake_sse_stream),
        ):
            rag_res = self.client.post(
                "/api/w/1/chat/stream",
                headers=self.headers,
                json={"question": "Solve the Unit 1 PYQ using my notes"},
            )
            self.assertEqual(rag_res.status_code, 200)
            rag_events = _parse_sse(rag_res.data)
        self.assertIn("meta", [ev for ev, _ in rag_events])
        self.assertGreaterEqual(sum(1 for ev, _ in rag_events if ev == "delta"), 2)
        rag_done = [payload for ev, payload in rag_events if ev == "done"][-1]
        self.assertEqual(rag_done["intent"], "RAG_STUDY")
        self.assertEqual(rag_done["resolved_model"], "google/gemini-2.0-flash-exp:free")
        self.assertEqual(rag_done["cited_ids"], [1, 2])

        cands = rag_done["candidates"]
        self.assertGreaterEqual(len(cands), 2)
        cand_names = {c["name"] for c in cands}
        self.assertIn("PYQ_2025.pdf", cand_names)
        self.assertTrue(cand_names & {"Unit1_Slides.pptx", "Unit1_Practice.md"})
        for c_item in cands:
            for required_key in ("unit_number", "doc_type", "topics", "summary_tag"):
                self.assertIn(required_key, c_item)
            self.assertTrue(c_item["doc_type"])
            self.assertTrue(c_item["summary_tag"])
        self.assertTrue(any(c.get("unit_number") == 1 for c in cands))

        # 6. Conversation threads + Scoped chat (Unit 2)
        conv_create = self.client.post(
            "/api/w/1/conversations",
            headers=self.headers,
            json={"title": "Unit 2 Deadlocks Review"},
        )
        self.assertEqual(conv_create.status_code, 201)
        cid = conv_create.json["id"]

        convs = self.client.get("/api/w/1/conversations")
        self.assertEqual(convs.status_code, 200)
        self.assertTrue(any(row["id"] == cid and row["title"] == "Unit 2 Deadlocks Review" for row in convs.json))

        scoped_res = self.client.post(
            "/api/w/1/chat/stream",
            headers=self.headers,
            json={
                "question": "Explain Banker's Algorithm and Coffman conditions",
                "conversation_id": cid,
                "scope": {"unit_number": 2},
            },
        )
        self.assertEqual(scoped_res.status_code, 200)
        scoped_done = dict(_parse_sse(scoped_res.data))["done"]
        self.assertEqual(scoped_done["conversation_id"], cid)
        self.assertEqual(scoped_done["scope"], {"unit_number": 2})
        self.assertEqual(scoped_done["intent"], "RAG_STUDY")
        scoped_cands = scoped_done["candidates"]
        self.assertTrue(scoped_cands)
        scoped_names = {c["name"] for c in scoped_cands}
        self.assertTrue(scoped_names & {"Unit2_Notes.pdf", "PYQ_2025.pdf"})
        self.assertFalse(scoped_names & {"Unit1_Slides.pptx", "Unit1_Practice.md"})

        # Verify persisted history per conversation
        conv_hist = self.client.get(f"/api/w/1/chat?conversation_id={cid}")
        self.assertEqual(conv_hist.status_code, 200)
        self.assertEqual(len(conv_hist.json), 1)
        self.assertEqual(conv_hist.json[0]["scope"], {"unit_number": 2})

        # Delete conversation thread cleanly
        del_conv = self.client.delete(f"/api/w/1/conversations/{cid}", headers=self.headers)
        self.assertEqual(del_conv.status_code, 200)
        self.assertTrue(del_conv.json["ok"])
        convs_after = self.client.get("/api/w/1/conversations").json
        self.assertFalse(any(row["id"] == cid for row in convs_after))

    def test_endpoints_and_static_asset_integrity(self):
        for route, expected_sub in [
            ("/", "<title>BuddyK-RAG "),
            ("/api/health", None),
            ("/api/workspaces", None),
            ("/api/model/config", None),
            ("/api/w/1/model", None),
            ("/api/w/1/sources", None),
            ("/api/w/1/graph?details=1", None),
            ("/api/w/1/study-cards", None),
            ("/api/w/1/conversations", None),
            ("/api/w/1/chat", None),
            ("/static/icons.js", "FolioIcons"),
            ("/static/app.js", "mountStudyDeck"),
            ("/static/graph.js", "direct_pyq_fallback"),
            ("/static/markdown_math.js", "renderRichAnswer"),
            ("/static/source_reader.js", "browsePassages"),
            ("/static/style.css", ".graph"),
        ]:
            with self.client.get(route) as resp:
                self.assertEqual(resp.status_code, 200, route)
                if route.startswith("/api/"):
                    payload = resp.get_json()
                    self.assertIsNotNone(payload, route)
                    if route == "/api/health":
                        self.assertTrue(payload["ok"])
                else:
                    body_text = resp.get_data(as_text=True)
                    self.assertIn(expected_sub, body_text, route)
                    if route == "/":
                        self.assertIn("icons.js", body_text)
                        self.assertIn('id="theme-toggle"', body_text)
                    elif route == "/static/graph.js":
                        self.assertIn("requestAnimationFrame", body_text)
                    if route.endswith(".js"):
                        _check_js_balance(body_text)
                    elif route.endswith(".css"):
                        self.assertEqual(body_text.count("{"), body_text.count("}"), route)

        env_example = Path(service.__file__).with_name(".env.example")
        self.assertTrue(env_example.is_file())
        env_text = env_example.read_text(encoding="utf-8")
        for var in (
            "OPENROUTER_API_KEY",
            "OPENROUTER_CHAT_MODEL",
            "OPENROUTER_TAGGER_MODEL",
            "OPENROUTER_EMBED_MODEL",
            "FOLIO_ALLOW_PAID_MODELS",
            "FOLIO_USE_LITEPARSE",
            "ATLAS_PORT",
            "ATLAS_DB",
        ):
            self.assertIn(var, env_text)

        # Free-only default enforcement & workspace OpenRouter model selection
        with patch.dict(
            os.environ,
            {
                "ATLAS_CHAT_PROVIDER": "",
                "OPENROUTER_API_KEY": "sk-or-test-1234567890",
                "OPENROUTER_CHAT_MODEL": "",
                "OPENROUTER_EMBED_MODEL": "openai/text-embedding-3-small",
                "FOLIO_ALLOW_PAID_MODELS": "0",
            },
        ):
            with self.client.get("/api/w/1/model") as free_resp:
                self.assertEqual(free_resp.status_code, 200)
                fjson = free_resp.get_json()
                self.assertEqual(fjson["provider"], "openrouter")
                self.assertEqual(fjson["model"], "openrouter/free")
                self.assertFalse(fjson["allow_paid"])
                self.assertEqual(fjson["embed_model"], "local-hash-256")

        bad_put = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"key": "sk-or-test-1234567890", "model": "openai/gpt-4o-mini"},
        )
        self.assertEqual(bad_put.status_code, 400)

        good_put = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"key": "sk-or-test-1234567890", "model": "meta-llama/llama-3.3-70b-instruct:free"},
        )
        self.assertEqual(good_put.status_code, 200)
        with self.client.get("/api/w/1/model") as ws_resp:
            self.assertEqual(ws_resp.status_code, 200)
            self.assertEqual(ws_resp.json["model"], "meta-llama/llama-3.3-70b-instruct:free")
            self.assertTrue(ws_resp.json["session_key"])
        del_put = self.client.delete("/api/w/1/model", headers=self.headers)
        self.assertEqual(del_put.status_code, 200)

        with patch.dict(
            os.environ,
            {
                "ATLAS_CHAT_PROVIDER": "openrouter",
                "OPENROUTER_API_KEY": "sk-or-test-1234567890",
                "OPENROUTER_CHAT_MODEL": "openai/gpt-4o-mini",
                "FOLIO_ALLOW_PAID_MODELS": "1",
            },
        ):
            with self.client.get("/api/w/1/model") as model_resp:
                self.assertEqual(model_resp.status_code, 200)
                mjson = model_resp.get_json()
                self.assertEqual(mjson["provider"], "openrouter")
                self.assertEqual(mjson["model"], "openai/gpt-4o-mini")
                self.assertTrue(mjson["allow_paid"])

    def test_workspace_local_ollama_switcher_and_models_probe(self):
        # 1. /api/ollama/models probes local Ollama /api/tags and degrades cleanly when offline
        fake_tags = io.BytesIO(
            json.dumps(
                {
                    "models": [
                        {"name": "qwen3.5:4b", "size": 2800000000, "details": {"parameter_size": "4B"}},
                        {"name": "llama3.2:3b", "size": 2000000000, "details": {"parameter_size": "3B"}},
                    ]
                }
            ).encode("utf-8")
        )
        with patch.object(chat_provider, "urlopen", return_value=fake_tags):
            with self.client.get("/api/ollama/models") as probe_ok:
                self.assertEqual(probe_ok.status_code, 200)
                pdata = probe_ok.get_json()
                self.assertTrue(pdata["reachable"])
                self.assertEqual([m["name"] for m in pdata["models"]], ["qwen3.5:4b", "llama3.2:3b"])

        with patch.object(chat_provider, "urlopen", side_effect=OSError("Connection refused")):
            with self.client.get("/api/ollama/models") as probe_down:
                self.assertEqual(probe_down.status_code, 200)
                pdown = probe_down.get_json()
                self.assertFalse(pdown["reachable"])
                self.assertEqual(pdown["models"], [])
                self.assertTrue(pdown["error"])

        # 2. Switch workspace to Local Ollama (qwen3.5:4b) via PUT /api/w/1/model
        put_ollama = self.client.put(
            "/api/w/1/model",
            headers=self.headers,
            json={"provider": "ollama", "model": "qwen3.5:4b"},
        )
        self.assertEqual(put_ollama.status_code, 200)
        with self.client.get("/api/w/1/model") as st_ollama:
            self.assertEqual(st_ollama.status_code, 200)
            oj = st_ollama.get_json()
            self.assertEqual(oj["provider"], "ollama")
            self.assertEqual(oj["model"], "qwen3.5:4b")
            self.assertEqual(oj["mode"], "local")
            self.assertEqual(oj["source"], "workspace")

        # Stream a CASUAL turn through the selected Local Ollama provider
        ndjson_stream = _FakeSseResponse(
            [
                '{"model":"qwen3.5:4b","message":{"content":"print(\\"Hello\\")"},"done":true}\n',
            ]
        )
        with patch.object(chat_provider, "urlopen", return_value=ndjson_stream):
            sse_res = self.client.post(
                "/api/w/1/chat/stream",
                headers=self.headers,
                json={"question": "write a hello world in python"},
            )
            self.assertEqual(sse_res.status_code, 200)
            events = _parse_sse(sse_res.data)
            done = dict(events)["done"]
            self.assertEqual(done["intent"], "CASUAL")
            self.assertEqual(done["resolved_model"], "qwen3.5:4b")
            self.assertIn("Hello", done["answer"])

        # 3. Switch to AI Off, then reset back to server default
        put_off = self.client.put("/api/w/1/model", headers=self.headers, json={"provider": "off"})
        self.assertEqual(put_off.status_code, 200)
        with self.client.get("/api/w/1/model") as st_off:
            self.assertEqual(st_off.get_json()["provider"], "off")
            self.assertEqual(st_off.get_json()["mode"], "off")
            self.assertEqual(st_off.get_json()["source"], "workspace")

        reset_res = self.client.delete("/api/w/1/model", headers=self.headers)
        self.assertEqual(reset_res.status_code, 200)
        with self.client.get("/api/w/1/model") as st_reset:
            self.assertEqual(st_reset.get_json()["source"], "default")

    def test_dynamic_retrieval_gate_cpu_triples_and_neighbor_depth(self):
        import graph_engine

        # 1. CPU semantic triple extractor on unstructured business prose
        triples = graph_engine.extract_cpu_semantic_triples(
            "Pump P7 is supplied by Northline Supply.\nBearing B-17 belongs to Pump P7.\nOwner: Reliability Team"
        )
        rels = {(a, r, b) for a, r, b in triples}
        self.assertTrue(any(r == "supplied_by" and "Northline Supply" in b for _, r, b in rels))
        self.assertTrue(any(r == "belongs_to" and "Pump P7" in b for _, r, b in rels))
        self.assertTrue(any(r == "owner" and "Reliability Team" in b for _, r, b in rels))

        # 2. Upload business doc and verify dynamic retrieval gate skips non-corpus queries without hardcoding
        self._upload_and_process(
            "ops_notes.md",
            "Pump P7 is supplied by Northline Supply.\nBearing B-17 belongs to Pump P7.",
        )

        for non_corpus_q in ("i am feeling dull", "what model are we using", "hey"):
            chat_res = self.client.post(
                "/api/w/1/chat",
                headers=self.headers,
                json={"question": non_corpus_q},
            ).get_json()
            self.assertEqual(chat_res["intent"], "CASUAL", non_corpus_q)
            refs_val = json.loads(chat_res["refs"]) if isinstance(chat_res["refs"], str) else chat_res["refs"]
            self.assertEqual(refs_val, [], non_corpus_q)

        # 3. Corpus-relevant query triggers RAG + graph target node & connected neighbors
        rag_res = self.client.post(
            "/api/w/1/chat",
            headers=self.headers,
            json={"question": "Who supplies Pump P7?"},
        ).get_json()
        self.assertEqual(rag_res["intent"], "RAG_STUDY")
        rag_refs = json.loads(rag_res["refs"]) if isinstance(rag_res["refs"], str) else rag_res["refs"]
        self.assertTrue(rag_refs)

        import rag_engine
        with service.db() as conn:
            hyb = rag_engine.hybrid_retrieve(conn, 1, "Who supplies Pump P7?", approved_only=0)
        self.assertTrue(hyb.get("graph_context"))
        all_paths = [p for item in hyb["graph_context"] for p in (item.get("neighbor_paths") or [])]
        self.assertTrue(any("Pump P7" in p for p in all_paths), all_paths)


if __name__ == "__main__":
    unittest.main()
