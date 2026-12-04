"""AI enrichment pass (OpenRouter structured JSON + deterministic offline fallback)."""
import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ingest

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OLLAMA_URL = "http://127.0.0.1:11434/api/chat"

VALID_DOC_TYPES = ("course_handout", "unit_ppt", "practice_question", "pyq", "general")
VALID_QUESTION_TYPES = ("mcq", "short_answer", "numerical", "derivation", "case_study")

CATEGORY_MAP = {
    "course handout": "course_handout",
    "course_handout": "course_handout",
    "handout": "course_handout",
    "syllabus": "course_handout",
    "unit ppt / notes": "unit_ppt",
    "unit ppt": "unit_ppt",
    "unit_ppt": "unit_ppt",
    "ppt": "unit_ppt",
    "lecture": "unit_ppt",
    "notes": "unit_ppt",
    "practice questions": "practice_question",
    "practice_questions": "practice_question",
    "practice question": "practice_question",
    "practice_question": "practice_question",
    "practice_set": "practice_question",
    "practice": "practice_question",
    "tutorial": "practice_question",
    "assignment": "practice_question",
    "pyq": "pyq",
    "pyqs": "pyq",
    "past paper": "pyq",
    "previous year question": "pyq",
    "previous year questions": "pyq",
    "exam": "pyq",
    "auto-detect": "auto",
    "auto": "auto",
    "": "auto",
}

_QUESTION_TYPE_ALIASES = {
    "mcq": "mcq",
    "multiple_choice": "mcq",
    "multiple choice": "mcq",
    "objective": "mcq",
    "short_answer": "short_answer",
    "short answer": "short_answer",
    "short": "short_answer",
    "theory": "short_answer",
    "conceptual": "short_answer",
    "descriptive": "short_answer",
    "essay": "short_answer",
    "numerical": "numerical",
    "numeric": "numerical",
    "calculation": "numerical",
    "problem": "numerical",
    "derivation": "derivation",
    "derive": "derivation",
    "proof": "derivation",
    "case_study": "case_study",
    "case study": "case_study",
    "scenario": "case_study",
    "design": "case_study",
}

_ROMAN_UNITS = {
    "i": 1,
    "ii": 2,
    "iii": 3,
    "iv": 4,
    "v": 5,
    "vi": 6,
    "vii": 7,
    "viii": 8,
    "ix": 9,
    "x": 10,
    "xi": 11,
    "xii": 12,
}

_TOPIC_STOPWORDS = set(
    "a about above across after all along also an and another any are as at be because been before "
    "being below between both but by can cannot case class compare compute consider could course "
    "data define definition derive describe detail details determine diagram different differentiate "
    "discuss do does done during each else end equation equations evaluate example examples explain "
    "false few figure find following for from function given hand handout has have having he her here "
    "his how however i if in include including into is it its just key known learning lecture less "
    "line lines list made make many marks may me mean meaning method methods might module more most "
    "much must my name need no none nor not note notes number obtain of off often on one only onto "
    "or other our out over own page paper part parts per point points practice problem problems proof "
    "prove question questions quiz read reading record records ref reference result results review "
    "role room row rows rule rules same say score section sections see semester set shall she should "
    "show since slide slides solution solutions solve some state step steps study subject such summary "
    "suppose syllabus system table term test text than that the their them then there these they this "
    "those though three through time title to today too topic topics total true tutorial two type types "
    "under unit units unknown up upon use used using value values various very via was we well were "
    "what when where which while who whom why will with without would write year years yes yet you your".split()
)

_UNIT_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*{1,2})?(?:unit|module)\s*[-:#]?\s*(\d+|i{1,3}|iv|vi{0,3}|ix|x|xi|xii)\b"
    r"(?:(?:\s*[:\-–—.]\s*|\s+)([^\n*]+?))?(?:\*{1,2})?\s*$",
    re.IGNORECASE,
)
_INLINE_UNIT_RE = re.compile(
    r"\b(?:unit|module)\s*[-:#]?\s*(\d+|i{1,3}|iv|vi{0,3}|ix|x|xi|xii)\b",
    re.IGNORECASE,
)
_FILENAME_UNIT_RE = re.compile(
    r"(?:^|[\\/_ -])(?:unit|module|u)\s*[-_ ]?0?(\d{1,2})(?=$|[\\/_ .-])",
    re.IGNORECASE,
)
_QUESTION_START_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:"
    r"(?:Question|Q)\s*\.?\s*(\d+(?:\s*\([a-z0-9]+\)|[a-z])?)\s*[:.)\-]?\s+(.*)"
    r"|Problem\s+(\d+(?:\s*\([a-z0-9]+\)|[a-z])?)\s*[:.)\-]\s+(.*)"
    r"|(\d{1,2})\s*[.)]\s+([A-Z\[(].*)"
    r")$",
    re.IGNORECASE,
)
_MARKS_RE = re.compile(
    r"(?:\[\s*|\(\s*|marks?\s*[:\-]\s*|\bmax\.?\s*marks?\s*[:\-]\s*)(\d+(?:\.\d+)?)\s*(?:marks?|pts?|points?|m\b)\s*(?:\]|\))?",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)")
_PART_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:part|section)\s+([a-z0-9ivx]+)(?:\b.*)?$",
    re.IGNORECASE,
)


def normalize_category(category):
    """Map an upload category label or slug to a canonical doc_type or 'auto'."""
    if category is None:
        return "auto"
    cleaned = " ".join(str(category).strip().lower().split())
    return CATEGORY_MAP.get(cleaned, cleaned if cleaned in VALID_DOC_TYPES else "auto")


def _parse_unit_token(token):
    tok = (token or "").strip().lower()
    if tok.isdigit():
        num = int(tok)
        return num if 1 <= num <= 30 else None
    return _ROMAN_UNITS.get(tok)


def _clean_topic(raw):
    text = re.sub(r"^[#*\-\u2022\s]+|[#*\s.,;:!?()\[\]]+$", "", str(raw or ""))
    text = " ".join(text.split()).lower()
    if not text or len(text) < 2 or len(text) > 65:
        return ""
    if text in _TOPIC_STOPWORDS or text.isdigit():
        return ""
    words = [w for w in re.findall(r"[a-z0-9+#.-]+", text) if w]
    if not words or all(w in _TOPIC_STOPWORDS for w in words):
        return ""
    return text


