import io
import json
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from PyPDF2 import PageObject, PdfWriter
from PyPDF2.generic import DictionaryObject, NameObject
import yaml

import ai_tagger
import dual_storage
import ingest


def _make_png_bytes(text, size=(900, 180)):
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        font = ImageFont.load_default(size=40)
    draw.text((20, 50), text, font=font, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf_bytes(text):
    img = Image.open(io.BytesIO(_make_png_bytes(text)))
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=100)
    return buf.getvalue()


def _make_blank_pdf_bytes(num_pages=1):
    writer = PdfWriter()
    for _ in range(num_pages):
        page = PageObject.create_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject()
        writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class PipelineIngestTests(unittest.TestCase):
    def test_parse_document_markdown_direct_without_ocr(self):
        md = (
            "# CS301 Computer Networks\n"
            "## Unit 1: Link Layer\n"
            "Framing, CRC, and Sliding Window ARQ.\n"
            "### Subtopic: Efficiency\n"
            "Stop-and-wait utilization.\n"
        ).encode("utf-8")
        warnings = []
        with patch.object(ingest, "ocr", side_effect=AssertionError("OCR must not run on markdown")):
            parsed = ingest.parse_document("Course_Notes.md", md, warnings)

        self.assertEqual(parsed["name"], "Course_Notes.md")
        self.assertEqual(parsed["parser_used"], "markdown-native")
        self.assertIn("# CS301 Computer Networks", parsed["raw_markdown"])
        self.assertTrue(any("Unit 1: Link Layer" in u["loc"] for u in parsed["units"]))
        self.assertTrue(all(u["method"] == "markdown-native" and u["page_num"] is None for u in parsed["units"]))
        self.assertTrue(parsed["coverage"]["complete"])
        self.assertEqual(warnings, [])

    def test_liteparse_ocria_nano_routing_variants_and_fallback(self):
        captured_init = []
        captured_parse = []

        class VariantLiteParse:
            def __init__(self, ocr_backend="tesseract", ocr_enabled=False, output_format="text"):
                captured_init.append((ocr_backend, ocr_enabled, output_format))

            def parse(self, path):
                captured_parse.append(path)
                page1 = types.SimpleNamespace(page_num=1, markdown="# Unit 1\nOCRia parsed page one")
                page2 = types.SimpleNamespace(
                    page_num=2,
                    text="",
                    text_items=[types.SimpleNamespace(text="Q1. Explain TCP slow start.")],
                )
                return types.SimpleNamespace(pages=[page1, page2], markdown="# Unit 1\nOCRia parsed page one\n\nQ1. Explain TCP slow start.")

        fake_mod = types.ModuleType("liteparse")
        fake_mod.LiteParse = VariantLiteParse
        fake_mod.models = types.SimpleNamespace(is_downloaded=lambda m: m == "ocria-nano")

        pdf_bytes = _make_blank_pdf_bytes(1)
        warnings = []
        with patch.dict(sys.modules, {"liteparse": fake_mod}):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FOLIO_USE_LITEPARSE", None)
                res = ingest.parse_document("Unit1_Scan.pdf", pdf_bytes, warnings)

        self.assertEqual(res["parser_used"], "liteparse-ocria-nano")
        self.assertEqual(captured_init[0], ("ocria-nano", True, "markdown"))
        self.assertTrue(captured_parse[0].endswith(".pdf"))
        self.assertEqual(len(res["units"]), 2)
        self.assertEqual(res["units"][0]["loc"], "Page 1")
        self.assertEqual(res["units"][0]["page_num"], 1)
        self.assertEqual(res["units"][0]["method"], "liteparse-ocria-nano")
        self.assertIn("TCP slow start", res["units"][1]["body"])
        self.assertEqual(res["coverage"]["ocr_pages"], 2)

        # Also route .jpg/.png/.webp through LiteParse when available, and adapt minimal constructor signatures.
        class MinimalSignatureLiteParse:
            def __init__(self, ocr_backend):
                self.backend = ocr_backend

            def parse(self, path):
                return {"pages": [{"page_num": 1, "text": f"Image diagram {self.backend}"}]}

        minimal_mod = types.ModuleType("liteparse")
        minimal_mod.LiteParse = MinimalSignatureLiteParse
        img_bytes = _make_png_bytes("Diagram")
        with patch.dict(sys.modules, {"liteparse": minimal_mod}):
            for fname in ("diag.jpg", "diag.jpeg", "diag.png", "diag.webp"):
                out = ingest.parse_document(fname, img_bytes, [])
                self.assertEqual(out["parser_used"], "liteparse-ocria-nano")
                self.assertEqual(out["units"][0]["loc"], "Image 1")
                self.assertIn("ocria-nano", out["units"][0]["body"])

        # Respect FOLIO_USE_LITEPARSE=0 -> fall back cleanly to local CPU OCR.
        with patch.dict(sys.modules, {"liteparse": fake_mod}), patch.dict(os.environ, {"FOLIO_USE_LITEPARSE": "0"}), patch.object(ingest, "ocr", return_value="Local Fallback OCR"):
            local_res = ingest.parse_document("scan.png", img_bytes, [])
        self.assertEqual(local_res["parser_used"], "local-ocr")
        self.assertEqual(local_res["units"][0]["body"], "Local Fallback OCR")

        # Missing ocria-nano weights in auto mode -> clean fallback without error.
        no_weights_mod = types.ModuleType("liteparse")
        no_weights_mod.LiteParse = VariantLiteParse
        no_weights_mod.models = types.SimpleNamespace(is_downloaded=lambda m: False)
        with patch.dict(sys.modules, {"liteparse": no_weights_mod}), patch.object(ingest, "ocr", return_value="Local Weights Fallback"):
            fallback_res = ingest.parse_document("scan.png", img_bytes, [])
        self.assertEqual(fallback_res["parser_used"], "local-ocr")
        self.assertEqual(fallback_res["units"][0]["body"], "Local Weights Fallback")

        # LiteParse runtime error -> emits warning and falls back to local pipeline.
        class FailingLiteParse:
            def __init__(self, ocr_backend="ocria-nano", ocr_enabled=True):
                pass

            def parse(self, path):
                raise RuntimeError("ONNX runtime failure")

        failing_mod = types.ModuleType("liteparse")
        failing_mod.LiteParse = FailingLiteParse
        fail_warnings = []
        with patch.dict(sys.modules, {"liteparse": failing_mod}), patch.object(ingest, "ocr", return_value="Recovered OCR"):
            recovered = ingest.parse_document("scan.png", img_bytes, fail_warnings)
        self.assertEqual(recovered["units"][0]["body"], "Recovered OCR")
        self.assertTrue(any("LiteParse OCR fallback" in w for w in fail_warnings))

    def test_pptx_diagram_image_ocr_tables_charts_and_legacy_ppt(self):
        diagram_png = _make_png_bytes("CWND Slow Start Threshold", size=(900, 180))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "ppt/slides/slide1.xml",
                "<p:sld xmlns:p='urn:p' xmlns:a='urn:a' xmlns:r='urn:r' xmlns:c='urn:c'>"
                "<p:cSld><p:spTree>"
                "<p:sp><p:txBody><a:p><a:r><a:t>Unit 3 Transport Layer</a:t></a:r></a:p></p:txBody></p:sp>"
                "<p:pic><p:blipFill><a:blip r:embed='rImg1'/></p:blipFill></p:pic>"
                "<p:graphicFrame><a:tbl><a:tr><a:tc><a:p><a:r><a:t>Protocol</a:t></a:r></a:p></a:tc>"
                "<a:tc><a:p><a:r><a:t>Layer</a:t></a:r></a:p></a:tc></a:tr>"
                "<a:tr><a:tc><a:p><a:r><a:t>TCP</a:t></a:r></a:p></a:tc>"
                "<a:tc><a:p><a:r><a:t>Transport</a:t></a:r></a:p></a:tc></a:tr></a:tbl></p:graphicFrame>"
                "<p:graphicFrame><c:chart r:id='rChart1'/></p:graphicFrame>"
                "</p:spTree></p:cSld></p:sld>",
            )
            z.writestr(
                "ppt/slides/_rels/slide1.xml.rels",
                "<Relationships>"
                "<Relationship Id='rImg1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image' Target='../media/diagram1.png'/>"
                "<Relationship Id='rChart1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart' Target='../charts/chart1.xml'/>"
                "<Relationship Id='rNote1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide' Target='../notesSlides/notesSlide1.xml'/>"
                "</Relationships>",
            )
            z.writestr("ppt/media/diagram1.png", diagram_png)
            z.writestr("ppt/charts/chart1.xml", "<c:chartSpace xmlns:c='urn:c' xmlns:a='urn:a'><a:t>Throughput</a:t><c:v>95</c:v></c:chartSpace>")
            z.writestr("ppt/notesSlides/notesSlide1.xml", "<notes><p><t>Focus on congestion avoidance phase.</t></p></notes>")

        with patch.dict(os.environ, {"FOLIO_USE_LITEPARSE": "0"}), patch.object(ingest, "ocr", return_value="CWND Slow Start Threshold") as mock_ocr:
            parsed = ingest.parse_document("Unit3_Slides.pptx", buf.getvalue(), [])
        self.assertEqual(mock_ocr.call_count, 1)
        self.assertEqual(parsed["parser_used"], "pptx-local+ocr")
        slide_body = parsed["units"][0]["body"]
        self.assertIn("Unit 3 Transport Layer", slide_body)
        self.assertIn("TCP · Transport", slide_body)
        self.assertIn("Throughput · 95", slide_body)
        self.assertIn("CWND Slow Start Threshold", slide_body)
        self.assertIn("Speaker notes:\nFocus on congestion avoidance phase.", slide_body)

        # Legacy binary .ppt fallback emits diagnostic and extracts TextCharsAtom text.
        text_bytes = "Unit 1 Legacy Slide Title\rNetwork Protocols".encode("utf-16-le")
        ppt_payload = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16 + struct.pack("<HHI", 0x0000, 0x0FA0, len(text_bytes)) + text_bytes
        ppt_warnings = []
        with patch.object(ingest.shutil, "which", return_value=None):
            ppt_parsed = ingest.parse_document("Legacy_Lecture.ppt", ppt_payload, ppt_warnings)
        self.assertEqual(ppt_parsed["parser_used"], "ppt-fallback")
        self.assertIn("Unit 1 Legacy Slide Title", ppt_parsed["units"][0]["body"])
        self.assertTrue(any("LibreOffice" in w for w in ppt_warnings))

        # Real Windows OCR on embedded PPTX diagram PNG (when running on Windows).
        if os.name == "nt":
            real_parsed = ingest.parse_document("Unit3_RealOCR.pptx", buf.getvalue(), [])
            self.assertIn("CWND", real_parsed["units"][0]["body"].upper())

        # Mocked soffice conversion path when slide has a chart/vector diagram without raster media.
        chart_only_buf = io.BytesIO()
        with zipfile.ZipFile(chart_only_buf, "w") as z:
            z.writestr(
                "ppt/slides/slide1.xml",
                "<p:sld xmlns:p='urn:p' xmlns:c='urn:c' xmlns:a='urn:a'>"
                "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Architecture Slide</a:t></a:r></a:p></p:txBody></p:sp>"
                "<p:graphicFrame><c:chart/></p:graphicFrame></p:spTree></p:cSld></p:sld>",
            )
        rendered_pdf = _make_scanned_pdf_bytes("Rendered Chart Label 808")

        def fake_soffice_run(cmd, capture_output=True, timeout=120):
            outdir = Path(cmd[cmd.index("--outdir") + 1])
            (outdir / "presentation.pdf").write_bytes(rendered_pdf)
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with (
            patch.object(ingest.shutil, "which", side_effect=lambda tool: "soffice" if tool == "soffice" else None),
            patch.object(ingest.subprocess, "run", side_effect=fake_soffice_run),
            patch.object(ingest, "ocr", return_value="Rendered Chart Label 808"),
        ):
            soffice_parsed = ingest.parse_document("Chart_Deck.pptx", chart_only_buf.getvalue(), [])
        self.assertIn("Rendered Chart Label 808", soffice_parsed["units"][0]["body"])
        self.assertEqual(soffice_parsed["units"][0]["method"], "pptx-soffice-ocr")

    def test_pdfplumber_secondary_fallback_when_pypdf2_returns_empty(self):
        pdf_bytes = _make_blank_pdf_bytes(1)
        fake_page = types.SimpleNamespace(
            extract_text=lambda: "Plumber Extracted Course Header",
            extract_tables=lambda: [[["Topic", "Unit"], ["Deadlocks", "Unit 1"]]],
        )
        fake_plumber_doc = types.SimpleNamespace(pages=[fake_page], close=lambda: None)
        fake_plumber_mod = types.SimpleNamespace(open=lambda bio: fake_plumber_doc)
        with (
            patch.object(ingest, "pdfplumber", fake_plumber_mod),
            patch.object(ingest, "_page_needs_ocr", return_value=False),
        ):
            parsed = ingest.parse_document("Course_Table.pdf", pdf_bytes, [])
        self.assertEqual(parsed["parser_used"], "pdfplumber-native")
        self.assertIn("Plumber Extracted Course Header", parsed["units"][0]["body"])
        self.assertIn("Deadlocks · Unit 1", parsed["units"][0]["body"])

    def test_openrouter_structured_json_enrichment_and_retry(self):
        parsed = ingest.parse_document(
            "PYQ_2025.md",
            b"# End Sem 2025\nQ1. Derive Stop-and-Wait ARQ efficiency. [10 Marks]\n",
            [],
        )
        syllabus = [
            {"unit_number": 1, "unit_title": "Data Link Layer", "topics": ["stop-and-wait arq", "crc", "framing"]},
        ]

        valid_payload = {
            "doc_type": "pyq",
            "course_name": "CS301 Computer Networks",
            "exam_year": 2025,
            "unit_number": None,
            "unit_title": "",
            "topics": ["stop-and-wait arq", "efficiency"],
            "summary_tag": "2025 ARQ efficiency derivation",
            "syllabus_units": [],
            "chunks": [
                {
                    "chunk_index": 0,
                    "unit_number": 1,
                    "unit_title": "Data Link Layer",
                    "topics": ["stop-and-wait arq"],
                    "summary_tag": "Unit 1 ARQ derivation",
                }
            ],
            "questions": [
                {
                    "question_id": "pyq_2025_q1",
                    "question_number": "Q1",
                    "text": "Derive Stop-and-Wait ARQ efficiency. [10 Marks]",
                    "loc": "Part A / Q1",
                    "unit_number": 1,
                    "unit_title": "Data Link Layer",
                    "topics": ["stop-and-wait arq", "efficiency"],
                    "question_type": "derivation",
                    "marks": 10,
                    "exam_year": 2025,
                    "summary_tag": "Stop-and-Wait ARQ efficiency",
                }
            ],
            "entities": [{"name": "stop-and-wait arq", "type": "topic", "unit_number": 1}],
            "relationships": [
                {"subject": "Unit 1", "relation": "tests", "object": "stop-and-wait arq", "loc": "Q1", "quote": "Derive Stop-and-Wait ARQ"}
            ],
        }

        calls = []

        class FakeResp:
            def __init__(self, body_dict):
                self._raw = json.dumps(body_dict).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=60):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, dict(req.header_items()), body))
            if len(calls) == 1:
                # First call returns malformed JSON to exercise schema retry.
                return FakeResp({"model": "openai/gpt-4o-mini", "choices": [{"message": {"content": "{not valid json"}}]})
            return FakeResp({"model": "openai/gpt-4o-mini", "choices": [{"message": {"content": json.dumps(valid_payload)}}]})

        # Default free-only guard: paid model names clamp safely to "openrouter/free" unless FOLIO_ALLOW_PAID_MODELS is truthy.
        with (
            patch.object(ai_tagger, "urlopen", side_effect=fake_urlopen),
            patch.dict(
                os.environ,
                {
                    "OPENROUTER_API_KEY": "sk-or-test-123",
                    "OPENROUTER_TAGGER_MODEL": "openai/gpt-4o-mini",
                    "OPENROUTER_CHAT_MODEL": "anthropic/claude-3.5-sonnet",
                    "FOLIO_ALLOW_PAID_MODELS": "",
                    "FOLIO_OFFLINE_TAGGER": "0",
                },
            ),
        ):
            clamped = ai_tagger.enrich_document("PYQ_2025.md", parsed, syllabus_context=syllabus, category="PYQ")

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2]["model"], "openrouter/free")
        self.assertEqual(calls[0][2]["response_format"], {"type": "json_object"})
        self.assertEqual(clamped["tagger_mode"], "openrouter")
        self.assertEqual(clamped["doc_type"], "pyq")
        self.assertEqual(clamped["questions"][0]["question_type"], "derivation")
        self.assertEqual(clamped["questions"][0]["marks"], 10)
        self.assertEqual(clamped["questions"][0]["unit_number"], 1)

        # Free explicit ":free" models pass through without opt-in.
        calls.clear()
        with (
            patch.object(ai_tagger, "urlopen", side_effect=fake_urlopen),
            patch.dict(
                os.environ,
                {
                    "OPENROUTER_API_KEY": "sk-or-test-123",
                    "OPENROUTER_TAGGER_MODEL": "meta-llama/llama-3.3-70b-instruct:free",
                    "FOLIO_ALLOW_PAID_MODELS": "0",
                    "FOLIO_OFFLINE_TAGGER": "0",
                },
            ),
        ):
            # Trigger valid response directly by pre-seeding calls length via two responses.
            calls.append(("dummy", {}, {}))
            free_res = ai_tagger.enrich_document("PYQ_2025.md", parsed, syllabus_context=syllabus, category="PYQ")
        self.assertEqual(calls[1][2]["model"], "meta-llama/llama-3.3-70b-instruct:free")
        self.assertEqual(free_res["tagger_mode"], "openrouter")

        # Paid model names are sent only when FOLIO_ALLOW_PAID_MODELS=1 is explicitly enabled.
        calls.clear()
        with (
            patch.object(ai_tagger, "urlopen", side_effect=fake_urlopen),
            patch.dict(
                os.environ,
                {
                    "OPENROUTER_API_KEY": "sk-or-test-123",
                    "OPENROUTER_TAGGER_MODEL": "openai/gpt-4o-mini",
                    "FOLIO_ALLOW_PAID_MODELS": "1",
                    "FOLIO_OFFLINE_TAGGER": "0",
                },
            ),
        ):
            enriched = ai_tagger.enrich_document("PYQ_2025.md", parsed, syllabus_context=syllabus, category="PYQ")

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2]["model"], "openai/gpt-4o-mini")
        self.assertEqual(enriched["tagger_mode"], "openrouter")
        self.assertEqual(enriched["tagger_model"], "openai/gpt-4o-mini")

        # FOLIO_OFFLINE_TAGGER=1 must skip network calls even when key is present.
        with (
            patch.object(ai_tagger, "urlopen", side_effect=AssertionError("Must stay offline")),
            patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-123", "FOLIO_OFFLINE_TAGGER": "1"}),
        ):
            offline_enriched = ai_tagger.enrich_document("PYQ_2025.md", parsed, syllabus_context=syllabus, category="PYQ")
        self.assertEqual(offline_enriched["tagger_mode"], "local-heuristic")
        self.assertEqual(offline_enriched["questions"][0]["question_type"], "derivation")

    def test_offline_heuristic_syllabus_alignment_question_types_and_dual_storage(self):
        handout_md = (
            "# CS301: Computer Networks\n"
            "Course Handout & Syllabus\n\n"
            "## Unit 1: Data Link Layer\n"
            "Topics: Framing, Error Detection, CRC, Sliding Window ARQ\n\n"
            "## Unit 2: Network Layer and Routing\n"
            "Topics: IPv4 Subnetting, CIDR, Dijkstra Shortest Path, BGP Routing\n\n"
            "## Unit 3: Transport Layer\n"
            "Topics: TCP Congestion Control, Slow Start, UDP Checksum\n"
        ).encode("utf-8")

        pyq_md = (
            "# End Semester Examination 2025\n"
            "Course: CS301 Computer Networks\n"
            "Total Marks: 100\n\n"
            "## Part A\n"
            "Q1. Which protocol provides reliable byte-stream transport?\n"
            "(a) UDP (b) TCP (c) ARP (d) ICMP [2 Marks]\n\n"
            "Q2. Calculate the subnet mask and usable host count for 192.168.10.0/26 using CIDR. (6 Marks)\n\n"
            "## Part B\n"
            "Q3. Derive the link utilization formula for Stop-and-Wait ARQ with propagation delay. [10 Marks]\n\n"
            "Q4. Suppose a company backbone experiences frequent BGP route flapping and packet drops during peak traffic. "
            "Analyze how Dijkstra Shortest Path convergence and TCP Congestion Control interact. (12 Marks)\n\n"
            "Q5. Explain how CRC polynomial division detects burst errors in framing. [5 Marks]\n"
        ).encode("utf-8")

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "FOLIO_OFFLINE_TAGGER": "1"}):
            handout_parsed = ingest.parse_document("Course_Handout.md", handout_md, [])
            handout_enriched = ai_tagger.enrich_document(
                "Course_Handout.md", handout_parsed, category="Course Handout"
            )

            self.assertEqual(handout_enriched["doc_type"], "course_handout")
            self.assertEqual(handout_enriched["course_name"], "CS301: Computer Networks")
            self.assertEqual(len(handout_enriched["syllabus_units"]), 3)
            self.assertEqual(handout_enriched["syllabus_units"][1]["unit_title"], "Network Layer and Routing")
            self.assertIn("cidr", handout_enriched["syllabus_units"][1]["topics"])

            # Enrich PYQ aligned against Course Handout syllabus_units.
            pyq_parsed = ingest.parse_document("EndSem_2025.md", pyq_md, [])
            pyq_enriched = ai_tagger.enrich_document(
                "EndSem_2025.md",
                pyq_parsed,
                syllabus_context=handout_enriched["syllabus_units"],
                category="Auto-Detect",
            )

            self.assertEqual(pyq_enriched["doc_type"], "pyq")
            self.assertEqual(pyq_enriched["exam_year"], 2025)
            self.assertEqual(len(pyq_enriched["questions"]), 5)

            required_q_keys = {
                "question_id",
                "question_number",
                "text",
                "loc",
                "doc_type",
                "course_name",
                "unit_number",
                "unit_title",
                "topics",
                "question_type",
                "marks",
                "exam_year",
                "summary_tag",
            }
            for q in pyq_enriched["questions"]:
                self.assertTrue(required_q_keys.issubset(q.keys()), f"Missing keys in {q}")
                self.assertIn(q["question_type"], ai_tagger.VALID_QUESTION_TYPES)

            q1, q2, q3, q4, q5 = pyq_enriched["questions"]
            self.assertEqual(q1["question_type"], "mcq")
            self.assertEqual(q1["marks"], 2)
            self.assertEqual(q2["question_type"], "numerical")
            self.assertEqual(q2["marks"], 6)
            self.assertEqual(q2["unit_number"], 2)
            self.assertEqual(q3["question_type"], "derivation")
            self.assertEqual(q3["marks"], 10)
            self.assertEqual(q3["unit_number"], 1)
            self.assertEqual(q4["question_type"], "case_study")
            self.assertEqual(q4["marks"], 12)
            self.assertEqual(q5["question_type"], "short_answer")
            self.assertEqual(q5["unit_number"], 1)

            # Out-of-order upload: enrich PYQ without syllabus_context first, then align_to_syllabus later.
            unaligned = ai_tagger.enrich_document("EndSem_2025.md", pyq_parsed, syllabus_context=None, category="PYQ")
            self.assertIsNone(unaligned["questions"][1]["unit_number"])
            realigned = ai_tagger.align_to_syllabus(unaligned, handout_enriched["syllabus_units"])
            self.assertEqual(realigned["questions"][1]["unit_number"], 2)
            self.assertEqual(realigned["questions"][2]["unit_number"], 1)

            # Dual Storage persistence & validation.
            with tempfile.TemporaryDirectory() as tmpdir:
                paths_h = dual_storage.save_dual_artifacts(
                    tmpdir, 1, 10, "Course_Handout.md", handout_enriched, handout_parsed
                )
                paths_p = dual_storage.save_dual_artifacts(
                    tmpdir, 1, 11, "2025/EndSem_2025.md", pyq_enriched, pyq_parsed
                )
                self.assertTrue(Path(paths_h["md_path"]).is_file())
                self.assertTrue(Path(paths_h["json_path"]).is_file())
                self.assertTrue(Path(paths_p["md_path"]).is_file())
                self.assertTrue(Path(paths_p["json_path"]).is_file())
                self.assertIn(os.path.join("processed", "w_1"), paths_p["md_path"])

                md_text = Path(paths_p["md_path"]).read_text(encoding="utf-8")
                self.assertTrue(md_text.startswith("---\n"))
                fm_part = md_text.split("---\n", 2)[1]
                fm = yaml.safe_load(fm_part)
                self.assertEqual(fm["source_id"], 11)
                self.assertEqual(fm["workspace_id"], 1)
                self.assertEqual(fm["doc_type"], "pyq")
                self.assertEqual(fm["exam_year"], 2025)
                self.assertIn("[[Unit 1 - Data Link Layer]]", md_text)
                self.assertIn("[[Unit 2 - Network Layer and Routing]]", md_text)
                self.assertIn("## Segmented Questions", md_text)

                loaded_by_path = dual_storage.load_source_json(paths_p["json_path"])
                loaded_by_id = dual_storage.load_source_json(tmpdir, 1, 11)
                self.assertEqual(loaded_by_path["source_name"], "2025/EndSem_2025.md")
                self.assertEqual(len(loaded_by_id["questions"]), 5)
                self.assertEqual(loaded_by_id["chunks"][0]["doc_type"], "pyq")

                all_ws = dual_storage.load_workspace_artifacts(tmpdir, 1)
                self.assertEqual([a["source_id"] for a in all_ws], [10, 11])

                removed = dual_storage.delete_source_artifacts(tmpdir, 1, 11)
                self.assertEqual(removed, 2)
                self.assertFalse(Path(paths_p["md_path"]).exists())
                self.assertFalse(Path(paths_p["json_path"]).exists())
                self.assertEqual([a["source_id"] for a in dual_storage.load_workspace_artifacts(tmpdir, 1)], [10])

    def test_ollama_local_enrichment_think_retry_and_fallback(self):
        parsed = ingest.parse_document(
            "Unit2_Practice.md",
            b"# Unit 2: Memory Management\nQ1. Calculate effective access time with 90% TLB hit ratio. [5 Marks]\n",
            [],
        )
        ollama_payload = {
            "doc_type": "practice_question",
            "course_name": "CS302 Operating Systems",
            "exam_year": None,
            "unit_number": 2,
            "unit_title": "Memory Management",
            "topics": ["tlb", "virtual memory", "effective access time"],
            "summary_tag": "Unit 2 TLB numerical",
            "syllabus_units": [],
            "chunks": [
                {
                    "chunk_index": 0,
                    "unit_number": 2,
                    "unit_title": "Memory Management",
                    "topics": ["tlb", "effective access time"],
                    "summary_tag": "Unit 2 TLB practice",
                }
            ],
            "questions": [
                {
                    "question_id": "unit2_q1",
                    "question_number": "Q1",
                    "text": "Calculate effective access time with 90% TLB hit ratio. [5 Marks]",
                    "loc": "Q1",
                    "unit_number": 2,
                    "unit_title": "Memory Management",
                    "topics": ["tlb", "effective access time"],
                    "question_type": "numerical",
                    "marks": 5,
                    "exam_year": None,
                    "summary_tag": "TLB effective access time",
                }
            ],
            "entities": [{"name": "tlb", "type": "concept", "unit_number": 2}],
            "relationships": [],
        }

        calls = []

        class FakeOllamaResp:
            def __init__(self, body_dict):
                self._raw = json.dumps(body_dict).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_ollama_urlopen(req, timeout=20):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, body))
            return FakeOllamaResp({
                "model": "qwen3.5:4b",
                "message": {"role": "assistant", "content": "<think>working</think>\n" + json.dumps(ollama_payload)},
            })

        with (
            patch.object(ai_tagger, "urlopen", side_effect=fake_ollama_urlopen),
            patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "FOLIO_OFFLINE_TAGGER": "0"}),
        ):
            res = ai_tagger.enrich_document(
                "Unit2_Practice.md",
                parsed,
                category="Practice Questions",
                provider="ollama",
                model="qwen3.5:4b",
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(calls[0][1]["model"], "qwen3.5:4b")
        self.assertFalse(calls[0][1]["stream"])
        self.assertEqual(calls[0][1]["format"], "json")
        self.assertFalse(calls[0][1]["think"])
        self.assertEqual(calls[0][1]["options"], {"num_ctx": 8192})
        self.assertEqual(res["tagger_mode"], "ollama")
        self.assertEqual(res["tagger_model"], "qwen3.5:4b")
        self.assertEqual(res["questions"][0]["question_type"], "numerical")

        # HTTP 400 mentioning 'think' retries cleanly without 'think'.
        retry_calls = []

        def fake_think_retry(req, timeout=20):
            body = json.loads(req.data.decode("utf-8"))
            retry_calls.append(body)
            if len(retry_calls) == 1:
                raise HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(b'{"error":"model does not support think parameter"}'),
                )
            return FakeOllamaResp({"model": "llama3.2:3b", "message": {"content": json.dumps(ollama_payload)}})

        with (
            patch.object(ai_tagger, "urlopen", side_effect=fake_think_retry),
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "ollama", "ATLAS_CHAT_MODEL": "llama3.2:3b", "OPENROUTER_API_KEY": "", "FOLIO_OFFLINE_TAGGER": "0"}),
        ):
            retry_res = ai_tagger.enrich_document("Unit2_Practice.md", parsed, category="Practice Questions")

        self.assertEqual(len(retry_calls), 2)
        self.assertIn("think", retry_calls[0])
        self.assertNotIn("think", retry_calls[1])
        self.assertEqual(retry_res["tagger_mode"], "ollama")
        self.assertEqual(retry_res["tagger_model"], "llama3.2:3b")

        # provider='off' and ATLAS_CHAT_PROVIDER='off' must make zero Ollama calls.
        with (
            patch.object(ai_tagger, "urlopen", side_effect=AssertionError("Must not call Ollama when off")),
            patch.dict(os.environ, {"ATLAS_CHAT_PROVIDER": "off", "OPENROUTER_API_KEY": "", "FOLIO_OFFLINE_TAGGER": "0"}),
        ):
            off_env = ai_tagger.enrich_document("Unit2_Practice.md", parsed)
            off_arg = ai_tagger.enrich_document("Unit2_Practice.md", parsed, provider="off", model="qwen3.5:4b")
        self.assertEqual(off_env["tagger_mode"], "local-heuristic")
        self.assertEqual(off_arg["tagger_mode"], "local-heuristic")

        # Unreachable Ollama falls back cleanly to local-heuristic without raising.
        with (
            patch.object(ai_tagger, "urlopen", side_effect=URLError("connection refused")),
            patch.dict(os.environ, {"FOLIO_OFFLINE_TAGGER": "0"}),
        ):
            fallback_res = ai_tagger.enrich_document(
                "Unit2_Practice.md",
                parsed,
                provider="ollama",
                model="qwen3.5:4b",
            )
        self.assertEqual(fallback_res["tagger_mode"], "local-heuristic")
        self.assertIn("tagger_fallback_reason", fallback_res)
        self.assertEqual(fallback_res["questions"][0]["question_type"], "numerical")


if __name__ == "__main__":
    unittest.main()
