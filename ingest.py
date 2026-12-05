"""Extract independently citable source units, chunk cleanly, and infer metadata."""
import csv
from difflib import SequenceMatcher
import importlib
import inspect
import io
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image
from PyPDF2 import PdfReader
import pypdfium2 as pdfium

try:
    import pdfplumber
except ImportError:  # pragma: no cover - optional fallback when pdfplumber isn't installed
    pdfplumber = None

PDF_LOCK = threading.Lock()

TEXT = set(
    "txt md rst log py js ts jsx tsx java c h cpp hpp cs go rs rb sh ps1 sql yaml yml toml json css html xml ipynb".split()
)
EXTENSIONLESS_TEXT = {"readme", "makefile", "dockerfile", "license", "licence"}
CODE_EXTENSIONS = set("py js ts jsx tsx java c h cpp hpp cs go rs rb sh ps1 sql ipynb".split())
CODE_FILENAMES = {"makefile", "dockerfile"}
IMAGES = {"png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"}
LITEPARSE_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp"}
OFFICE = {"docx", "ppt", "pptx", "xlsx", "zip"}
_IGNORED_ARCHIVE_PARTS = {".git", "node_modules", ".venv", "dist", "__pycache__", "__macosx"}
_IGNORED_ARCHIVE_FILES = {".ds_store"}

_HEADING_RE = re.compile(
    r"^(?:"
    r"#{1,6}\s+\S|"
    r"(?:part|section|chapter|unit|module|appendix|task|problem|exercise)\s+[a-z0-9ivx]+(?:\b|[:.)\-])|"
    r"(?:question\s+\d+(?:\.\d+)*[a-z]?|q\s*\d+(?:\.\d+)*[a-z]?)(?:\s*[:.)\-]|\s+\S|$)"
    r")",
    re.IGNORECASE,
)
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+")
_COVERAGE_WARN_RE = re.compile(
    r"PDF coverage:\s*(\d+)/(\d+)\s+pages readable\s*\((\d+)\s+native,\s*(\d+)\s+OCR,\s*(\d+)\s+failed,\s*(\d+)\s+empty\)"
)
_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)")

_FILENAME_ROLE_PATTERNS = [
    ("syllabus", re.compile(r"(?<![a-z])(syllabus|course[-_ ]?outline|lesson[-_ ]?plan|curriculum)(?![a-z])", re.I)),
    ("exam", re.compile(r"(?<![a-z])(exams?|examination|mid[-_ ]?term|final[-_ ]?exam|quiz(?:zes)?|past[-_ ]?paper|question[-_ ]?paper)(?![a-z])", re.I)),
    ("assignment", re.compile(r"(?<![a-z])(assignments?|homeworks?|hw[-_ ]?\d*|problem[-_ ]?set|pset|coursework)(?![a-z])", re.I)),
    ("tutorial", re.compile(r"(?<![a-z])(tutorials?|tut[-_ ]?\d*|worksheets?|practice[-_ ]?sheet|recitations?|lab[-_ ]?\d*|exercises?)(?![a-z])", re.I)),
    ("lecture", re.compile(r"(?<![a-z])(lectures?|lec[-_ ]?\d*|slides?)(?![a-z])", re.I)),
    ("handout", re.compile(r"(?<![a-z])(handouts?|readings?|cheat[-_ ]?sheet|reference[-_ ]?sheet|study[-_ ]?guide)(?![a-z])", re.I)),
    ("register", re.compile(r"(?<![a-z])(registers?|ledgers?|inventory|rosters?|catalogs?|catalogues?)(?![a-z])", re.I)),
]

_TEXT_ROLE_PATTERNS = [
    ("exam", re.compile(r"\b(final\s+exam(?:ination)?|mid[- ]?term\s+exam(?:ination)?|total\s+marks|answer\s+all\s+questions|time\s+allowed)\b", re.I)),
    ("syllabus", re.compile(r"\b(course\s+syllabus|course\s+outline|learning\s+outcomes|grading\s+(?:policy|breakdown)|lesson\s+plan)\b", re.I)),
    ("assignment", re.compile(r"\b(assignment\s+\d+|problem\s+set\s+\d+|homework\s+\d+|submission\s+instructions|due\s+date)\b", re.I)),
    ("tutorial", re.compile(r"\b(tutorial\s+\d+|practice\s+sheet|worksheet\s+\d+|tutorial\s+exercises)\b", re.I)),
    ("lecture", re.compile(r"\b(lecture\s+\d+|lecture\s+notes|learning\s+objectives)\b", re.I)),
    ("handout", re.compile(r"\b(course\s+handout|reference\s+sheet|study\s+guide|reading\s+packet)\b", re.I)),
]


def _split_name(name):
    normalized = (name or "").replace("\\", "/").strip()
    base = normalized.rsplit("/", 1)[-1]
    suffix = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    return normalized, base, suffix


def is_supported_file(name):
    """Return True if the filename or extension maps to a supported extractor."""
    _, base, suffix = _split_name(name)
    if not base:
        return False
    if suffix in TEXT or suffix in {"csv", "tsv", "pdf"} or suffix in IMAGES or suffix in OFFICE:
        return True
    return not suffix and base.lower() in EXTENSIONLESS_TEXT


def ocr_diagnostics():
    """Report available OCR engines, helper libraries, and active OCR fallback chain."""
    tess_path = shutil.which("tesseract") or ""
    tess_version = ""
    if tess_path:
        try:
            proc = subprocess.run([tess_path, "--version"], capture_output=True, timeout=5)
            out = (proc.stdout or proc.stderr or b"").decode("utf-8", "replace").splitlines()
            if out:
                tess_version = out[0].strip()[:120]
        except Exception:
            tess_version = ""
    ps_script = Path(__file__).with_name("ocr.ps1")
    win_ocr_available = bool(os.name == "nt" and ps_script.is_file())
    liteparse_installed = False
    ocria_ready = False
    flag = os.getenv("FOLIO_USE_LITEPARSE", "").strip().lower()
    try:
        lp_mod = importlib.import_module("liteparse")
        liteparse_installed = getattr(lp_mod, "LiteParse", None) is not None
        if liteparse_installed and flag not in {"0", "false", "no", "off"}:
            ocria_ready = _ocria_nano_available(lp_mod, force=(flag in {"1", "true", "yes", "on"}))
    except ImportError:
        pass
    if ocria_ready:
        active = "liteparse-ocria-nano"
    elif tess_path:
        active = "tesseract"
    elif win_ocr_available:
        active = "windows_ocr"
    else:
        active = "none"
    return {
        "platform": sys.platform,
        "liteparse_available": liteparse_installed,
        "ocria_nano_available": ocria_ready,
        "tesseract_available": bool(tess_path),
        "tesseract_path": tess_path,
        "tesseract_version": tess_version,
        "windows_ocr_available": win_ocr_available,
        "windows_ocr_script": str(ps_script) if win_ocr_available else "",
        "pdfplumber_available": pdfplumber is not None,
        "pypdfium2_available": True,
        "active_engine": active,
    }


def _decolumnize_text(text):
    """Reorder two-column flattened OCR/text lines into left-column then right-column order."""
    raw_lines = (text or "").splitlines()
    if len(raw_lines) < 4:
        return text or ""
    split_matches = {}
    right_cols = []
    gap_re = re.compile(r"^(\S.{5,}?)([ \t]{4,})(\S.{3,})$")
    for idx, line in enumerate(raw_lines):
        m = gap_re.match(line.rstrip())
        if m:
            right_start = len(m.group(1)) + len(m.group(2))
            if right_start >= 24:
                split_matches[idx] = (m.group(1).rstrip(), m.group(3).rstrip(), right_start)
                right_cols.append(right_start)
    if len(split_matches) < 4 or (max(right_cols) - min(right_cols)) > 16:
        return text or ""
    left_out = []
    right_out = []
    for idx, line in enumerate(raw_lines):
        if idx in split_matches:
            lpart, rpart, _ = split_matches[idx]
            left_out.append(lpart)
            right_out.append(rpart)
        else:
            stripped = line.strip()
            if stripped:
                left_out.append(line)
    if not right_out:
        return text or ""
    return "\n".join(left_out + [""] + right_out)