def _dedupe_topics(candidates, limit=8):
    out = []
    seen = set()
    for item in candidates:
        cleaned = _clean_topic(item)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        out.append(cleaned)
        if len(out) >= limit:
            break
    return out


def _coerce_parsed_doc(name, parsed_doc):
    if isinstance(parsed_doc, dict):
        raw_units = parsed_doc.get("units") or []
        units = []
        for idx, item in enumerate(raw_units, 1):
            if isinstance(item, dict):
                body = str(item.get("body", "")).strip()
                if not body:
                    continue
                units.append({
                    "loc": str(item.get("loc") or f"Section {idx}"),
                    "body": body,
                    "page_num": item.get("page_num"),
                    "method": str(item.get("method") or "native"),
                })
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                body = str(item[1]).strip()
                if body:
                    units.append({
                        "loc": str(item[0]),
                        "body": body,
                        "page_num": None,
                        "method": "native",
                    })
        raw_markdown = str(parsed_doc.get("raw_markdown") or "").strip()
        if not raw_markdown and units:
            raw_markdown = "\n\n".join(u["body"] for u in units)
        return {
            "name": str(parsed_doc.get("name") or name),
            "raw_markdown": raw_markdown,
            "units": units,
            "coverage": parsed_doc.get("coverage") or {},
            "parser_used": str(parsed_doc.get("parser_used") or "unknown"),
        }
    if isinstance(parsed_doc, str):
        text = parsed_doc.strip()
        units = [{"loc": "Lines 1-1", "body": text, "page_num": None, "method": "text-native"}] if text else []
        return {"name": name, "raw_markdown": text, "units": units, "coverage": {}, "parser_used": "text"}
    if isinstance(parsed_doc, (list, tuple)):
        units = []
        for idx, item in enumerate(parsed_doc, 1):
            if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).strip():
                units.append({"loc": str(item[0]), "body": str(item[1]).strip(), "page_num": None, "method": "native"})
        raw_markdown = "\n\n".join(u["body"] for u in units)
        return {"name": name, "raw_markdown": raw_markdown, "units": units, "coverage": {}, "parser_used": "native"}
    return {"name": name, "raw_markdown": "", "units": [], "coverage": {}, "parser_used": "empty"}


def _infer_course_name(name, text):
    for line in (text or "").splitlines()[:20]:
        cleaned = re.sub(r"^#{1,6}\s*", "", line).strip()
        if not cleaned:
            continue
        m = re.match(r"^(?:course(?:\s+name|\s+title)?\s*[:\-]\s*)(.+)$", cleaned, re.I)
        if m:
            return m.group(1).strip()[:100]
        code_m = re.match(r"^([A-Z]{2,5}\s*-?\s*\d{3,4}(?:\s*[:\-–]\s*[^\n]{3,70})?)$", cleaned)
        if code_m:
            return code_m.group(1).strip()[:100]
        code_inline = re.search(r"\b([A-Z]{2,5}\s*-?\s*\d{3,4})\b\s*[:\-–]?\s*([A-Za-z][A-Za-z0-9 &,/]{3,60})?", cleaned)
        if code_inline and not re.search(r"\b(page|slide|total|marks|room|lot)\b", cleaned, re.I):
            code = code_inline.group(1).replace("  ", " ").strip()
            title = (code_inline.group(2) or "").strip()
            return f"{code}: {title}".strip(": ")[:100] if title else code
    stem = os.path.basename((name or "").replace("\\", "/")).rsplit(".", 1)[0]
    code_fn = re.search(r"\b([A-Z]{2,5}[-_ ]?\d{3,4})\b", stem)
    if code_fn:
        return code_fn.group(1).replace("_", " ").strip()
    return ""


def _infer_exam_year(name, text):
    for target in (name or "", (text or "")[:1500]):
        matches = _YEAR_RE.findall(target)
        if matches:
            return int(matches[-1])
    return None


def _split_topic_phrases(line):
    stripped = re.sub(r"^\s*(?:[-*•]+|\d+[.)])\s*", "", line).strip()
    stripped = re.sub(r"^(?:topics?|contents?|syllabus|key\s+concepts?|keywords?)\s*[:\-]\s*", "", stripped, flags=re.I)
    if not stripped:
        return []
    parts = re.split(r"[,;|/•]+|\s+-\s+", stripped)
    return [p.strip() for p in parts if p.strip()]


def extract_syllabus_units(text_or_units):
    """Extract (course_name, syllabus_units) from Course Handout text or parsed units."""
    if isinstance(text_or_units, dict):
        text = str(text_or_units.get("raw_markdown") or "")
        if not text and text_or_units.get("units"):
            text = "\n\n".join(str(u.get("body", "")) for u in text_or_units["units"])
    elif isinstance(text_or_units, (list, tuple)):
        text = "\n\n".join(str(u["body"] if isinstance(u, dict) else u[1]) for u in text_or_units)
    else:
        text = str(text_or_units or "")

    course_name = _infer_course_name("", text)
    units_by_num = {}
    current_num = None
    body_lines = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _UNIT_HEADING_RE.match(line)
        if m:
            num = _parse_unit_token(m.group(1))
            title = re.sub(r"[*_`#]+", "", m.group(2) or "").strip(" :.-–—")
            if num is not None:
                current_num = num
                if num not in units_by_num:
                    units_by_num[num] = {"unit_number": num, "unit_title": (title or f"Unit {num}")[:120], "topics": [], "summary": ""}
                    body_lines[num] = []
                continue
        if current_num is not None:
            if re.match(r"^#{1,2}\s+(?!unit|module)", line, re.I) and len(body_lines.get(current_num, [])) >= 1:
                # Stop appending into unit if a separate top-level non-unit heading begins.
                if re.search(r"\b(grading|evaluation|textbook|reference|policy|schedule|outcome)\b", line, re.I):
                    current_num = None
                    continue
            body_lines[current_num].append(line)

    result = []
    for num in sorted(units_by_num):
        entry = units_by_num[num]
        lines = body_lines.get(num, [])
        topic_candidates = [entry["unit_title"]]
        for line in lines:
            topic_candidates.extend(_split_topic_phrases(line))
        entry["topics"] = _dedupe_topics(topic_candidates, limit=12)
        summary_src = " ".join(lines)[:160].strip()
        entry["summary"] = summary_src or f"Unit {num}: {entry['unit_title']}"
        result.append(entry)
    return course_name, result


