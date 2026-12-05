import io
import os
import subprocess
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from PyPDF2 import PageObject, PdfReader, PdfWriter
from PyPDF2.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

import ingest


def _native_pdf_bytes(lines):
    writer = PdfWriter()
    for line in lines:
        page = PageObject.create_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                })
            })
        })
        stream = DecodedStreamObject()
        if line:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream.set_data(f"BT /F1 14 Tf 36 720 Td ({escaped}) Tj ET".encode("latin-1"))
        else:
            stream.set_data(b"")
        page[NameObject("/Contents")] = stream
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _form_xobject_pdf_bytes(header_text, *, image_text=None, vector_only=False):
    writer = PdfWriter()
    page = PageObject.create_blank_page(width=900, height=300)
    form = DecodedStreamObject()
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = ArrayObject([NumberObject(0), NumberObject(0), NumberObject(900), NumberObject(200)])

    if image_text:
        img = Image.new("RGB", (900, 160), "white")
        try:
            font = ImageFont.truetype("arial.ttf", 40)
        except OSError:
            font = ImageFont.load_default(size=40)
        ImageDraw.Draw(img).text((20, 45), image_text, font=font, fill="black")
        scan_buf = io.BytesIO()
        img.save(scan_buf, format="PDF", resolution=100)
        src_page = PdfReader(scan_buf).pages[0]
        img_name = next(iter(src_page["/Resources"]["/XObject"].keys()))
        img_ref = writer._add_object(src_page["/Resources"]["/XObject"][img_name].get_object())
        form.set_data(f"q 900 0 0 160 0 0 cm {img_name} Do Q".encode())
        form[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject(img_name): img_ref})
        })
    elif vector_only:
        form.set_data(b"0 0 0 RG 20 20 400 80 re S")
    form_ref = writer._add_object(form)

    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
        }),
        NameObject("/XObject"): DictionaryObject({NameObject("/Fm1"): form_ref}),
    })
    escaped = header_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    cs = DecodedStreamObject()
    cs.set_data(f"q 1 0 0 1 0 0 cm /Fm1 Do Q\nBT /F1 14 Tf 20 250 Td ({escaped}) Tj ET".encode())
    page[NameObject("/Contents")] = cs
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class CourseIngestTests(unittest.TestCase):
    def test_chunk_unit_word_boundary_and_heading_preservation(self):
        repeated = ("BOUNDARY " * 320).strip()
        chunks = ingest.chunk_unit(repeated, max_chars=1700, overlap=160)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 1700)
            tokens = chunk.split()
            self.assertTrue(all(tok == "BOUNDARY" for tok in tokens), f"Split token found: {tokens[:5]} ... {tokens[-5:]}")

        small_chunks = ingest.chunk_unit(repeated, max_chars=240, overlap=50)
        for chunk in small_chunks:
            self.assertLessEqual(len(chunk), 240)
            self.assertTrue(all(tok == "BOUNDARY" for tok in chunk.split()))

        prefix = ("alpha beta gamma delta epsilon zeta.\n" * 44).strip()
        exam_text = f"{prefix}\nPart B\n\nQuestion 1\nExplain boundary conditions for viscous flow across plates.\n" + ("details " * 80)
        exam_chunks = ingest.chunk_unit(exam_text, max_chars=1700, overlap=160)
        self.assertGreaterEqual(len(exam_chunks), 2)
        self.assertNotIn("Part B", exam_chunks[0].splitlines()[-1])
        part_b_chunk = next(c for c in exam_chunks if "Part B" in c)
        self.assertIn("Question 1", part_b_chunk)
        self.assertIn("Explain boundary conditions", part_b_chunk)

        self.assertEqual(ingest.chunk_unit("   \n  "), [])
        self.assertEqual(ingest.chunk_unit("Short passage."), ["Short passage."])

    def test_pptx_numeric_slide_order_and_speaker_notes(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("ppt/slides/slide10.xml", "<p:sld xmlns:p='urn:p' xmlns:a='urn:a'><a:p><a:r><a:t>Tenth slide</a:t></a:r></a:p></p:sld>")
            z.writestr("ppt/slides/slide2.xml", "<p:sld xmlns:p='urn:p' xmlns:a='urn:a'><a:p><a:r><a:t>Second slide</a:t></a:r></a:p></p:sld>")
            z.writestr("ppt/slides/slide1.xml", "<p:sld xmlns:p='urn:p' xmlns:a='urn:a'><a:p><a:r><a:t>First slide</a:t></a:r></a:p></p:sld>")
            z.writestr("ppt/slides/slide11.xml", "<p:sld xmlns:p='urn:p' xmlns:a='urn:a'><a:p><a:r><a:t>Eleventh slide</a:t></a:r></a:p></p:sld>")
            z.writestr("ppt/notesSlides/notesSlide2.xml", "<notes><p><t>Discuss derivation on board</t></p></notes>")
            z.writestr("ppt/slides/_rels/slide10.xml.rels", '<Relationships><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide99.xml"/></Relationships>')
            z.writestr("ppt/notesSlides/notesSlide99.xml", "<notes><p><t>Remind students about Part B rubric</t></p></notes>")

        units = list(ingest.extract("Week03_Lecture.pptx", buf.getvalue(), []))
        self.assertEqual([loc for loc, _ in units], ["Slide 1", "Slide 2", "Slide 10", "Slide 11"])
        self.assertIn("Discuss derivation on board", units[1][1])
        self.assertIn("Remind students about Part B rubric", units[2][1])

    def test_xlsx_multirow_header_safe_shared_strings_and_triples(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook xmlns:r="urn:r"><sheets><sheet name="Coursework" r:id="s1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="s1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/sharedStrings.xml", "<sst><si><t>Topic</t></si><si><t>Thermodynamics</t></si></sst>")
            z.writestr(
                "xl/worksheets/sheet1.xml",
                "<worksheet>"
                '<row r="1"><c r="A1" t="inlineStr"><is><t>CS101 Summary 2025</t></is></c></row>'
                '<row r="2"/>'
                '<row r="3">'
                '  <c r="A3" t="s"><v>0</v></c>'
                '  <c r="B3" t="inlineStr"><is><t>Marks</t></is></c>'
                '  <c r="C3" t="inlineStr"><is><t>Exam</t></is></c>'
                "</row>"
                '<row r="4">'
                '  <c r="A4" t="s"><v>1</v></c>'
                '  <c r="B4" t="s"/>'
                '  <c r="C4"><v>2025</v></c>'
                '  <c r="D4" t="s"><v>not-an-index</v></c>'
                "</row>"
                '<row r="5">'
                '  <c r="A5" t="s"><v>1</v></c>'
                '  <c r="B5"><v>25</v></c>'
                '  <c r="C5"><v>2025</v></c>'
                "</row>"
                "</worksheet>",
            )

        units = list(ingest.extract("marks.xlsx", buf.getvalue(), []))
        self.assertEqual([loc for loc, _ in units], [
            "Coursework · Row 1",
            "Coursework · Row 3",
            "Coursework · Row 4",
            "Coursework · Row 5",
        ])
        self.assertEqual(units[0][1], "A1: CS101 Summary 2025")
        self.assertEqual(units[2][1], "A4 Topic: Thermodynamics · C4 Exam: 2025")
        self.assertEqual(units[3][1], "A5 Topic: Thermodynamics · B5 Marks: 25 · C5 Exam: 2025")

    def test_zip_extracts_all_supported_types_and_extensionless_files(self):
        pdf_bytes = _native_pdf_bytes(["COMP2025 Syllabus Overview"])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("README", "Project build instructions")
            z.writestr("docker/Dockerfile", "FROM python:3.11-slim")
            z.writestr("Makefile", "test:\n\tpython -m unittest")
            z.writestr("LICENSE", "MIT License")
            z.writestr("data/roster.csv", "Code,Title\nCS101,Intro")
            z.writestr("docs/syllabus.pdf", pdf_bytes)
            z.writestr("bin/blob.unknown", b"\x00\x01\x02")
            z.writestr(".git/HEAD", "ref: refs/heads/main")

        warnings = []
        units = list(ingest.extract("course_bundle.zip", buf.getvalue(), warnings))
        locs = [loc for loc, _ in units]
        self.assertTrue(any("README · Lines" in loc for loc in locs))
        self.assertTrue(any("docker/Dockerfile · Lines" in loc for loc in locs))
        self.assertTrue(any("Makefile · Lines" in loc for loc in locs))
        self.assertTrue(any("LICENSE · Lines" in loc for loc in locs))
        self.assertTrue(any("data/roster.csv · Row 2" in loc for loc in locs))
        self.assertTrue(any("docs/syllabus.pdf · Page 1" in loc for loc in locs))
        self.assertFalse(any(".git/HEAD" in loc for loc in locs))
        self.assertIn("Skipped unsupported archive entry: bin/blob.unknown", warnings)
        self.assertFalse(any(".git/HEAD" in w for w in warnings))

        self.assertEqual(list(ingest.extract("v1.0/README", b"Hello", [])), [("Lines 1–1", "Hello")])

    def test_form_xobject_and_header_over_scan_ocr_and_line_merge(self):
        form_img_pdf = _form_xobject_pdf_bytes("CS204 Course Header 2025", image_text="Archive QUARTZ 519")
        warnings = []
        units = list(ingest.extract("form_scan.pdf", form_img_pdf, warnings))
        self.assertEqual(len(units), 1)
        self.assertIn("CS204 Course Header 2025", units[0][1])
        self.assertIn("519", units[0][1])
        self.assertTrue(any("PDF coverage:" in w for w in warnings))

        vector_form_pdf = _form_xobject_pdf_bytes("CS204 Header Over Vector Form 2025", vector_only=True)
        with patch.object(ingest, "ocr", return_value="Scanned Question 1\nCS204 Header Over Vector Form 2025") as mock_ocr:
            vec_units = list(ingest.extract("vector_form.pdf", vector_form_pdf, []))
        self.assertEqual(mock_ocr.call_count, 1)
        self.assertIn("Scanned Question 1", vec_units[0][1])

        merged = ingest._merge_native_and_ocr(
            "Annual inspection appendix\nCourse 2025 Exam Part A\nQuestion 1: Compute boundary layer thickness.",
            "Annua1 inspection appendix\n"
            "l Course 2025 Exam Part A\n"
            "Question 1: Compute b0undary layer thickness.\n"
            "Question 2: Compute boundary layer thickness.\n"
            "Part\n"
            "2025\n"
            "ZEBRA 404",
        )
        self.assertEqual(merged.count("inspection appendix"), 1)
        self.assertEqual(merged.count("Exam Part A"), 1)
        self.assertEqual(merged.count("Question 1:"), 1)
        self.assertIn("Question 2: Compute boundary layer thickness.", merged)
        self.assertIn("\nPart\n", merged)
        self.assertIn("\n2025\n", merged)
        self.assertIn("ZEBRA 404", merged)

    def test_pdf_coverage_diagnostics_with_empty_and_failed_pages(self):
        multi_pdf = _native_pdf_bytes(["Lecture 1 Digital Intro", ""])
        warnings = []
        with patch.object(ingest, "ocr", return_value=""):
            units = list(ingest.extract("lecture_partial.pdf", multi_pdf, warnings))
        self.assertEqual(units, [("Page 1", "Lecture 1 Digital Intro")])
        self.assertTrue(any("Page 2 has no readable text." in w for w in warnings))
        cov = ingest.summarize_coverage(units, warnings)
        self.assertEqual(cov["total_pages"], 2)
        self.assertEqual(cov["readable_pages"], 1)
        self.assertEqual(cov["native_pages"], 1)
        self.assertEqual(cov["empty_pages"], 1)
        self.assertFalse(cov["complete"])

    def test_ocr_preserves_stderr_and_ps1_error_reporting(self):
        img = Image.new("RGB", (60, 30), "white")
        if os.name == "nt":
            fake = subprocess.CompletedProcess(["powershell.exe"], 2, stdout=b"", stderr=b"Windows OCR language pack unavailable\n")
            with patch.object(ingest.subprocess, "run", return_value=fake):
                with self.assertRaises(ValueError) as ctx:
                    ingest.ocr(img)
            self.assertIn("Windows OCR language pack unavailable", str(ctx.exception))
        else:
            fake = subprocess.CompletedProcess(["tesseract"], 2, stdout=b"", stderr=b"Tesseract error: failed to init\n")
            with patch.object(ingest.shutil, "which", return_value="/usr/bin/tesseract"), patch.object(ingest.subprocess, "run", return_value=fake):
                with self.assertRaises(ValueError) as ctx:
                    ingest.ocr(img)
            self.assertIn("Tesseract error", str(ctx.exception))

        if os.name == "nt":
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(Path(ingest.__file__).with_name("ocr.ps1")),
                    "missing_nonexistent_ocr_image.png",
                ],
                capture_output=True,
                timeout=30,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not found", proc.stderr.decode("utf-8", "replace").lower())

    def test_infer_source_metadata(self):
        cases = [
            ("CS101_Syllabus_2025.pdf", [("Page 1", "Learning outcomes")], "syllabus", 2025),
            ("Week04_Lecture.pptx", [("Slide 1", "Fluid Mechanics")], "lecture", None),
            ("Tutorial_03.pdf", [("Page 1", "Practice sheet 2024")], "tutorial", 2024),
            ("Assignment_2.md", [("Lines 1-2", "Due Friday")], "assignment", None),
            ("2024/Exam.pdf", [("Page 1", "Part A\nQuestion 1")], "exam", 2024),
            ("2025/Exam.pdf", [("Page 1", "Part B\nQuestion 2")], "exam", 2025),
            ("Course_Handout.pdf", [("Page 1", "Summary notes")], "handout", None),
            ("src/pump.py", [("Lines 1-2", "def run(): pass")], "code", None),
            ("grades_register.csv", [("Row 2", "Student: Alice")], "register", None),
            ("notes.pdf", [("Page 1", "ME301 Final Examination 2025\nTotal Marks: 100")], "exam", 2025),
            ("plan.md", [("Lines 1-1", "Budget ALPHA 1700")], "document", None),
        ]
        for name, units, expected_role, expected_year in cases:
            meta = ingest.infer_source_metadata(name, units)
            self.assertEqual(meta["role"], expected_role, msg=f"{name} -> {meta}")
            self.assertEqual(meta["year"], expected_year, msg=f"{name} -> {meta}")
            self.assertIn("coverage", meta)
            self.assertEqual(meta["coverage"]["unit_count"], len(units))

    def test_ocr_diagnostics_two_column_missing_equations_and_windows_folders(self):
        import tempfile
        import app
        import launch_folio

        diag = ingest.ocr_diagnostics()
        self.assertIn(diag["active_engine"], ("liteparse-ocria-nano", "tesseract", "windows_ocr", "none"))
        self.assertIn("tesseract_available", diag)
        self.assertIn("windows_ocr_available", diag)
        self.assertIn("ocria_nano_available", diag)

        # Windows LOCALAPPDATA cache path detects pulled ocria-nano weights
        with tempfile.TemporaryDirectory() as fake_local:
            model_dir = Path(fake_local) / "liteparse" / "models" / "ocria-nano"
            model_dir.mkdir(parents=True)
            (model_dir / "weights.onnx").write_bytes(b"ok")

            class StubLiteParseMod:
                __file__ = "stub_liteparse.py"

            with patch.dict(os.environ, {"LOCALAPPDATA": fake_local, "FOLIO_ALLOW_MODEL_DOWNLOAD": "0"}):
                self.assertTrue(ingest._ocria_nano_available(StubLiteParseMod, force=False))

        # HTTP /api/ocr/diagnostics and cross-platform launcher --diagnostics
        client = app.app.test_client()
        http_diag = client.get("/api/ocr/diagnostics")
        self.assertEqual(http_diag.status_code, 200)
        self.assertEqual(http_diag.json["active_engine"], diag["active_engine"])
        self.assertEqual(launch_folio.main(["--diagnostics"]), 0)

        # Two-column flattened scan reorders left column before right column
        two_col = (
            "Q1. Define paging and TLB      Q3. Explain Coffman deadlock\n"
            "in virtual memory systems.     four necessary conditions.\n"
            "Q2. Compare FIFO and LRU       Q4. Derive Belady anomaly\n"
            "page replacement policies.     with a three-frame example."
        )
        reordered = ingest._decolumnize_text(two_col)
        self.assertLess(reordered.index("Q2. Compare FIFO"), reordered.index("Q3. Explain Coffman"))
        self.assertLess(reordered.index("Q3. Explain Coffman"), reordered.index("Q4. Derive Belady"))

        # Missing/garbled math equations emit a diagnostic warning
        self.assertTrue(ingest._detect_missing_equation_warnings("Compute the limit x =\nnext step"))
        self.assertTrue(ingest._detect_missing_equation_warnings("Formula f(x) = \ufffd + 1"))
        self.assertEqual(ingest._detect_missing_equation_warnings("Normal sentence with O(n log n)."), [])

        # Windows folder uploads normalize drive letters, UNC paths, and backslashes without collision
        self.assertEqual(app.normalize_upload_name(r"C:\Courses\DSA\Unit 1\notes.pdf"), "Courses/DSA/Unit 1/notes.pdf")
        self.assertEqual(app.normalize_upload_name(r"D:\Courses\OS\Unit 1\notes.pdf"), "Courses/OS/Unit 1/notes.pdf")
        self.assertEqual(app.normalize_upload_name(r"\\FILESERVER\Shared\CS101\paper.pdf"), "FILESERVER/Shared/CS101/paper.pdf")


if __name__ == "__main__":
    unittest.main()