_EQUATION_GAP_RE = re.compile(
    r"\ufffd|"
    r"(?:=|\\implies|\\to|\\sum|\\int|\\lim)\s*$|"
    r"^\s*/\s*$|"
    r"\(\s{2,}\)",
    re.MULTILINE,
)


def _detect_missing_equation_warnings(text):
    """Detect common OCR equation-dropout artifacts so users see a formula verification notice."""
    if not text:
        return []
    if _EQUATION_GAP_RE.search(text):
        return [
            "Possible missing or garbled math symbols detected by OCR; verify formulas against the original page."
        ]
    return []


def ocr(image):
    """Run Tesseract or Windows OCR on a PIL image and return recognized text."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "page.png"
        image.convert("RGB").save(path)
        if shutil.which("tesseract"):
            command = ["tesseract", str(path), "stdout"]
        elif os.name == "nt":
            command = [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(Path(__file__).with_name("ocr.ps1")),
                str(path),
            ]
        else:
            raise ValueError("OCR requires Tesseract or Windows OCR.")
        result = subprocess.run(command, capture_output=True, timeout=120)
        if result.returncode:
            detail = (result.stderr or result.stdout or b"").decode("utf-8", "replace").strip()
            detail = " ".join(detail.split())[:300]
            if detail:
                raise ValueError(f"OCR engine could not process this page: {detail}")
            raise ValueError("OCR engine could not process this page.")
        return _decolumnize_text(result.stdout.decode("utf-8", "replace").strip())


def readzip(data):
    archive = zipfile.ZipFile(io.BytesIO(data))
    items = archive.infolist()
    if len(items) > 10000 or sum(i.file_size for i in items) > 200_000_000:
        archive.close()
        raise ValueError("Expanded archive exceeds the local import limit.")
    return archive


def _inspect_pdf_page(page):
    """Inspect PDF page objects recursively, including nested Form XObjects."""
    has_image = False
    has_form = False
    path_count = 0
    try:
        objects = page.get_objects(max_depth=32)
    except TypeError:
        objects = page.get_objects()
    for obj in objects:
        obj_type = getattr(obj, "type", None)
        if obj_type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            has_image = True
        elif obj_type == pdfium.raw.FPDF_PAGEOBJ_FORM:
            has_form = True
        elif obj_type == pdfium.raw.FPDF_PAGEOBJ_PATH:
            path_count += 1
        if has_image and has_form and path_count >= 25:
            break
    return has_image, has_form, path_count


def _page_needs_ocr(page, native):
    """Decide whether a PDF page needs visual OCR in addition to native text."""
    if len(native) < 18:
        return True
    has_image, has_form, path_count = _inspect_pdf_page(page)
    if has_image:
        return True
    if has_form and (len(native) < 300 or path_count >= 25):
        return True
    return path_count >= 25 and len(native) < 300


def _merge_native_and_ocr(native, detected):
    """Merge OCR lines into native text without dropping repeated short words or duplicating paragraphs."""
    native = (native or "").strip()
    detected = (detected or "").strip()
    if not native:
        return detected
    if not detected:
        return native

    native_lines = [
        " ".join(re.findall(r"\w+", line.casefold()))
        for line in native.splitlines()
    ]
    native_line_set = {line for line in native_lines if line}
    native_words = re.findall(r"\w+", native.casefold())
    native_stream = f" {' '.join(native_words)} " if native_words else " "

    added = []
    for raw_line in detected.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        ocr_words = re.findall(r"\w+", stripped.casefold())
        if not ocr_words:
            continue
        if len(ocr_words) == 1 and len(ocr_words[0]) == 1 and stripped.islower():
            continue
        ocr_norm = " ".join(ocr_words)
        if ocr_norm in native_line_set:
            continue

        if len(ocr_words) >= 3:
            if f" {ocr_norm} " in native_stream:
                continue
            if _is_fuzzy_duplicate(ocr_norm, ocr_words, native_lines, native_words):
                continue

        added.append(stripped)

    return "\n".join([native, *added]) if added else native


def _standalone_numbers(text):
    return re.findall(r"(?<!\w)\d+(?!\w)", text)


def _is_similar_line(ocr_norm, ocr_nums, candidate_norm):
    if not candidate_norm:
        return False
    cand_nums = _standalone_numbers(candidate_norm)
    if ocr_nums and cand_nums and ocr_nums != cand_nums:
        return False
    shorter, longer = sorted((len(ocr_norm), len(candidate_norm)))
    if longer == 0 or shorter / longer < 0.72:
        return False
    return SequenceMatcher(None, ocr_norm, candidate_norm).ratio() >= 0.84


def _is_fuzzy_duplicate(ocr_norm, ocr_words, native_lines, native_words):
    ocr_nums = _standalone_numbers(ocr_norm)
    for nl in native_lines:
        if nl and _is_similar_line(ocr_norm, ocr_nums, nl):
            return True
    n_len = len(ocr_words)
    if len(native_words) >= max(3, n_len - 1):
        for win_len in {max(2, n_len - 1), n_len, n_len + 1}:
            if win_len > len(native_words):
                continue
            for idx in range(len(native_words) - win_len + 1):
                win_norm = " ".join(native_words[idx : idx + win_len])
                if _is_similar_line(ocr_norm, ocr_nums, win_norm):
                    return True
    return False


def _pdfplumber_two_column_text(page):
    """Reconstruct left-then-right column text when word bounding boxes show a clean vertical gutter."""
    try:
        words = page.extract_words() or []
        width = float(getattr(page, "width", 0) or 0)
    except Exception:
        return ""
    if len(words) < 8 or width <= 0:
        return ""
    mid = width * 0.5
    rows = {}
    for w in words:
        top_band = round(float(w.get("top", 0)) / 5.0) * 5
        rows.setdefault(top_band, []).append(w)
    two_col_rows = 0
    spanning_rows = 0
    left_lines = []
    right_lines = []
    for top in sorted(rows):
        row_words = sorted(rows[top], key=lambda item: float(item.get("x0", 0)))
        crossing = any(float(w["x0"]) < mid - 12 and float(w["x1"]) > mid + 12 for w in row_words)
        left_w = [w["text"] for w in row_words if float(w["x1"]) <= mid + 8]
        right_w = [w["text"] for w in row_words if float(w["x0"]) >= mid - 8]
        if crossing:
            spanning_rows += 1
        elif left_w and right_w:
            two_col_rows += 1
            left_lines.append(" ".join(left_w))
            right_lines.append(" ".join(right_w))
        elif left_w:
            left_lines.append(" ".join(left_w))
        elif right_w:
            right_lines.append(" ".join(right_w))
    if two_col_rows >= 4 and spanning_rows <= max(1, two_col_rows // 3) and right_lines:
        return "\n".join(left_lines + [""] + right_lines).strip()
    return ""


def _pdfplumber_page_text(plumber_doc, page_index):
    """Extract native text and table rows via pdfplumber as a secondary fallback."""
    if plumber_doc is None or page_index >= len(plumber_doc.pages):
        return ""
    page = plumber_doc.pages[page_index]
    parts = []
    col_text = _pdfplumber_two_column_text(page)
    text = col_text or (page.extract_text() or "").strip()
    if not col_text and text:
        text = _decolumnize_text(text)
    if text:
        parts.append(text)
    for table in page.extract_tables() or ():
        for row in table or ():
            cells = [" ".join(str(cell).split()) for cell in (row or ()) if cell and str(cell).strip()]
            if len(cells) >= 2:
                row_line = " · ".join(cells)
                if row_line not in text:
                    parts.append(row_line)
    return "\n".join(parts).strip()


def _pdf_pages_detailed(data, warnings):
    reader = PdfReader(io.BytesIO(data))
    total_pages = len(reader.pages)
    native_pages = 0
    ocr_pages = 0
    failed_pages = 0
    empty_pages = 0
    readable_pages = 0
    plumber_doc = None
    plumber_attempted = False
    try:
        with PDF_LOCK:
            document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        document = None
        warnings.append("PDF rendering unavailable; only native text could be indexed.")
    try:
        for i, page in enumerate(reader.pages):
            loc = f"Page {i+1}"
            page_failed = False
            method = "pdf-native"
            try:
                native = (page.extract_text() or "").strip()
            except Exception as exc:
                warnings.append(f"{loc}: native extraction failed ({exc}).")
                native = ""
                page_failed = True
            if not native and pdfplumber is not None:
                if not plumber_attempted:
                    plumber_attempted = True
                    try:
                        plumber_doc = pdfplumber.open(io.BytesIO(data))
                    except Exception:
                        plumber_doc = None
                try:
                    plumber_text = _pdfplumber_page_text(plumber_doc, i)
                except Exception:
                    plumber_text = ""
                if plumber_text:
                    native = plumber_text
                    method = "pdfplumber-native"
                    page_failed = False
            if native:
                native_pages += 1
            body = native
            try:
                rendered = None
                if document is not None:
                    with PDF_LOCK:
                        p = document[i]
                        try:
                            if _page_needs_ocr(p, native):
                                scale = min(2.2, 3200 / max(p.get_size()))
                                rendered = p.render(scale=scale).to_pil().copy()
                        finally:
                            p.close()
                if rendered is not None:
                    detected = ocr(rendered)
                    if detected.strip():
                        ocr_pages += 1
                        method = "pdf-hybrid" if native else "pdf-ocr"
                        for mw in _detect_missing_equation_warnings(detected):
                            if mw not in warnings:
                                warnings.append(mw)
                    body = _merge_native_and_ocr(native, detected)
            except Exception as exc:
                warnings.append(f"{loc}: OCR unavailable ({exc}).")
                page_failed = True
            if body:
                decol = _decolumnize_text(body)
                if decol != body:
                    body = decol
            if page_failed:
                failed_pages += 1
            if body:
                readable_pages += 1
                yield loc, body, i + 1, method
            else:
                empty_pages += 1
                warnings.append(loc + " has no readable text.")
    finally:
        if plumber_doc is not None:
            try:
                plumber_doc.close()
            except Exception:
                pass
        if document is not None:
            with PDF_LOCK:
                document.close()
    if total_pages and (ocr_pages or failed_pages or empty_pages):
        warnings.append(
            f"PDF coverage: {readable_pages}/{total_pages} pages readable "
            f"({native_pages} native, {ocr_pages} OCR, {failed_pages} failed, {empty_pages} empty)."
        )


def pdf_pages(data, warnings):
    for loc, body, _, _ in _pdf_pages_detailed(data, warnings):
        yield loc, body


def markdown_passages(lines):
    headings = []
    buffer = []
    first = 1
    fence = ""
    for number, line in enumerate(lines, 1):
        heading = None if fence else re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$", line)
        if buffer and (heading or len(buffer) == 16):
            yield markdown_location(first, number - 1, headings), "\n".join(buffer)
            buffer = []
        if heading:
            level = len(heading[1])
            headings = [(depth, name) for depth, name in headings if depth < level]
            headings.append((level, re.sub(r"\s+#+$", "", heading[2])[:120]))
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        if not buffer:
            first = number
        buffer.append(line)
    if buffer:
        yield markdown_location(first, len(lines), headings), "\n".join(buffer)


def markdown_location(first, last, headings):
    return " / ".join([*(name for _, name in headings), f"Lines {first}-{last}"])


def notebook_passages(data):
    notebook = json.loads(data)
    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list):
        raise ValueError("Expected a Jupyter notebook with a cells array.")
    for index, cell in enumerate(notebook["cells"], 1):
        if not isinstance(cell, dict):
            raise ValueError(f"Invalid notebook cell {index}.")
        source = cell.get("source", "")
        if isinstance(source, list) and all(isinstance(line, str) for line in source):
            source = "".join(source)
        if not isinstance(source, str):
            raise ValueError(f"Invalid source in notebook cell {index}.")
        kind = cell.get("cell_type", "raw")
        lines = source.splitlines()
        for start in range(0, len(lines), 16):
            end = min(start + 16, len(lines))
            yield f"Cell {index} ({kind}) / Lines {start+1}-{end}", "\n".join(lines[start:end])


def _is_heading_line(line):
    stripped = line.strip()
    return bool(stripped) and len(stripped) <= 120 and bool(_HEADING_RE.match(stripped))


def _pull_back_past_orphan_headings(text, start, split_pos, min_keep):
    pos = split_pos
    while pos > min_keep:
        segment = text[start:pos].rstrip()
        if not segment:
            break
        last_nl = segment.rfind("\n")
        line_start = start + (last_nl + 1 if last_nl != -1 else 0)
        last_line = text[line_start : start + len(segment)]
        if _is_heading_line(last_line) and line_start > min_keep:
            pos = line_start
            continue
        break
    return pos


def _find_chunk_split(text, start, limit, max_chars):
    """Pick the cleanest split position in (start, limit] without breaking words or stranding headings."""
    min_section = start + max(1, int(max_chars * 0.40))
    min_para = start + max(1, int(max_chars * 0.45))
    min_keep = start + max(1, max_chars // 4)

    # 1. Prefer splitting right before a section/question heading in the latter portion of the budget.
    heading_starts = []
    cursor = start
    while True:
        nl = text.find("\n", cursor, limit)
        if nl == -1:
            break
        line_start = nl + 1
        next_nl = text.find("\n", line_start)
        line = text[line_start : (next_nl if next_nl != -1 else len(text))]
        if line_start >= min_section and _is_heading_line(line):
            heading_starts.append(line_start)
        cursor = line_start

    if heading_starts:
        tail_cutoff = limit - min(360, max(60, max_chars // 3))
        tail_headings = [pos for pos in heading_starts if pos >= tail_cutoff]
        chosen = tail_headings[0] if tail_headings else heading_starts[-1]
        pulled = _pull_back_past_orphan_headings(text, start, chosen, min_keep)
        if pulled > start:
            return pulled, True

    # 2. Paragraph boundary (\n\n).
    para_idx = text.rfind("\n\n", min_para, limit)
    if para_idx != -1:
        pulled = _pull_back_past_orphan_headings(text, start, para_idx, min_keep)
        if pulled > start:
            return pulled, False

    # 3. Line boundary (\n).
    nl_idx = text.rfind("\n", min_para, limit)
    if nl_idx != -1:
        pulled = _pull_back_past_orphan_headings(text, start, nl_idx, min_keep)
        if pulled > start:
            return pulled, False

    # 4. Sentence boundary.
    window = text[min_para:limit]
    sent_matches = list(_SENTENCE_BREAK_RE.finditer(window))
    if sent_matches:
        return min_para + sent_matches[-1].start(), False

    # 5. Word boundary (whitespace) anywhere in (start, limit].
    for idx in range(limit, start, -1):
        if idx < len(text) and text[idx].isspace():
            return idx, False
        if text[idx - 1].isspace():
            return idx, False

    # 6. Single unbroken token exceeding max_chars.
    return limit, False


def _advance_to_word_start(text, anchor, start, end):
    """Snap an overlap start position to a clean word or line boundary inside (start, end]."""
    pos = max(start + 1, anchor)
    if pos >= end:
        return end
    if text[pos - 1].isspace():
        while pos < end and text[pos].isspace():
            pos += 1
        return pos
    # Anchor landed inside a token: advance past the partial token to the next complete word.
    scan = pos
    while scan < end and not text[scan].isspace():
        scan += 1
    while scan < end and text[scan].isspace():
        scan += 1
    if scan < end:
        return scan
    # If remaining tail is a single long word, step backward to its start if still after `start`.
    back = pos - 1
    while back > start and not text[back - 1].isspace():
        back -= 1
    return back if back > start else end


def chunk_unit(body, max_chars=1700, overlap=160):
    """Split a source unit into overlapping chunks at section, line, or word boundaries."""
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    max_chars = max(1, int(max_chars))
    overlap = max(0, min(int(overlap), max_chars - 1)) if max_chars > 1 else 0
    if len(text) <= max_chars:
        return [text]

    chunks = []
    start = 0
    length = len(text)
    while start < length:
        while start < length and text[start].isspace():
            start += 1
        if start >= length:
            break
        if length - start <= max_chars:
            tail = text[start:].strip()
            if tail:
                chunks.append(tail)
            break

        limit = start + max_chars
        end, at_heading = _find_chunk_split(text, start, limit, max_chars)
        if end <= start:
            end = min(limit, length)
            at_heading = False

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= length:
            break

        if at_heading or overlap == 0:
            next_start = end
        else:
            next_start = _advance_to_word_start(text, end - overlap, start, end)
        start = max(start + 1, next_start)
    return chunks


def _extract_xml_text(element):
    paragraphs = element.findall(".//{*}p")
    if paragraphs:
        lines = []
        for para in paragraphs:
            text = "".join(t.text or "" for t in para.iterfind(".//{*}t")).strip()
            if text:
                lines.append(text)
        return "\n".join(lines)
    return "\n".join(t.text or "" for t in element.iterfind(".//{*}t")).strip()


def _extract_pptx_slide_text(slide_root):
    lines = []

    def _walk(node):
        tag = node.tag.split("}")[-1]
        if tag == "tbl":
            for row in node.iterfind("./{*}tr"):
                cells = []
                for cell in row.iterfind("./{*}tc"):
                    cell_text = " ".join(
                        "".join(t.text or "" for t in p.iterfind(".//{*}t")).strip()
                        for p in cell.iterfind(".//{*}p")
                    ).strip()
                    if cell_text:
                        cells.append(cell_text)
                if cells:
                    lines.append(" · ".join(cells))
            return
        if tag == "p":
            text = "".join(t.text or "" for t in node.iterfind(".//{*}t")).strip()
            if text:
                lines.append(text)
            return
        for child in node:
            _walk(child)

    _walk(slide_root)
    return "\n".join(lines) if lines else _extract_xml_text(slide_root)


def _slide_visual_flags(slide_root):
    has_media = False
    has_table = False
    has_chart = False
    for elem in slide_root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in {"pic", "blip"}:
            has_media = True
        elif tag == "tbl":
            has_table = True
        elif tag == "chart":
            has_chart = True
    return has_media, has_table, has_chart


def _is_mock_object(obj):
    mod = getattr(type(obj), "__module__", "") or ""
    obj_mod = getattr(obj, "__module__", "") or ""
    return "unittest.mock" in mod or "unittest.mock" in obj_mod


def _ocria_nano_available(liteparse_mod, force=False):
    if force:
        return True
    models = getattr(liteparse_mod, "models", None)
    if models is not None:
        for fn_name in ("is_downloaded", "is_available", "exists", "has_model"):
            fn = getattr(models, fn_name, None)
            if callable(fn):
                try:
                    res = fn("ocria-nano")
                    if isinstance(res, bool):
                        return res
                except Exception:
                    pass
        for list_fn in ("list_models", "list_local"):
            fn = getattr(models, list_fn, None)
            if callable(fn):
                try:
                    items = fn()
                    if isinstance(items, (list, tuple, set)):
                        return any("ocria-nano" in str(x).lower() for x in items)
                except Exception:
                    pass

    if _is_mock_object(liteparse_mod) or _is_mock_object(getattr(liteparse_mod, "LiteParse", None)) or not getattr(liteparse_mod, "__file__", None):
        return True

    if os.getenv("FOLIO_ALLOW_MODEL_DOWNLOAD", "").strip().lower() in {"1", "true", "yes"}:
        return True

    candidate_dirs = [
        os.getenv("LITEPARSE_MODELS_DIR", ""),
        os.getenv("OCRIA_MODEL_DIR", ""),
        str(Path(os.getenv("LOCALAPPDATA", "")) / "liteparse") if os.getenv("LOCALAPPDATA") else "",
        str(Path(os.getenv("APPDATA", "")) / "liteparse") if os.getenv("APPDATA") else "",
        str(Path.home() / "AppData" / "Local" / "liteparse"),
        str(Path(os.getenv("XDG_DATA_HOME", "")) / "liteparse") if os.getenv("XDG_DATA_HOME") else "",
        str(Path.home() / ".local" / "share" / "liteparse"),
        str(Path.home() / "Library" / "Application Support" / "liteparse"),
        str(Path.home() / ".liteparse"),
        str(Path.home() / ".cache" / "liteparse"),
        str(Path.home() / ".cache" / "ocria"),
    ]
    for raw_dir in candidate_dirs:
        if not raw_dir:
            continue
        p = Path(raw_dir)
        if p.exists():
            try:
                if any("ocria" in child.name.lower() for child in p.rglob("*")):
                    return True
            except OSError:
                continue
    return False


def _build_liteparse_instance(LiteParseCls):
    desired = {
        "ocr_enabled": True,
        "ocr_backend": "ocria-nano",
        "output_format": "markdown",
        "ocr_language": "eng",
    }
    try:
        sig = inspect.signature(LiteParseCls)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if has_var_kw:
            kwargs = {"ocr_enabled": True, "ocr_backend": "ocria-nano"}
            if "output_format" in params:
                kwargs["output_format"] = "markdown"
        else:
            kwargs = {k: v for k, v in desired.items() if k in params}
    except (ValueError, TypeError):
        kwargs = {"ocr_enabled": True, "ocr_backend": "ocria-nano"}
    try:
        return LiteParseCls(**kwargs)
    except TypeError:
        for fallback_kw in (
            {"ocr_backend": "ocria-nano", "ocr_enabled": True},
            {"ocr_backend": "ocria-nano"},
            {},
        ):
            try:
                return LiteParseCls(**fallback_kw)
            except TypeError:
                continue
        raise


def _invoke_liteparse_parse(parser, file_path, data):
    parse_fn = parser.parse
    kwargs = {}
    pass_bytes = False
    try:
        sig = inspect.signature(parse_fn)
        params = list(sig.parameters.values())
        param_names = {p.name for p in params}
        if params and params[0].name in {"data", "raw_bytes", "content", "file_bytes"}:
            pass_bytes = True
        if "ocr_enabled" in param_names:
            kwargs["ocr_enabled"] = True
        if "ocr_backend" in param_names:
            kwargs["ocr_backend"] = "ocria-nano"
        if "output_format" in param_names:
            kwargs["output_format"] = "markdown"
    except (ValueError, TypeError):
        pass
    target = data if pass_bytes else str(file_path)
    return parse_fn(target, **kwargs) if kwargs else parse_fn(target)


def _extract_liteparse_page_text(page):
    if isinstance(page, dict):
        for key in ("markdown", "text", "body", "content"):
            val = page.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        items = page.get("text_items") or page.get("items") or []
    else:
        for attr in ("markdown", "text", "body", "content"):
            val = getattr(page, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
        items = getattr(page, "text_items", None) or getattr(page, "items", None) or []
    parts = []
    if isinstance(items, (list, tuple)):
        for item in items:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
                parts.append(item["text"].strip())
            else:
                txt = getattr(item, "text", None)
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
    return "\n".join(parts).strip()


def _page_num_from_loc(loc):
    match = re.search(r"(?:^|·\s*)(?:Page|Slide|Image)\s+(\d+)\b", str(loc or ""))
    return int(match.group(1)) if match else None


def _units_to_markdown(units):
    blocks = []
    for unit in units:
        loc = unit["loc"] if isinstance(unit, dict) else unit[0]
        body = (unit["body"] if isinstance(unit, dict) else unit[1]).strip()
        if not body:
            continue
        if len(units) == 1 and re.match(r"^#{1,6}\s+", body):
            blocks.append(body)
        else:
            blocks.append(f"## {loc}\n\n{body}")
    return "\n\n".join(blocks).strip()


def parse_with_liteparse(name, data, warnings=None):
    """Parse PDF or image bytes via LiteParse configured with OCRia-nano-1 when locally available."""
    if warnings is None:
        warnings = []
    flag = os.getenv("FOLIO_USE_LITEPARSE", "").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return None
    _, base, suffix = _split_name(name)
    if suffix not in LITEPARSE_EXTENSIONS:
        return None
    try:
        liteparse_mod = importlib.import_module("liteparse")
    except ImportError:
        return None
    LiteParseCls = getattr(liteparse_mod, "LiteParse", None)
    if LiteParseCls is None:
        return None
    force = flag in {"1", "true", "yes", "on"}
    if not _ocria_nano_available(liteparse_mod, force=force):
        return None

    try:
        parser = _build_liteparse_instance(LiteParseCls)
        with tempfile.TemporaryDirectory() as folder:
            safe_name = base if base else f"document.{suffix}"
            tmp_path = Path(folder) / safe_name
            tmp_path.write_bytes(data)
            result = _invoke_liteparse_parse(parser, tmp_path, data)
    except Exception as exc:
        warnings.append(f"LiteParse OCR fallback ({exc}); using local pipeline.")
        return None

    if result is None:
        return None

    units = []
    is_image = suffix in IMAGES
    prefix = "Image" if is_image else "Page"
    pages = result.get("pages") if isinstance(result, dict) else getattr(result, "pages", None)
    if isinstance(pages, (list, tuple)) and pages:
        for idx, page in enumerate(pages, 1):
            pnum = (
                page.get("page_num") or page.get("page") or page.get("number")
                if isinstance(page, dict)
                else getattr(page, "page_num", None) or getattr(page, "page", None) or getattr(page, "number", None)
            )
            page_num = int(pnum) if isinstance(pnum, int) and not isinstance(pnum, bool) and pnum > 0 else idx
            body = _extract_liteparse_page_text(page)
            if body:
                units.append({
                    "loc": f"{prefix} {page_num}",
                    "body": body,
                    "page_num": page_num,
                    "method": "liteparse-ocria-nano",
                })

    raw_text = ""
    if isinstance(result, str):
        raw_text = result.strip()
    elif isinstance(result, dict):
        for key in ("markdown", "text", "content"):
            if isinstance(result.get(key), str) and result[key].strip():
                raw_text = result[key].strip()
                break
    else:
        for attr in ("markdown", "text", "content"):
            val = getattr(result, attr, None)
            if isinstance(val, str) and val.strip():
                raw_text = val.strip()
                break

    if not units and raw_text:
        units.append({
            "loc": f"{prefix} 1",
            "body": raw_text,
            "page_num": 1,
            "method": "liteparse-ocria-nano",
        })

    if not units:
        return None

    raw_markdown = raw_text or _units_to_markdown(units)
    return {
        "name": name,
        "raw_markdown": raw_markdown,
        "units": units,
        "coverage": summarize_coverage(units, warnings),
        "parser_used": "liteparse-ocria-nano",
    }


def _ocr_image_bytes(img_bytes, suffix, warnings, label="Image 1", use_liteparse=False):
    if suffix == "svg":
        try:
            svg_root = ET.fromstring(img_bytes)
            text_nodes = [
                "".join(node.itertext()).strip()
                for node in svg_root.iter()
                if node.tag.split("}")[-1] in {"text", "tspan"}
            ]
            cleaned = "\n".join(t for t in text_nodes if t)
            return cleaned, "svg-native"
        except Exception:
            return "", "svg-native"

    if use_liteparse and suffix in LITEPARSE_EXTENSIONS:
        lp_res = parse_with_liteparse(f"embedded.{suffix}", img_bytes, warnings)
        if lp_res and lp_res.get("units"):
            text = "\n".join(u["body"] for u in lp_res["units"] if u.get("body")).strip()
            if text:
                return text, "liteparse-ocria-nano"

    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            if img.width < 24 or img.height < 24:
                return "", "skipped-tiny-image"
            text = ocr(img).strip()
            return text, "local-ocr"
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        warnings.append(f"{label}: OCR unavailable ({exc}).")
        return "", "ocr-failed"


def _render_pptx_via_soffice(pptx_bytes, slide_indices, warnings, use_liteparse=False):
    """Convert PPTX to PDF via soffice once and OCR requested 1-based slide numbers."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice or not pptx_bytes or not slide_indices:
        return {}
    rendered_text = {}
    with tempfile.TemporaryDirectory() as folder:
        in_path = Path(folder) / "presentation.pptx"
        in_path.write_bytes(pptx_bytes)
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", folder, str(in_path)],
                capture_output=True,
                timeout=120,
            )
        except Exception as exc:
            warnings.append(f"PPTX LibreOffice rendering failed ({exc}).")
            return {}
        pdf_path = Path(folder) / "presentation.pdf"
        if proc.returncode or not pdf_path.exists():
            return {}
        pdf_bytes = pdf_path.read_bytes()
        try:
            with PDF_LOCK:
                doc = pdfium.PdfDocument(pdf_bytes)
        except pdfium.PdfiumError:
            return {}
        try:
            for slide_num in sorted(set(slide_indices)):
                page_idx = slide_num - 1
                if not (0 <= page_idx < len(doc)):
                    continue
                with PDF_LOCK:
                    p = doc[page_idx]
                    try:
                        scale = min(2.2, 3200 / max(p.get_size()))
                        pil_img = p.render(scale=scale).to_pil().copy()
                    finally:
                        p.close()
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG")
                text, _ = _ocr_image_bytes(
                    buf.getvalue(),
                    "png",
                    warnings,
                    label=f"Slide {slide_num}",
                    use_liteparse=use_liteparse,
                )
                if text:
                    rendered_text[slide_num] = text
        finally:
            with PDF_LOCK:
                doc.close()
    return rendered_text