def _normalize_syllabus_context(syllabus_context):
    """Normalize arbitrary syllabus_context input into (course_name, list[unit_dict])."""
    if not syllabus_context:
        return "", []
    if isinstance(syllabus_context, str):
        return extract_syllabus_units(syllabus_context)
    course_name = ""
    raw_units = []
    if isinstance(syllabus_context, dict):
        course_name = str(syllabus_context.get("course_name") or "").strip()
        raw_units = syllabus_context.get("syllabus_units") or syllabus_context.get("units") or []
    elif isinstance(syllabus_context, (list, tuple)):
        raw_units = list(syllabus_context)

    normalized = []
    seen_nums = set()
    for item in raw_units:
        if not isinstance(item, dict):
            continue
        num = item.get("unit_number")
        if isinstance(num, str) and num.strip().isdigit():
            num = int(num.strip())
        if not isinstance(num, int) or isinstance(num, bool):
            continue
        if num in seen_nums:
            continue
        seen_nums.add(num)
        title = str(item.get("unit_title") or f"Unit {num}").strip()
        topics = _dedupe_topics([title, *(item.get("topics") or [])], limit=14)
        normalized.append({
            "unit_number": num,
            "unit_title": title,
            "topics": topics,
            "summary": str(item.get("summary") or title).strip()[:160],
        })
    normalized.sort(key=lambda u: u["unit_number"])
    return course_name, normalized


def _infer_doc_type(name, raw_markdown, units):
    norm_name = (name or "").replace("\\", "/").lower()
    base = norm_name.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    ext = base.rsplit(".", 1)[-1] if "." in base else ""
    sample = (raw_markdown or "")[:3000]
    sample_low = sample.lower()

    if re.search(r"(?<![a-z])(pyq|past[-_ ]?paper|question[-_ ]?paper|end[-_ ]?sem|mid[-_ ]?sem|mid[-_ ]?term|final[-_ ]?exam|exam)(?![a-z])", stem):
        return "pyq"
    if re.search(r"(?<![a-z])(syllabus|course[-_ ]?handout|handout|course[-_ ]?outline|curriculum|lesson[-_ ]?plan)(?![a-z])", stem):
        return "course_handout"
    if re.search(r"(?<![a-z])(practice|tutorial|tut[-_ ]?\d*|worksheet|problem[-_ ]?set|pset|assignment|hw[-_ ]?\d*)(?![a-z])", stem):
        return "practice_question"
    if ext in {"ppt", "pptx"} or re.search(r"(?<![a-z])(lecture|lec[-_ ]?\d*|slides?|unit[-_ ]?\d+[-_ ]?(?:ppt|notes?|slides?))(?![a-z])", stem):
        return "unit_ppt"

    if re.search(r"\b(previous\s+year\s+questions?|end\s+semester\s+exam|mid\s+semester\s+exam|total\s+marks|max\.?\s+marks|time\s+allowed|answer\s+all\s+questions)\b", sample_low):
        return "pyq"
    _, syllabus_units = extract_syllabus_units(sample)
    if len(syllabus_units) >= 2 and re.search(r"\b(course\s+handout|course\s+outline|syllabus|learning\s+outcomes|course\s+objectives|textbook|grading)\b", sample_low):
        return "course_handout"
    if re.search(r"\b(practice\s+questions?|practice\s+set|tutorial\s+sheet|problem\s+set|worksheet)\b", sample_low):
        return "practice_question"
    if re.search(r"\b(lecture\s+\d+|lecture\s+notes|learning\s+objectives|slide\s+\d+)\b", sample_low):
        return "unit_ppt"
    if re.search(r"(?<![a-z])notes?(?![a-z])", stem) and (_INLINE_UNIT_RE.search(sample) or _FILENAME_UNIT_RE.search(stem)):
        return "unit_ppt"

    q_hits = sum(1 for line in sample.splitlines() if _QUESTION_START_RE.match(line))
    if q_hits >= 2:
        return "pyq" if _infer_exam_year(name, sample) else "practice_question"
    if len(syllabus_units) >= 2:
        return "course_handout"
    if _FILENAME_UNIT_RE.search(stem):
        return "unit_ppt"
    return "general"


def _extract_topics_from_text(text, syllabus_units=None, limit=8):
    candidates = []
    for line in (text or "").splitlines():
        h_m = re.match(r"^\s*#{1,6}\s+(.+)$", line)
        if h_m:
            heading = re.sub(r"^(?:unit|module)\s*\d+\s*[:\-–—.]?\s*", "", h_m.group(1), flags=re.I)
            candidates.extend(_split_topic_phrases(heading))
        for bold_m in re.finditer(r"\*\*([^*]{3,55})\*\*", line):
            candidates.append(bold_m.group(1))
        for label_m in re.finditer(r"\b(?:topics?|keywords?|concepts?)\s*:\s*([^\n]+)", line, re.I):
            candidates.extend(_split_topic_phrases(label_m.group(1)))

    low_text = (text or "").lower()
    if syllabus_units:
        for unit in syllabus_units:
            for topic in unit.get("topics") or ():
                t_low = str(topic).lower().strip()
                if len(t_low) >= 3 and re.search(r"(?<!\w)" + re.escape(t_low) + r"(?!\w)", low_text):
                    candidates.append(t_low)

    # Extract meaningful capitalized technical terms / acronyms and multi-word terms.
    for acronym in re.findall(r"\b[A-Z][A-Z0-9-]{1,10}\b", text or ""):
        if acronym.lower() not in _TOPIC_STOPWORDS and not re.fullmatch(r"Q\d+", acronym):
            candidates.append(acronym.lower())
    for phrase in re.findall(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})\b", text or ""):
        candidates.append(phrase)

    # Fallback frequent meaningful tokens if few structured topics found.
    tokens = re.findall(r"\b[a-z][a-z0-9-]{2,}\b", low_text)
    freq = {}
    for tok in tokens:
        if tok in _TOPIC_STOPWORDS or tok.isdigit():
            continue
        freq[tok] = freq.get(tok, 0) + 1
    for tok, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0])):
        candidates.append(tok)

    return _dedupe_topics(candidates, limit=limit)


def _match_unit(text, loc="", name="", syllabus_units=None, fallback_unit=None):
    """Resolve (unit_number, unit_title) from explicit markers, filename, or syllabus overlap."""
    syllabus_map = {u["unit_number"]: u["unit_title"] for u in (syllabus_units or ())}

    for target in (loc or "", text or ""):
        m = _INLINE_UNIT_RE.search(target)
        if m:
            num = _parse_unit_token(m.group(1))
            if num is not None:
                title = syllabus_map.get(num, "")
                if not title:
                    hm = _UNIT_HEADING_RE.search(target)
                    if hm and _parse_unit_token(hm.group(1)) == num:
                        title = hm.group(2).strip(" :.-–—")
                return num, title

    if name:
        stem = os.path.basename(name.replace("\\", "/")).rsplit(".", 1)[0]
        fm = _FILENAME_UNIT_RE.search(stem)
        if fm:
            num = int(fm.group(1))
            return num, syllabus_map.get(num, "")

    if fallback_unit is not None:
        return fallback_unit, syllabus_map.get(fallback_unit, "")

    if syllabus_units and (text or "").strip():
        low = text.lower()
        text_tokens = {
            t for t in re.findall(r"[a-z0-9]+", low)
            if len(t) >= 3 and t not in _TOPIC_STOPWORDS
        }
        best_num = None
        best_score = 0.0
        for unit in syllabus_units:
            score = 0.0
            u_title = (unit.get("unit_title") or "").lower()
            if u_title and len(u_title) >= 4 and u_title in low:
                score += 6.0
            for topic in unit.get("topics") or ():
                t_low = str(topic).lower().strip()
                if len(t_low) >= 3 and re.search(r"(?<!\w)" + re.escape(t_low) + r"(?!\w)", low):
                    score += 4.0 if " " in t_low else 2.5
            unit_tokens = {
                t for t in re.findall(r"[a-z0-9]+", u_title + " " + " ".join(unit.get("topics") or ()))
                if len(t) >= 3 and t not in _TOPIC_STOPWORDS
            }
            shared = text_tokens & unit_tokens
            score += 1.2 * len(shared)
            if score > best_score:
                best_score = score
                best_num = unit["unit_number"]
        if best_num is not None and best_score >= 2.0:
            return best_num, syllabus_map.get(best_num, "")

    return None, ""


def _detect_question_type(text):
    low = (text or "").lower()
    if (
        (re.search(r"(?:^|\s)\(?a\)\s+\S", low) and re.search(r"(?:^|\s)\(?b\)\s+\S", low))
        or re.search(r"\b(multiple\s+choice|choose\s+the\s+correct|select\s+the\s+correct)\b", low)
    ):
        return "mcq"
    if re.search(r"\b(derive|prove|show\s+that|deduce|obtain\s+an\s+expression|establish\s+the\s+(?:relation|formula))\b", low):
        return "derivation"
    if re.search(r"\b(case\s+study|scenario|suppose\s+a|consider\s+a\s+company|read\s+the\s+following|analyze\s+how|architect\s+a|design\s+a\s+system)\b", low):
        return "case_study"
    if re.search(r"\b(calculate|compute|evaluate|find\s+the|determine\s+the|solve\s+for|how\s+many)\b", low) and re.search(r"\d", low):
        return "numerical"
    return "short_answer"


def _extract_marks(text):
    matches = _MARKS_RE.findall(text or "")
    if not matches:
        return None
    raw = matches[-1]
    val = float(raw)
    return int(val) if val.is_integer() else val


def _make_summary_tag(text, prefix="", max_len=100):
    lines = [re.sub(r"^#{1,6}\s*", "", ln).strip() for ln in (text or "").splitlines() if ln.strip()]
    snippet = " ".join(lines)[:max_len].strip()
    if len(" ".join(lines)) > max_len and " " in snippet:
        snippet = snippet.rsplit(" ", 1)[0].rstrip(".,;:") + "..."
    if prefix and snippet:
        combined = f"{prefix} · {snippet}"
        return combined[:max_len]
    return (prefix or snippet or "Document segment")[:max_len]


def _segment_questions(units, raw_markdown, doc_type, course_name, exam_year, syllabus_units, name):
    """Segment numbered/labelled questions cleanly from question papers or practice sets."""
    if doc_type not in ("practice_question", "pyq"):
        return []

    has_paged_units = any(u.get("page_num") is not None for u in units)
    if not has_paged_units and raw_markdown.strip():
        segments = [("Document", None, raw_markdown)]
    else:
        segments = [(u["loc"], u.get("page_num"), u["body"]) for u in units]

    questions = []
    active_unit = None
    active_part = ""
    doc_unit, _ = _match_unit("", loc="", name=name, syllabus_units=syllabus_units)

    for seg_loc, page_num, seg_text in segments:
        loc_unit, _ = _match_unit("", loc=seg_loc, name="", syllabus_units=None)
        if loc_unit is not None:
            active_unit = loc_unit

        current_q = None
        for line in seg_text.splitlines():
            stripped = line.strip()
            if not stripped:
                if current_q is not None and current_q["lines"] and current_q["lines"][-1] != "":
                    current_q["lines"].append("")
                continue

            um = _UNIT_HEADING_RE.match(stripped)
            if um:
                parsed_u = _parse_unit_token(um.group(1))
                if parsed_u is not None:
                    active_unit = parsed_u
                continue

            pm = _PART_HEADING_RE.match(stripped)
            if pm:
                active_part = f"Part {pm.group(1).upper()}"
                # Do not continue appending previous question across a Part boundary.
                if current_q is not None:
                    questions.append(current_q)
                    current_q = None
                continue

            qm = _QUESTION_START_RE.match(stripped)
            if qm:
                if current_q is not None:
                    questions.append(current_q)
                qnum_raw = qm.group(1) or qm.group(3) or qm.group(5) or str(len(questions) + 1)
                qnum_compact = re.sub(r"\s+", "", qnum_raw)
                qnum_clean = f"Q{qnum_compact}"
                q_loc = seg_loc if has_paged_units else (f"{active_part} / {qnum_clean}" if active_part else qnum_clean)
                current_q = {
                    "question_number": qnum_clean,
                    "loc": q_loc,
                    "page_num": page_num,
                    "unit_hint": active_unit,
                    "lines": [stripped],
                }
            elif current_q is not None:
                if re.match(r"^#{1,6}\s+", stripped):
                    questions.append(current_q)
                    current_q = None
                else:
                    current_q["lines"].append(stripped)

        if current_q is not None:
            questions.append(current_q)

    slug_base = re.sub(r"[^a-z0-9]+", "_", os.path.basename((name or "doc").replace("\\", "/")).lower()).strip("_")[:24] or "doc"
    formatted = []
    for idx, item in enumerate(questions, 1):
        q_text = "\n".join(item["lines"]).strip()
        if len(q_text) < 8:
            continue
        unit_num, unit_title = _match_unit(
            q_text,
            loc=item["loc"],
            name=name,
            syllabus_units=syllabus_units,
            fallback_unit=item["unit_hint"] if item["unit_hint"] is not None else doc_unit,
        )
        topics = _extract_topics_from_text(q_text, syllabus_units=syllabus_units, limit=6)
        qtype = _detect_question_type(q_text)
        marks = _extract_marks(q_text)
        q_year = _infer_exam_year("", q_text) or exam_year
        qid = f"{slug_base}_{doc_type}_q{idx}_{re.sub(r'[^a-z0-9]+', '', item['question_number'].lower())}"
        prefix = f"Unit {unit_num}" if unit_num else item["question_number"]
        formatted.append({
            "question_id": qid,
            "question_number": item["question_number"],
            "text": q_text,
            "loc": item["loc"],
            "page_num": item["page_num"],
            "doc_type": doc_type,
            "course_name": course_name,
            "unit_number": unit_num,
            "unit_title": unit_title,
            "topics": topics,
            "question_type": qtype,
            "marks": marks,
            "exam_year": q_year,
            "summary_tag": _make_summary_tag(q_text, prefix=prefix, max_len=95),
        })
    return formatted