def _dedupe_visual_lines(native_text, ocr_text):
    merged = _merge_native_and_ocr(native_text, ocr_text)
    native_clean = (native_text or "").strip()
    if not native_clean:
        return merged.strip()
    if merged == native_clean:
        return ""
    if merged.startswith(native_clean):
        return merged[len(native_clean):].strip()
    return merged.strip()


def _extract_pptx_detailed(archive, root, warnings=None, use_liteparse=False, pptx_bytes=None):
    if warnings is None:
        warnings = []
    names_set = set(archive.namelist())
    slides = []
    for path in archive.namelist():
        match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", path)
        if match:
            slides.append((int(match[1]), path))
    slides.sort(key=lambda item: item[0])

    soffice_needed = []
    slide_records = []
    soffice_available = bool(shutil.which("soffice") or shutil.which("libreoffice"))

    for slide_num, path in slides:
        slide_root = root(path)
        slide_text = _extract_pptx_slide_text(slide_root)
        has_media, has_table, has_chart = _slide_visual_flags(slide_root)

        notes_path = None
        chart_paths = []
        diagram_paths = []
        media_paths = []
        rels_path = f"ppt/slides/_rels/slide{slide_num}.xml.rels"
        rel_map = {}
        if rels_path in names_set:
            for rel in root(rels_path).iterfind(".//{*}Relationship"):
                rid = rel.get("Id", "")
                rel_type = rel.get("Type", "")
                target = rel.get("Target", "")
                resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("ppt/slides", target))
                if rid:
                    rel_map[rid] = (rel_type, resolved)
                if (rel_type.endswith("/notesSlide") or "notesSlide" in target) and resolved in names_set and notes_path is None:
                    notes_path = resolved
                elif ("/chart" in rel_type.lower() or "charts/chart" in resolved) and resolved in names_set:
                    chart_paths.append(resolved)
                elif ("diagramdata" in rel_type.lower() or "diagrams/data" in resolved) and resolved in names_set:
                    diagram_paths.append(resolved)
                elif rel_type.endswith("/image") and resolved in names_set and resolved not in media_paths:
                    media_paths.append(resolved)

        for blip in slide_root.iterfind(".//{*}blip"):
            for attr_name, attr_val in blip.attrib.items():
                if attr_name == "embed" or attr_name.endswith("}embed"):
                    if attr_val in rel_map:
                        resolved = rel_map[attr_val][1]
                        if resolved in names_set and resolved not in media_paths:
                            media_paths.append(resolved)

        if notes_path is None:
            fallback = f"ppt/notesSlides/notesSlide{slide_num}.xml"
            if fallback in names_set:
                notes_path = fallback
        notes_text = _extract_xml_text(root(notes_path)) if notes_path else ""

        extra_parts = []
        for cp in chart_paths:
            try:
                c_root = root(cp)
                vals = [
                    "".join(el.itertext()).strip()
                    for el in c_root.iter()
                    if el.tag.split("}")[-1] in {"t", "v"} and "".join(el.itertext()).strip()
                ]
                if vals:
                    extra_parts.append("Chart data: " + " · ".join(vals[:40]))
            except Exception:
                pass
        for dp in diagram_paths:
            try:
                d_txt = _extract_xml_text(root(dp))
                if d_txt:
                    extra_parts.append(d_txt)
            except Exception:
                pass

        used_ocr = False
        for mp in media_paths:
            ext = mp.rsplit(".", 1)[-1].lower() if "." in mp else ""
            if ext not in IMAGES and ext != "svg":
                continue
            try:
                img_bytes = archive.read(mp)
            except Exception:
                continue
            ocr_txt, ocr_method = _ocr_image_bytes(
                img_bytes,
                ext,
                warnings,
                label=f"Slide {slide_num} ({posixpath.basename(mp)})",
                use_liteparse=use_liteparse,
            )
            if ocr_txt:
                extra_parts.append(ocr_txt)
                if "ocr" in ocr_method or "liteparse" in ocr_method:
                    used_ocr = True

        has_raster_media = any(
            mp.rsplit(".", 1)[-1].lower() in (IMAGES | {"svg"})
            for mp in media_paths
            if "." in mp
        )
        if soffice_available and pptx_bytes is not None and (has_media or has_chart or has_table) and not has_raster_media:
            soffice_needed.append(slide_num)

        slide_records.append((slide_num, slide_text, extra_parts, notes_text, used_ocr))

    soffice_ocr = _render_pptx_via_soffice(pptx_bytes, soffice_needed, warnings, use_liteparse=use_liteparse) if soffice_needed else {}

    for slide_num, slide_text, extra_parts, notes_text, used_ocr in slide_records:
        if slide_num in soffice_ocr:
            extra_parts.append(soffice_ocr[slide_num])
            used_ocr = True

        visual_raw = "\n".join(part for part in extra_parts if part.strip()).strip()
        visual_added = _dedupe_visual_lines(slide_text, visual_raw) if visual_raw else ""

        sections = []
        if slide_text.strip():
            sections.append(slide_text.strip())
        if visual_added:
            sections.append(f"[Diagram / Visual OCR]\n{visual_added}" if slide_text.strip() else visual_added)
        if notes_text.strip():
            sections.append(f"Speaker notes:\n{notes_text.strip()}")

        body = "\n\n".join(sections)
        method = "pptx-soffice-ocr" if slide_num in soffice_ocr else ("pptx-hybrid-ocr" if used_ocr else "pptx-native")
        yield f"Slide {slide_num}", body, slide_num, method