def _heuristic_enrich(name, parsed, resolved_doc_type, category_input, syllabus_course, syllabus_units):
    raw_markdown = parsed["raw_markdown"]
    units = parsed["units"]

    doc_type = resolved_doc_type
    course_name = syllabus_course or _infer_course_name(name, raw_markdown)
    exam_year = _infer_exam_year(name, raw_markdown)

    extracted_syllabus = []
    if doc_type == "course_handout":
        handout_course, extracted_syllabus = extract_syllabus_units(raw_markdown or units)
        if handout_course:
            course_name = handout_course
        active_syllabus = extracted_syllabus or syllabus_units
    else:
        active_syllabus = syllabus_units

    distinct_units_in_text = {
        _parse_unit_token(m.group(1))
        for m in _INLINE_UNIT_RE.finditer(raw_markdown[:3000])
        if _parse_unit_token(m.group(1)) is not None
    }
    if doc_type == "course_handout":
        doc_unit_num, doc_unit_title = None, ""
    elif doc_type == "pyq":
        doc_unit_num, doc_unit_title = _match_unit("", loc="", name=name, syllabus_units=active_syllabus)
    elif len(distinct_units_in_text) > 1:
        doc_unit_num, doc_unit_title = _match_unit("", loc="", name=name, syllabus_units=active_syllabus)
    else:
        doc_unit_num, doc_unit_title = _match_unit(
            raw_markdown[:1200],
            loc="",
            name=name,
            syllabus_units=active_syllabus,
        )

    chunks = []
    chunk_idx = 0
    for unit in units:
        for piece in ingest.chunk_unit(unit["body"]):
            c_unit, c_title = _match_unit(
                piece,
                loc=unit["loc"],
                name=name,
                syllabus_units=active_syllabus,
                fallback_unit=doc_unit_num,
            )
            c_topics = _extract_topics_from_text(piece, syllabus_units=active_syllabus, limit=6)
            prefix = f"Unit {c_unit}" if c_unit else doc_type.replace("_", " ").title()
            chunks.append({
                "chunk_index": chunk_idx,
                "loc": unit["loc"],
                "page_num": unit.get("page_num"),
                "method": unit.get("method", "native"),
                "text": piece,
                "doc_type": doc_type,
                "course_name": course_name,
                "unit_number": c_unit,
                "unit_title": c_title,
                "topics": c_topics,
                "exam_year": exam_year,
                "summary_tag": _make_summary_tag(piece, prefix=prefix, max_len=95),
            })
            chunk_idx += 1

    questions = _segment_questions(
        units, raw_markdown, doc_type, course_name, exam_year, active_syllabus, name
    )

    all_topic_pool = []
    for c in chunks:
        all_topic_pool.extend(c["topics"])
    for q in questions:
        all_topic_pool.extend(q["topics"])
    for su in extracted_syllabus:
        all_topic_pool.extend(su.get("topics") or [])
    doc_topics = _dedupe_topics(all_topic_pool, limit=12)

    if doc_unit_num is None and doc_type in ("unit_ppt", "practice_question"):
        unit_votes = [c["unit_number"] for c in chunks if c["unit_number"] is not None]
        if unit_votes and len(set(unit_votes)) == 1:
            doc_unit_num = unit_votes[0]
            doc_unit_title = next((c["unit_title"] for c in chunks if c["unit_number"] == doc_unit_num and c["unit_title"]), "")

    entities = []
    seen_entities = set()
    for t in doc_topics:
        if t not in seen_entities:
            seen_entities.add(t)
            entities.append({"name": t, "type": "topic", "unit_number": doc_unit_num})

    relationships = []
    seen_rels = set()
    for unit in units:
        for line in unit["body"].splitlines():
            m = re.fullmatch(r"\s*(.{1,75}?)\s+->\s+([\w -]{1,45}?)\s+->\s+(.{1,75}?)\s*", line)
            if m:
                key = (m.group(1), m.group(2), m.group(3))
                if key not in seen_rels:
                    seen_rels.add(key)
                    relationships.append({
                        "subject": m.group(1),
                        "relation": m.group(2),
                        "object": m.group(3),
                        "loc": unit["loc"],
                        "quote": line.strip()[:160],
                    })
    if doc_type == "course_handout":
        for su in extracted_syllabus:
            u_label = f"Unit {su['unit_number']} - {su['unit_title']}"
            for topic in su.get("topics", [])[:5]:
                key = (u_label, "covers", topic)
                if key not in seen_rels:
                    seen_rels.add(key)
                    relationships.append({
                        "subject": u_label,
                        "relation": "covers",
                        "object": topic,
                        "loc": f"Unit {su['unit_number']}",
                        "quote": su.get("summary", "")[:160],
                    })

    summary_prefix = course_name or doc_type.replace("_", " ").title()
    summary_tag = _make_summary_tag(raw_markdown, prefix=summary_prefix, max_len=110)

    return {
        "source_name": name,
        "doc_type": doc_type,
        "category_input": category_input,
        "course_name": course_name,
        "exam_year": exam_year,
        "unit_number": doc_unit_num,
        "unit_title": doc_unit_title,
        "topics": doc_topics,
        "summary_tag": summary_tag,
        "syllabus_units": extracted_syllabus,
        "chunks": chunks,
        "questions": questions,
        "entities": entities,
        "relationships": relationships,
        "tagger_mode": "local-heuristic",
        "tagger_model": None,
    }


def _strip_json_fences(raw_text):
    text = (raw_text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else text


def _validate_openrouter_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("Top-level JSON must be an object.")
    if "doc_type" in payload and payload["doc_type"] is not None:
        dt = str(payload["doc_type"]).strip().lower()
        if dt not in VALID_DOC_TYPES and dt not in CATEGORY_MAP:
            raise ValueError(f"Unsupported doc_type: {dt!r}")
    for list_key in ("topics", "syllabus_units", "chunks", "questions", "entities", "relationships"):
        val = payload.get(list_key)
        if val is not None and not isinstance(val, list):
            raise ValueError(f"Field '{list_key}' must be a list.")
    for idx, q in enumerate(payload.get("questions") or []):
        if not isinstance(q, dict):
            raise ValueError(f"Question {idx} must be an object.")
        if not isinstance(q.get("text") or q.get("question") or "", str) or not (q.get("text") or q.get("question") or "").strip():
            raise ValueError(f"Question {idx} is missing non-empty text.")
    return payload


def _call_openrouter_json(messages, model, api_key, use_response_format=True):
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "http://localhost:7864",
        "X-Title": "Folio Academic Workspace",
    }
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
    }
    if use_response_format:
        body["response_format"] = {"type": "json_object"}
    req = Request(OPENROUTER_URL, data=json.dumps(body).encode("utf-8"), headers=headers)
    with urlopen(req, timeout=60) as resp:
        raw = json.load(resp)
    resolved = raw.get("model") if isinstance(raw, dict) else None
    content = raw["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise ValueError("OpenRouter returned non-string message content.")
    return content, (resolved.strip() if isinstance(resolved, str) and resolved.strip() else model)


def _allow_paid_models():
    return os.getenv("FOLIO_ALLOW_PAID_MODELS", "").strip().lower() in {"1", "true", "yes", "on"}


def _is_free_openrouter_model(model):
    clean = (model or "").strip()
    return clean == "openrouter/free" or clean.endswith(":free")


def _resolve_openrouter_tagger_model(model=None):
    candidate = (
        (model or "").strip()
        or os.getenv("OPENROUTER_TAGGER_MODEL", "").strip()
        or os.getenv("OPENROUTER_CHAT_MODEL", "").strip()
        or "openrouter/free"
    )
    if not _allow_paid_models() and not _is_free_openrouter_model(candidate):
        return "openrouter/free"
    return candidate


def _build_enrichment_messages(name, parsed, baseline, forced_category, syllabus_units):
    system_prompt = (
        "You are an academic document analyzer. Return ONLY a strict JSON object with keys: "
        "doc_type (one of: course_handout, unit_ppt, practice_question, pyq, general), "
        "course_name (string), exam_year (integer or null), unit_number (integer or null), "
        "unit_title (string), topics (array of lowercase normalized topic strings), "
        "summary_tag (string <= 100 chars), "
        "syllabus_units (array of {unit_number, unit_title, topics, summary}), "
        "chunks (array of {chunk_index, unit_number, unit_title, topics, summary_tag}), "
        "questions (array of {question_id, question_number, text, loc, unit_number, unit_title, "
        "topics, question_type (one of: mcq, short_answer, numerical, derivation, case_study), "
        "marks (number or null), exam_year (integer or null), summary_tag}), "
        "entities (array of {name, type, unit_number}), "
        "relationships (array of {subject, relation, object, loc, quote})."
    )
    chunk_preview = [
        {"chunk_index": c["chunk_index"], "loc": c["loc"], "text": c["text"][:900]}
        for c in baseline["chunks"][:20]
    ]
    user_payload = {
        "filename": name,
        "category_hint": forced_category,
        "syllabus_context": syllabus_units,
        "chunks": chunk_preview,
        "full_text_excerpt": parsed["raw_markdown"][:16000],
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _call_ollama_json(messages, model, use_think=True):
    url = os.getenv("OLLAMA_URL", OLLAMA_URL).strip() or OLLAMA_URL
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": "json",
        "options": {"num_ctx": 8192},
    }
    if use_think:
        body["think"] = False
    req = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=20) as resp:
        raw = json.load(resp)
    resolved = raw.get("model") if isinstance(raw, dict) else None
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        content = raw["message"].get("content")
    elif isinstance(raw, dict) and isinstance(raw.get("choices"), list):
        content = raw["choices"][0]["message"]["content"]
    else:
        content = None
    if not isinstance(content, str):
        raise ValueError("Ollama returned non-string message content.")
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    return content, (resolved.strip() if isinstance(resolved, str) and resolved.strip() else model)


def _run_structured_llm_enrichment(
    name,
    parsed,
    baseline,
    forced_category,
    syllabus_units,
    caller_fn,
    compat_error_token,
    tagger_mode,
    provider_label,
):
    messages = _build_enrichment_messages(name, parsed, baseline, forced_category, syllabus_units)
    compat_flag = True
    json_retried = False
    last_err = None
    content = None
    for _ in range(3):
        try:
            content, used_model = caller_fn(messages, compat_flag)
            parsed_json = json.loads(_strip_json_fences(content))
            validated = _validate_openrouter_payload(parsed_json)
            return _merge_openrouter_with_baseline(
                validated,
                baseline,
                forced_category,
                syllabus_units,
                used_model,
                tagger_mode=tagger_mode,
            )
        except HTTPError as exc:
            err_body = ""
            try:
                err_body = (exc.read(2048) or b"").decode("utf-8", "replace")
            except Exception:
                pass
            if compat_flag and exc.code == 400 and compat_error_token in err_body.lower():
                compat_flag = False
                last_err = exc
                continue
            raise
        except (json.JSONDecodeError, ValueError, KeyError, IndexError, TypeError) as exc:
            last_err = exc
            if not json_retried and content:
                json_retried = True
                messages = [
                    *messages,
                    {"role": "assistant", "content": content[:4000]},
                    {
                        "role": "user",
                        "content": f"Your previous output failed JSON schema validation ({exc}). Return ONLY valid JSON matching the requested schema.",
                    },
                ]
                continue
            raise ValueError(f"{provider_label} structured JSON failed validation: {last_err}") from None
    raise ValueError(f"{provider_label} structured JSON failed validation: {last_err}")