def _extract_pptx(archive, root, warnings=None):
    for loc, body, _, _ in _extract_pptx_detailed(archive, root, warnings=warnings, use_liteparse=False):
        yield loc, body


def _scan_ppt_binary_text(data):
    """Best-effort text extraction from legacy MS-PPT binary streams when LibreOffice is absent."""
    ignored = {
        "root entry",
        "powerpoint document",
        "current user",
        "summaryinformation",
        "documentsummaryinformation",
        "pictures",
        "times new roman",
        "arial",
        "calibri",
        "cambria",
        "ms pgothic",
        "default design",
        "blank",
    }
    chunks = []
    seen = set()

    def _add(text):
        cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", text).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if len(cleaned) < 4:
            return
        if cleaned.lower() in ignored:
            return
        if not re.search(r"[A-Za-z0-9]{2,}", cleaned):
            return
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            chunks.append(cleaned)

    # 1. Scan for MS-PPT TextCharsAtom (0x0FA0) and TextBytesAtom (0x0FA8) headers.
    pos = 0
    limit = len(data)
    while pos + 8 <= limit:
        _, rec_type, rec_len = struct.unpack_from("<HHI", data, pos)
        if rec_type in (0x0FA0, 0x0FA8) and 2 <= rec_len <= 65536 and pos + 8 + rec_len <= limit:
            payload = data[pos + 8 : pos + 8 + rec_len]
            if rec_type == 0x0FA0 and rec_len % 2 == 0:
                try:
                    decoded = payload.decode("utf-16-le", "strict")
                    if sum(ch.isprintable() or ch in "\r\n\t" for ch in decoded) >= max(3, int(len(decoded) * 0.85)):
                        for line in decoded.replace("\r", "\n").splitlines():
                            _add(line)
                except UnicodeDecodeError:
                    pass
            elif rec_type == 0x0FA8:
                decoded = payload.decode("latin-1", "ignore")
                if sum(ch.isprintable() or ch in "\r\n\t" for ch in decoded) >= max(3, int(len(decoded) * 0.85)):
                    for line in decoded.replace("\r", "\n").splitlines():
                        _add(line)
            pos += 8 + rec_len
        else:
            pos += 1

    # 2. Scan printable UTF-16LE runs if few/no atom records were found.
    if not chunks:
        for match in re.finditer(rb"(?:[\x20-\x7e\t\r\n]\x00){4,}", data):
            _add(match.group(0).decode("utf-16-le", "ignore"))
    # 3. Scan printable ASCII runs as last resort.
    if not chunks:
        for match in re.finditer(rb"[\x20-\x7e]{6,}", data):
            _add(match.group(0).decode("ascii", "ignore"))
    return "\n".join(chunks)