def _enrich_via_openrouter(name, parsed, baseline, forced_category, syllabus_units, api_key, model):
    model = _resolve_openrouter_tagger_model(model)
    return _run_structured_llm_enrichment(
        name,
        parsed,
        baseline,
        forced_category,
        syllabus_units,
        lambda msgs, use_rf: _call_openrouter_json(msgs, model, api_key, use_response_format=use_rf),
        compat_error_token="response_format",
        tagger_mode="openrouter",
        provider_label="OpenRouter",
    )


def _enrich_via_ollama(name, parsed, baseline, forced_category, syllabus_units, model):
    resolved_model = (model or "").strip() or os.getenv("ATLAS_CHAT_MODEL", "").strip() or "qwen3.5:4b"
    return _run_structured_llm_enrichment(
        name,
        parsed,
        baseline,
        forced_category,
        syllabus_units,
        lambda msgs, use_think: _call_ollama_json(msgs, resolved_model, use_think=use_think),
        compat_error_token="think",
        tagger_mode="ollama",
        provider_label="Ollama",
    )


def _coerce_int(val):
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str) and val.strip().lstrip("-").isdigit():
        return int(val.strip())
    return None


def _coerce_marks(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val) if isinstance(val, float) and val.is_integer() else val
    if isinstance(val, str):
        m = re.search(r"\d+(?:\.\d+)?", val)
        if m:
            num = float(m.group(0))
            return int(num) if num.is_integer() else num
    return None


def _merge_openrouter_with_baseline(
    payload,
    baseline,
    forced_category,
    syllabus_units,
    used_model,
    tagger_mode="openrouter",
):
    merged = dict(baseline)
    raw_dt = str(payload.get("doc_type") or baseline["doc_type"]).strip().lower()
    mapped_dt = CATEGORY_MAP.get(raw_dt, raw_dt)
    if forced_category != "auto":
        merged["doc_type"] = forced_category
    elif mapped_dt in VALID_DOC_TYPES:
        merged["doc_type"] = mapped_dt

    merged["course_name"] = str(payload.get("course_name") or baseline["course_name"] or "").strip()[:120]
    merged["exam_year"] = _coerce_int(payload.get("exam_year")) or baseline["exam_year"]
    merged["unit_number"] = _coerce_int(payload.get("unit_number"))
    if merged["unit_number"] is None:
        merged["unit_number"] = baseline["unit_number"]
    merged["unit_title"] = str(payload.get("unit_title") or baseline["unit_title"] or "").strip()[:120]
    merged["topics"] = _dedupe_topics(payload.get("topics") or baseline["topics"], limit=12) or baseline["topics"]
    merged["summary_tag"] = str(payload.get("summary_tag") or baseline["summary_tag"]).strip()[:110]

    raw_syllabus = payload.get("syllabus_units")
    if isinstance(raw_syllabus, list) and raw_syllabus:
        _, norm_syllabus = _normalize_syllabus_context({"syllabus_units": raw_syllabus})
        if norm_syllabus:
            merged["syllabus_units"] = norm_syllabus

    active_syllabus = merged["syllabus_units"] or syllabus_units
    syllabus_map = {u["unit_number"]: u["unit_title"] for u in active_syllabus}

    ai_chunks_by_idx = {}
    for item in payload.get("chunks") or []:
        if isinstance(item, dict) and _coerce_int(item.get("chunk_index")) is not None:
            ai_chunks_by_idx[_coerce_int(item["chunk_index"])] = item

    new_chunks = []
    for chunk in baseline["chunks"]:
        ai_c = ai_chunks_by_idx.get(chunk["chunk_index"], {})
        c_copy = dict(chunk)
        c_copy["doc_type"] = merged["doc_type"]
        c_copy["course_name"] = merged["course_name"]
        c_copy["exam_year"] = merged["exam_year"]
        u_num = _coerce_int(ai_c.get("unit_number"))
        if u_num is not None:
            c_copy["unit_number"] = u_num
            c_copy["unit_title"] = str(ai_c.get("unit_title") or syllabus_map.get(u_num, "") or c_copy["unit_title"]).strip()
        elif merged["unit_number"] is not None and c_copy["unit_number"] is None:
            c_copy["unit_number"] = merged["unit_number"]
            c_copy["unit_title"] = merged["unit_title"] or syllabus_map.get(merged["unit_number"], "")
        if ai_c.get("topics"):
            c_copy["topics"] = _dedupe_topics(ai_c["topics"], limit=8) or c_copy["topics"]
        if isinstance(ai_c.get("summary_tag"), str) and ai_c["summary_tag"].strip():
            c_copy["summary_tag"] = ai_c["summary_tag"].strip()[:100]
        new_chunks.append(c_copy)
    merged["chunks"] = new_chunks

    ai_questions = payload.get("questions") or []
    if ai_questions:
        formatted_q = []
        slug_base = re.sub(r"[^a-z0-9]+", "_", os.path.basename((baseline["source_name"] or "doc").replace("\\", "/")).lower()).strip("_")[:24] or "doc"
        for idx, q in enumerate(ai_questions, 1):
            q_text = str(q.get("text") or q.get("question") or "").strip()
            q_num = str(q.get("question_number") or f"Q{idx}").strip()
            q_id = str(q.get("question_id") or f"{slug_base}_{merged['doc_type']}_q{idx}").strip()
            q_type_raw = str(q.get("question_type") or "").strip().lower()
            q_type = _QUESTION_TYPE_ALIASES.get(q_type_raw) or _detect_question_type(q_text)
            if q_type not in VALID_QUESTION_TYPES:
                q_type = "short_answer"
            u_num = _coerce_int(q.get("unit_number"))
            if u_num is None:
                u_num, u_title = _match_unit(q_text, loc=str(q.get("loc") or ""), syllabus_units=active_syllabus, fallback_unit=merged["unit_number"])
            else:
                u_title = str(q.get("unit_title") or syllabus_map.get(u_num, "")).strip()
            q_topics = _dedupe_topics(q.get("topics") or [], limit=6) or _extract_topics_from_text(q_text, syllabus_units=active_syllabus, limit=6)
            formatted_q.append({
                "question_id": q_id,
                "question_number": q_num,
                "text": q_text,
                "loc": str(q.get("loc") or f"Section {idx}").strip(),
                "page_num": _coerce_int(q.get("page_num")),
                "doc_type": merged["doc_type"],
                "course_name": merged["course_name"],
                "unit_number": u_num,
                "unit_title": u_title,
                "topics": q_topics,
                "question_type": q_type,
                "marks": _coerce_marks(q.get("marks")),
                "exam_year": _coerce_int(q.get("exam_year")) or merged["exam_year"],
                "summary_tag": str(q.get("summary_tag") or _make_summary_tag(q_text, prefix=q_num, max_len=95)).strip()[:100],
            })
        merged["questions"] = formatted_q

    if isinstance(payload.get("entities"), list) and payload["entities"]:
        ents = []
        seen_e = set()
        for ent in payload["entities"]:
            if isinstance(ent, dict) and str(ent.get("name") or "").strip():
                ename = _clean_topic(ent["name"]) or str(ent["name"]).strip().lower()
                if ename not in seen_e:
                    seen_e.add(ename)
                    ents.append({
                        "name": ename,
                        "type": str(ent.get("type") or "concept").strip()[:40],
                        "unit_number": _coerce_int(ent.get("unit_number")) or merged["unit_number"],
                    })
        if ents:
            merged["entities"] = ents

    if isinstance(payload.get("relationships"), list) and payload["relationships"]:
        rels = []
        for rel in payload["relationships"]:
            if isinstance(rel, dict) and all(str(rel.get(k) or "").strip() for k in ("subject", "relation", "object")):
                rels.append({
                    "subject": str(rel["subject"]).strip()[:75],
                    "relation": str(rel["relation"]).strip()[:45],
                    "object": str(rel["object"]).strip()[:75],
                    "loc": str(rel.get("loc") or "").strip(),
                    "quote": str(rel.get("quote") or "").strip()[:160],
                })
        if rels:
            merged["relationships"] = rels

    merged["tagger_mode"] = tagger_mode
    merged["tagger_model"] = used_model
    return merged


def align_to_syllabus(enriched_doc, syllabus_context):
    """Re-align an existing enriched document dict against a newly provided syllabus_context."""
    course_name, syllabus_units = _normalize_syllabus_context(syllabus_context)
    if not syllabus_units:
        return enriched_doc
    doc = dict(enriched_doc)
    if course_name and not doc.get("course_name"):
        doc["course_name"] = course_name
    syllabus_map = {u["unit_number"]: u["unit_title"] for u in syllabus_units}

    new_chunks = []
    for chunk in doc.get("chunks") or []:
        c = dict(chunk)
        if c.get("unit_number") is None:
            u_num, u_title = _match_unit(c.get("text", ""), loc=c.get("loc", ""), name=doc.get("source_name", ""), syllabus_units=syllabus_units)
            c["unit_number"] = u_num
            c["unit_title"] = u_title
        elif not c.get("unit_title"):
            c["unit_title"] = syllabus_map.get(c["unit_number"], "")
        new_chunks.append(c)
    doc["chunks"] = new_chunks

    new_questions = []
    for q in doc.get("questions") or []:
        qc = dict(q)
        if qc.get("unit_number") is None:
            u_num, u_title = _match_unit(qc.get("text", ""), loc=qc.get("loc", ""), name=doc.get("source_name", ""), syllabus_units=syllabus_units)
            qc["unit_number"] = u_num
            qc["unit_title"] = u_title
        elif not qc.get("unit_title"):
            qc["unit_title"] = syllabus_map.get(qc["unit_number"], "")
        new_questions.append(qc)
    doc["questions"] = new_questions
    return doc


def enrich_document(name, parsed_doc, syllabus_context=None, category=None, api_key=None, provider=None, model=None):
    """Enrich a parsed document with academic doc_type, syllabus alignment, questions, and entities."""
    parsed = _coerce_parsed_doc(name, parsed_doc)
    forced_category = normalize_category(category)
    syllabus_course, syllabus_units = _normalize_syllabus_context(syllabus_context)

    if forced_category != "auto":
        resolved_doc_type = forced_category
    else:
        resolved_doc_type = _infer_doc_type(name, parsed["raw_markdown"], parsed["units"])

    baseline = _heuristic_enrich(
        name=name,
        parsed=parsed,
        resolved_doc_type=resolved_doc_type,
        category_input=forced_category,
        syllabus_course=syllabus_course,
        syllabus_units=syllabus_units,
    )

    key = (api_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    offline = os.getenv("FOLIO_OFFLINE_TAGGER", "").strip().lower() in {"1", "true", "yes", "on"}
    req_provider = (provider or "").strip().lower() or None
    env_provider = os.getenv("ATLAS_CHAT_PROVIDER", "").strip().lower()

    if not offline and parsed["raw_markdown"].strip() and req_provider != "off":
        if req_provider == "ollama" or (req_provider is None and not key and env_provider == "ollama"):
            ollama_model = (model or "").strip() or os.getenv("ATLAS_CHAT_MODEL", "").strip() or "qwen3.5:4b"
            try:
                return _enrich_via_ollama(
                    name=name,
                    parsed=parsed,
                    baseline=baseline,
                    forced_category=forced_category,
                    syllabus_units=syllabus_units,
                    model=ollama_model,
                )
            except Exception as exc:
                baseline["tagger_fallback_reason"] = str(exc)[:240]
                return baseline
        if key and req_provider in (None, "openrouter"):
            resolved_model = _resolve_openrouter_tagger_model(model)
            try:
                return _enrich_via_openrouter(
                    name=name,
                    parsed=parsed,
                    baseline=baseline,
                    forced_category=forced_category,
                    syllabus_units=syllabus_units,
                    api_key=key,
                    model=resolved_model,
                )
            except Exception as exc:
                baseline["tagger_fallback_reason"] = str(exc)[:240]
                return baseline

    return baseline