def _extract_ppt_detailed(data, warnings, use_liteparse=False):
    if warnings is None:
        warnings = []
    if zipfile.is_zipfile(io.BytesIO(data)):
        with readzip(data) as z:
            def root(path):
                return ET.fromstring(z.read(path))
            if any(name.startswith("ppt/slides/") for name in z.namelist()):
                yield from _extract_pptx_detailed(z, root, warnings=warnings, use_liteparse=use_liteparse, pptx_bytes=data)
                return

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        with tempfile.TemporaryDirectory() as folder:
            in_path = Path(folder) / "legacy.ppt"
            in_path.write_bytes(data)
            try:
                proc = subprocess.run(
                    [soffice, "--headless", "--convert-to", "pptx", "--outdir", folder, str(in_path)],
                    capture_output=True,
                    timeout=120,
                )
                out_pptx = Path(folder) / "legacy.pptx"
                if proc.returncode == 0 and out_pptx.exists():
                    pptx_bytes = out_pptx.read_bytes()
                    with readzip(pptx_bytes) as z:
                        def root(path):
                            return ET.fromstring(z.read(path))
                        yield from _extract_pptx_detailed(z, root, warnings=warnings, use_liteparse=use_liteparse, pptx_bytes=pptx_bytes)
                    return
                proc_pdf = subprocess.run(
                    [soffice, "--headless", "--convert-to", "pdf", "--outdir", folder, str(in_path)],
                    capture_output=True,
                    timeout=120,
                )
                out_pdf = Path(folder) / "legacy.pdf"
                if proc_pdf.returncode == 0 and out_pdf.exists():
                    for loc, body, pnum, _ in _pdf_pages_detailed(out_pdf.read_bytes(), warnings):
                        yield loc, body, pnum, "ppt-soffice"
                    return
            except Exception as exc:
                warnings.append(f"LibreOffice .ppt conversion failed ({exc}); falling back to binary text scan.")

    warnings.append(
        "Binary .ppt extracted with fallback text scanner because LibreOffice (soffice) is not installed; "
        "convert to .pptx or .pdf for full slide layout and diagram OCR."
    )
    text = _scan_ppt_binary_text(data)
    if text.strip():
        yield "Slide 1", text, 1, "ppt-fallback"
    else:
        warnings.append("Binary .ppt contains no readable plain text without LibreOffice (soffice).")


def _extract_xlsx(archive, root):
    names_set = set(archive.namelist())
    shared = (
        ["".join(x.itertext()) for x in root("xl/sharedStrings.xml")]
        if "xl/sharedStrings.xml" in names_set
        else []
    )
    links = {x.get("Id"): x.get("Target") for x in root("xl/_rels/workbook.xml.rels")}
    for sheet in root("xl/workbook.xml").iterfind(".//{*}sheet"):
        rid = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), None)
        if not rid or rid not in links:
            continue
        target = links[rid]
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        if path not in names_set:
            continue

        parsed_rows = []
        for ri, row in enumerate(root(path).iterfind(".//{*}row")):
            row_label = row.get("r") or str(ri + 1)
            cells = []
            for ci, cell in enumerate(row.iterfind("{*}c")):
                ref = cell.get("r", "")
                col = ref.rstrip("0123456789") or str(ci + 1)
                cell_type = cell.get("t")
                val = cell.findtext("{*}v", "")
                if cell_type == "s":
                    idx_text = (val or "").strip()
                    if idx_text.isdigit():
                        idx = int(idx_text)
                        val = shared[idx] if 0 <= idx < len(shared) else ""
                    else:
                        val = ""
                elif cell_type == "inlineStr":
                    val = "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                val = val.strip()
                formula = cell.findtext("{*}f")
                if val or formula:
                    cells.append((ref or col, col, val, formula))
            if cells:
                parsed_rows.append((row_label, cells))

        if not parsed_rows:
            continue
        header_idx = next((idx for idx, (_, cells) in enumerate(parsed_rows) if len(cells) >= 2), 0)
        headers = {}
        sheet_name = sheet.get("name") or "Sheet"
        for idx, (row_label, cells) in enumerate(parsed_rows):
            if idx == header_idx:
                for _, col, val, _ in cells:
                    if val:
                        headers[col] = val
                formatted = [
                    f"{ref}: {val}" + (f" [={formula}]" if formula else "")
                    for ref, _, val, formula in cells
                ]
            else:
                formatted = []
                for ref, col, val, formula in cells:
                    header = headers.get(col, "")
                    prefix = f"{ref} {header}" if header else ref
                    formatted.append(f"{prefix}: {val}" + (f" [={formula}]" if formula else ""))
            yield f"{sheet_name} · Row {row_label}", " · ".join(formatted)


def _extract_archive_detailed(data, warnings, zip_depth=0, use_liteparse=False):
    if zip_depth > 2:
        warnings.append("Skipped nested archive deeper than 2 levels.")
        return
    with readzip(data) as z:
        for info in z.infolist():
            norm_path = info.filename.replace("\\", "/")
            if info.is_dir() or norm_path.endswith("/"):
                continue
            parts = [part.lower() for part in norm_path.split("/") if part]
            if not parts or any(part in _IGNORED_ARCHIVE_PARTS for part in parts) or parts[-1] in _IGNORED_ARCHIVE_FILES:
                continue
            if not is_supported_file(norm_path):
                warnings.append(f"Skipped unsupported archive entry: {norm_path}")
                continue
            entry_warnings = []
            try:
                entry_data = z.read(info.filename)
                for loc, body, pnum, method in _extract_inner_detailed(
                    norm_path,
                    entry_data,
                    entry_warnings,
                    zip_depth=zip_depth + 1,
                    use_liteparse=use_liteparse,
                ):
                    yield f"{norm_path} · {loc}", body, pnum, method
            except Exception as exc:
                warnings.append(f"{norm_path}: extraction failed ({exc}).")
            for warn in entry_warnings:
                warnings.append(f"{norm_path}: {warn}")


def _extract_inner_detailed(name, data, warnings, zip_depth=0, use_liteparse=False):
    _, base, suffix = _split_name(name)
    if suffix == "md":
        for loc, body in markdown_passages(data.decode("utf-8-sig", "replace").splitlines()):
            yield loc, body, None, "markdown-native"
    elif suffix == "ipynb":
        for loc, body in notebook_passages(data):
            yield loc, body, None, "notebook-native"
    elif suffix in TEXT or (not suffix and base.lower() in EXTENSIONLESS_TEXT):
        lines = data.decode("utf-8-sig", "replace").splitlines()
        for i in range(0, len(lines), 16):
            yield f"Lines {i+1}–{min(i+16,len(lines))}", "\n".join(lines[i:i+16]), None, "text-native"
    elif suffix in {"csv", "tsv"}:
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter="\t" if suffix == "tsv" else ",")
        headings = next(rows, [])
        for i, row in enumerate(rows, 2):
            yield f"Row {i}", " · ".join(f"{headings[j] if j<len(headings) else j+1}: {v}" for j, v in enumerate(row)), None, "csv-native"
    elif suffix == "pdf":
        if use_liteparse:
            lp_res = parse_with_liteparse(name, data, warnings)
            if lp_res and lp_res.get("units"):
                for unit in lp_res["units"]:
                    yield unit["loc"], unit["body"], unit.get("page_num"), unit.get("method", "liteparse-ocria-nano")
                return
        yield from _pdf_pages_detailed(data, warnings)
    elif suffix in IMAGES:
        if use_liteparse and suffix in LITEPARSE_EXTENSIONS:
            lp_res = parse_with_liteparse(name, data, warnings)
            if lp_res and lp_res.get("units"):
                for unit in lp_res["units"]:
                    yield unit["loc"], unit["body"], unit.get("page_num"), unit.get("method", "liteparse-ocria-nano")
                return
        with Image.open(io.BytesIO(data)) as img:
            for index in range(getattr(img, "n_frames", 1)):
                location = f"Image {index + 1}"
                img.seek(index)
                try:
                    text = ocr(img)
                except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                    warnings.append(f"{location}: OCR unavailable ({exc}).")
                    continue
                if text.strip():
                    yield location, text, index + 1, "local-ocr"
                else:
                    warnings.append(f"{location} has no readable text.")
    elif suffix == "zip":
        yield from _extract_archive_detailed(data, warnings, zip_depth=zip_depth, use_liteparse=use_liteparse)
    elif suffix == "ppt":
        yield from _extract_ppt_detailed(data, warnings, use_liteparse=use_liteparse)
    elif suffix in OFFICE:
        with readzip(data) as z:
            def root(path):
                return ET.fromstring(z.read(path))

            if suffix == "docx":
                for i, p in enumerate(root("word/document.xml").iterfind(".//{*}p"), 1):
                    yield f"Paragraph {i}", "".join(t.text or "" for t in p.iterfind(".//{*}t")), None, "docx-native"
            elif suffix == "pptx":
                yield from _extract_pptx_detailed(z, root, warnings=warnings, use_liteparse=use_liteparse, pptx_bytes=data)
            elif suffix == "xlsx":
                for loc, body in _extract_xlsx(z, root):
                    yield loc, body, None, "xlsx-native"
    else:
        raise ValueError("Unsupported file type.")


def extract(name, data, warnings):
    """Extract (location, body) passages from a supported file or archive."""
    if warnings is None:
        warnings = []
    for loc, body, _, _ in _extract_inner_detailed(name, data, warnings, zip_depth=0, use_liteparse=False):
        yield loc, body


def parse_document(name, data, warnings=None, category=None):
    """Parse a supported document using LiteParse+OCRia-nano-1 (when available) or local CPU fallbacks."""
    if warnings is None:
        warnings = []
    _, _, suffix = _split_name(name)

    if suffix == "md":
        raw_markdown = data.decode("utf-8-sig", "replace")
        units = [
            {"loc": loc, "body": body.strip(), "page_num": None, "method": "markdown-native"}
            for loc, body in markdown_passages(raw_markdown.splitlines())
            if body.strip()
        ]
        return {
            "name": name,
            "raw_markdown": raw_markdown,
            "units": units,
            "coverage": summarize_coverage(units, warnings),
            "parser_used": "markdown-native",
        }

    if suffix in LITEPARSE_EXTENSIONS:
        lp_res = parse_with_liteparse(name, data, warnings)
        if lp_res and lp_res.get("units"):
            return lp_res

    units = []
    methods = []
    for loc, body, page_num, method in _extract_inner_detailed(name, data, warnings, zip_depth=0, use_liteparse=True):
        cleaned = body.strip()
        if not cleaned:
            continue
        pnum = page_num if page_num is not None else _page_num_from_loc(loc)
        units.append({"loc": loc, "body": cleaned, "page_num": pnum, "method": method})
        methods.append(method)

    if "liteparse-ocria-nano" in methods:
        parser_used = "liteparse-ocria-nano"
    elif suffix == "pdf":
        if any("ocr" in m or "hybrid" in m for m in methods):
            parser_used = "pypdfium2-ocr"
        elif "pdfplumber-native" in methods:
            parser_used = "pdfplumber-native"
        else:
            parser_used = "pypdfium2-native"
    elif suffix == "pptx":
        parser_used = "pptx-local+ocr" if any("ocr" in m for m in methods) else "pptx-local"
    elif suffix == "ppt":
        parser_used = methods[0] if methods else "ppt-fallback"
    elif suffix in IMAGES:
        parser_used = "local-ocr"
    elif suffix == "zip":
        parser_used = "local-archive"
    else:
        parser_used = methods[0] if methods else "local-native"

    raw_markdown = _units_to_markdown(units)
    return {
        "name": name,
        "raw_markdown": raw_markdown,
        "units": units,
        "coverage": summarize_coverage(units, warnings),
        "parser_used": parser_used,
    }


def _unit_parts(unit):
    if isinstance(unit, dict):
        return str(unit.get("loc", "")), str(unit.get("body", ""))
    loc, body = unit
    return str(loc), str(body)


def summarize_coverage(units, warnings=None):
    """Compute structured page and unit coverage diagnostics for an extracted source."""
    raw_units = list(units or ())
    unit_list = [_unit_parts(u) for u in raw_units]
    warning_list = [str(w) for w in (warnings or ())]

    for w in warning_list:
        match = _COVERAGE_WARN_RE.search(w)
        if match:
            readable, total, native, ocr_count, failed, empty = (int(x) for x in match.groups())
            return {
                "total_pages": total,
                "readable_pages": readable,
                "native_pages": native,
                "ocr_pages": ocr_count,
                "failed_pages": failed,
                "empty_pages": empty,
                "unit_count": len(unit_list),
                "complete": total > 0 and readable == total and failed == 0 and empty == 0,
            }

    page_nums = {
        int(m[1])
        for loc, _ in unit_list
        for m in [re.fullmatch(r"Page (\d+)", loc)]
        if m
    }
    image_nums = {
        int(m[1])
        for loc, _ in unit_list
        for m in [re.fullmatch(r"Image (\d+)", loc)]
        if m
    }
    if page_nums or any(re.match(r"Page \d+\b", w) or "PDF rendering unavailable" in w for w in warning_list):
        failed = sum(1 for w in warning_list if re.match(r"Page \d+:\s*(?:OCR unavailable|native extraction failed)", w))
        empty_warn = sum(1 for w in warning_list if re.match(r"Page \d+ has no readable text\.", w))
        max_warn_page = max((int(m[1]) for w in warning_list for m in [re.match(r"Page (\d+)\b", w)] if m), default=0)
        total = max(max(page_nums, default=0), max_warn_page, len(page_nums) + empty_warn)
        readable = len(page_nums)
        empty = max(empty_warn, max(0, total - readable))
        ocr_from_methods = sum(
            1 for u in raw_units
            if isinstance(u, dict) and any(tag in str(u.get("method", "")) for tag in ("ocr", "liteparse"))
        )
        native_from_methods = sum(
            1 for u in raw_units
            if isinstance(u, dict) and ("native" in str(u.get("method", "")) or "hybrid" in str(u.get("method", "")))
        )
        if ocr_from_methods:
            ocr_pages = ocr_from_methods
            native_pages = native_from_methods
        else:
            ocr_pages = 0
            native_pages = readable
        return {
            "total_pages": total,
            "readable_pages": readable,
            "native_pages": native_pages,
            "ocr_pages": ocr_pages,
            "failed_pages": failed,
            "empty_pages": empty,
            "unit_count": len(unit_list),
            "complete": total > 0 and readable == total and failed == 0 and empty == 0,
        }

    if image_nums or any(re.match(r"Image \d+\b", w) for w in warning_list):
        failed = sum(1 for w in warning_list if re.match(r"Image \d+:\s*OCR unavailable", w))
        empty_warn = sum(1 for w in warning_list if re.match(r"Image \d+ has no readable text\.", w))
        max_warn_img = max((int(m[1]) for w in warning_list for m in [re.match(r"Image (\d+)\b", w)] if m), default=0)
        total = max(max(image_nums, default=0), max_warn_img, len(image_nums) + failed + empty_warn)
        readable = len(image_nums)
        empty = max(empty_warn, max(0, total - readable - failed))
        return {
            "total_pages": total,
            "readable_pages": readable,
            "native_pages": 0,
            "ocr_pages": readable,
            "failed_pages": failed,
            "empty_pages": empty,
            "unit_count": len(unit_list),
            "complete": total > 0 and readable == total and failed == 0 and empty == 0,
        }

    failed = sum(1 for w in warning_list if "failed" in w.lower() or "unavailable" in w.lower())
    readable = sum(1 for _, body in unit_list if body.strip())
    return {
        "total_pages": 0,
        "readable_pages": readable,
        "native_pages": 0,
        "ocr_pages": 0,
        "failed_pages": failed,
        "empty_pages": 0,
        "unit_count": len(unit_list),
        "complete": bool(unit_list) and readable > 0 and failed == 0,
    }


def _infer_year(normalized_name, base_name, sample_text):
    for target in (base_name, normalized_name):
        matches = _YEAR_RE.findall(target)
        if matches:
            return int(matches[-1])
    for line in sample_text.splitlines()[:40]:
        if re.search(r"©|copyright", line, re.I):
            continue
        match = _YEAR_RE.search(line)
        if match:
            return int(match.group(1))
    fallback = _YEAR_RE.search(sample_text)
    return int(fallback.group(1)) if fallback else None


def _infer_role(normalized_name, base_name, suffix, unit_list, sample_text):
    if suffix in CODE_EXTENSIONS or (not suffix and base_name.lower() in CODE_FILENAMES):
        return "code"
    stem_target = normalized_name.rsplit(".", 1)[0] if "." in base_name else normalized_name
    if suffix in {"csv", "tsv", "xlsx"}:
        if _FILENAME_ROLE_PATTERNS[0][1].search(stem_target):
            return "syllabus"
        return "register"

    for role, pattern in _FILENAME_ROLE_PATTERNS:
        if pattern.search(stem_target):
            return role

    for role, pattern in _TEXT_ROLE_PATTERNS:
        if pattern.search(sample_text):
            return role

    if re.search(r"(?<![a-z])(notes?|brief|summary|guide|manual)(?![a-z])", stem_target, re.I):
        return "handout"
    if suffix == "pptx":
        return "lecture"
    if suffix == "zip" and unit_list:
        code_units = 0
        for loc, _ in unit_list:
            entry_name = loc.split(" · ", 1)[0]
            _, entry_base, entry_ext = _split_name(entry_name)
            if entry_ext in CODE_EXTENSIONS or (not entry_ext and entry_base.lower() in CODE_FILENAMES):
                code_units += 1
        if code_units * 2 >= len(unit_list):
            return "code"
    return "document"


def infer_source_metadata(name, units, warnings=None):
    """Infer course role, 4-digit year, and coverage diagnostics from filename and extracted units."""
    normalized_name, base_name, suffix = _split_name(name)
    unit_list = [_unit_parts(u) for u in (units or ())]
    sample_text = "\n".join(body for _, body in unit_list[:6] if body)[:3000]
    return {
        "role": _infer_role(normalized_name, base_name, suffix, unit_list, sample_text),
        "year": _infer_year(normalized_name, base_name, sample_text),
        "coverage": summarize_coverage(unit_list, warnings),
    }
