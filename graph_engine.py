"""Obsidian-style Academic Knowledge Graph Engine for Folio."""
import hashlib
import json
import re
from pathlib import Path

try:
    import dual_storage
except ImportError:  # pragma: no cover - optional when running standalone
    dual_storage = None


NODE_COLORS = {
    "course_handout": "#f59e0b",
    "unit": "#3b82f6",
    "unit_ppt": "#10b981",
    "practice_set": "#06b6d4",
    "practice_question": "#14b8a6",
    "pyq_paper": "#a855f7",
    "pyq_question": "#ec4899",
    "pending_cluster": "#64748b",
    "entity": "#94a3b8",
    "concept": "#94a3b8",
    "source": "#38bdf8",
}

NODE_TYPE_ORDER = {
    "course_handout": 0,
    "unit": 1,
    "unit_ppt": 2,
    "practice_set": 3,
    "practice_question": 4,
    "pyq_paper": 5,
    "pyq_question": 6,
    "pending_cluster": 7,
    "source": 8,
    "entity": 9,
    "concept": 9,
}

PENDING_CLUSTER_ID = "pending_cluster:unassigned"
PENDING_CLUSTER_LABEL = "Unassigned / Pending Syllabus"
NON_SEMANTIC_RELS = {"mentions", "pending_syllabus"}

PRIMARY_ACADEMIC_RELS = {
    "has_unit",
    "taught_in",
    "practiced_in",
    "contains_question",
    "prepares_for",
    "direct_pyq_fallback",
    "contains_pyq",
    "tests_topic",
}

READY_SCOPE_SQL = (
    "s.w=? and s.status='Ready' and "
    "s.id=(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready') "
    "and (?=0 or s.approved=1)"
)

_ROMAN_MAP = {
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

_GENERIC_TOPICS = {
    "a", "an", "and", "answer", "answers", "appendix", "assignment", "assignments",
    "calculate", "case", "case study", "chapter", "compare", "concept", "concepts",
    "content", "contents", "course", "define", "derivation", "derive", "describe",
    "diagram", "doc", "document", "draft", "due", "exam", "example", "examples",
    "exercise", "exercises", "explain", "figure", "final", "find", "for", "from",
    "general", "given", "grade", "grading", "guide", "handout", "how", "in",
    "introduction", "is", "item", "key", "lecture", "lesson", "list", "mark",
    "marks", "mcq", "method", "methods", "midterm", "module", "modules", "note",
    "notes", "null", "number", "numerical", "of", "on", "or", "overview", "page",
    "pages", "paper", "papers", "part", "parts", "pass", "passage", "pdf", "point",
    "points", "ppt", "pptx", "practice", "problem", "problems", "prove", "pyq",
    "pyqs", "question", "questions", "quiz", "reading", "reference", "review",
    "revision", "rule", "rules", "sample", "section", "sections", "semester", "set",
    "sheet", "short", "short answer", "show", "slide", "slides", "solution",
    "solutions", "solve", "source", "sources", "step", "steps", "study", "subject",
    "summary", "syllabus", "table", "task", "term", "test", "text", "the", "theory",
    "time", "title", "to", "topic", "topics", "total", "tutorial", "tutorials",
    "type", "unit", "units", "unknown", "week", "weeks", "what", "when", "where",
    "which", "who", "why", "with", "worksheet", "write", "year",
}

_UNIT_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\d+[.)]\s+)?(?:\*{1,2})?(?:unit|module)\s+"
    r"(?P<num>\d+|[ivx]+)\b\s*(?:[:.\-\u2013\u2014]\s*(?P<title>.+?))?\s*(?:\*{1,2})?\s*$",
    re.IGNORECASE,
)
_UNIT_INLINE_RE = re.compile(
    r"\b(?:unit|module)\s*[-_ ]?(?P<num>\d+|[ivx]{1,4})\b(?:\s*[:.\-\u2013]\s*(?P<title>[A-Za-z0-9 ,&/()+_-]{2,80}))?",
    re.IGNORECASE,
)
_QUESTION_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*{1,2})?(?:question|q\.?|problem)\s*"
    r"(?P<num>[a-z]?\d+(?:\.\d+)*[a-z]?)\b"
    r"(?:\s*\((?P<meta>[^)]{1,40})\))?\s*[:.)\-\u2013]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_NUMBERED_Q_RE = re.compile(
    r"^\s*(?P<num>\d{1,2})\s*[.)]\s+(?P<rest>.+\S)\s*$"
)
_MARKS_RE = re.compile(r"\b(\d{1,3})\s*(?:marks?|pts?|points?)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)")
_PAGE_RE = re.compile(r"\b(?:page|slide)\s+(\d+)\b", re.IGNORECASE)
_TOPICS_LINE_RE = re.compile(
    r"^\s*(?:topics?|keywords?|tags?|concepts?)\s*[:\-]\s*(.+)$", re.IGNORECASE
)
_TITLE_TERM_RE = re.compile(
    r"\b(?:[A-Z][a-zA-Z0-9+-]{1,}(?:\s+(?:of|and|for|in|to)?\s*[A-Z][a-zA-Z0-9+-]{1,}){0,3}|[A-Z]{2,8})\b"
)


def _table_exists(conn, table):
    row = conn.execute(
        "select 1 from sqlite_master where type='table' and name=?", (table,)
    ).fetchone()
    return row is not None


def _table_columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f"pragma table_info({table})").fetchall()}


def _ensure_columns(conn, table, columns):
    existing = _table_columns(conn, table)
    for name, ddl in columns:
        if name not in existing:
            conn.execute(f"alter table {table} add column {name} {ddl}")


def ensure_graph_schema(conn):
    """Create and migrate kg_node and kg_edge tables and indexes idempotently."""
    statements = [
        """
        create table if not exists kg_node (
            w integer not null,
            node_id text not null,
            label text not null,
            node_type text not null,
            color text not null,
            unit_number integer,
            unit_title text not null default '',
            doc_type text not null default '',
            source_id integer,
            span_id integer,
            loc text not null default '',
            summary_tag text not null default '',
            topics_json text not null default '[]',
            preview text not null default '',
            is_center integer not null default 0,
            course_key text not null default '',
            unit_key text not null default '',
            parent_id text not null default '',
            meta_json text not null default '{}',
            primary key (w, node_id)
        )
        """,
        """
        create table if not exists kg_edge (
            w integer not null,
            edge_id text not null,
            src_id text not null,
            dst_id text not null,
            rel text not null,
            style text not null default 'solid',
            weight real not null default 1.0,
            evidence_span_id integer,
            source_id integer,
            course_key text not null default '',
            is_inferred integer not null default 0,
            meta_json text not null default '{}',
            primary key (w, edge_id)
        )
        """,
        "create index if not exists idx_kg_node_type on kg_node(w, node_type)",
        "create index if not exists idx_kg_node_unit on kg_node(w, unit_number)",
        "create index if not exists idx_kg_node_source on kg_node(w, source_id)",
        "create index if not exists idx_kg_node_course on kg_node(w, course_key)",
        "create index if not exists idx_kg_node_parent on kg_node(w, parent_id)",
        "create index if not exists idx_kg_edge_src on kg_edge(w, src_id)",
        "create index if not exists idx_kg_edge_dst on kg_edge(w, dst_id)",
        "create index if not exists idx_kg_edge_rel on kg_edge(w, rel)",
        "create index if not exists idx_kg_edge_source on kg_edge(w, source_id)",
    ]
    for sql in statements:
        conn.execute(sql)
    _ensure_columns(
        conn,
        "kg_node",
        [
            ("unit_number", "integer"),
            ("unit_title", "text not null default ''"),
            ("doc_type", "text not null default ''"),
            ("source_id", "integer"),
            ("span_id", "integer"),
            ("loc", "text not null default ''"),
            ("summary_tag", "text not null default ''"),
            ("topics_json", "text not null default '[]'"),
            ("preview", "text not null default ''"),
            ("is_center", "integer not null default 0"),
            ("course_key", "text not null default ''"),
            ("unit_key", "text not null default ''"),
            ("parent_id", "text not null default ''"),
            ("meta_json", "text not null default '{}'"),
        ],
    )
    _ensure_columns(
        conn,
        "kg_edge",
        [
            ("style", "text not null default 'solid'"),
            ("weight", "real not null default 1.0"),
            ("evidence_span_id", "integer"),
            ("source_id", "integer"),
            ("course_key", "text not null default ''"),
            ("is_inferred", "integer not null default 0"),
            ("meta_json", "text not null default '{}'"),
        ],
    )
    conn.execute("create index if not exists idx_kg_node_course on kg_node(w, course_key)")
    conn.execute("create index if not exists idx_kg_node_parent on kg_node(w, parent_id)")


def _row_dict(row):
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()}


def _parse_json_list(raw):
    if isinstance(raw, list):
        return raw
    if isinstance(raw, tuple):
        return list(raw)
    if not raw or not isinstance(raw, str):
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            return loaded if isinstance(loaded, list) else []
        except Exception:
            return []
    return [part.strip() for part in text.split(",") if part.strip()]


def _parse_json_dict(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if not raw or not isinstance(raw, str):
        return {}
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _parse_unit_num(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    text = str(val).strip().lower()
    if not text:
        return None
    if text.isdigit():
        num = int(text)
        return num if num > 0 else None
    if text in _ROMAN_MAP:
        return _ROMAN_MAP[text]
    m = re.search(r"(?:unit|module)\s*[-_ ]?(\d+|[ivx]{1,4})\b", text, re.I)
    if m:
        return _parse_unit_num(m.group(1))
    return None


def _extract_page_num(loc):
    if not loc:
        return None
    m = _PAGE_RE.search(str(loc))
    return int(m.group(1)) if m else None


def _normalize_topic_key(topic):
    if not topic:
        return ""
    cleaned = re.sub(r"[^a-z0-9+]+", " ", str(topic).casefold()).strip()
    if not cleaned or len(cleaned) < 2 or cleaned.isdigit():
        return ""
    if cleaned in _GENERIC_TOPICS:
        return ""
    words = []
    for word in cleaned.split():
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is", "as", "os")):
            word = word[:-1]
        if word and word not in _GENERIC_TOPICS:
            words.append(word)
    normalized = " ".join(words).strip()
    if not normalized or len(normalized) < 2 or normalized in _GENERIC_TOPICS:
        return ""
    return normalized


def _clean_topics(raw_topics, limit=16):
    items = _parse_json_list(raw_topics)
    seen = {}
    ordered = []
    for item in items:
        label = re.sub(r"\s+", " ", str(item or "").strip(" \t\r\n.,;:*`\"'"))
        if not label or len(label) > 80:
            continue
        key = _normalize_topic_key(label)
        if not key:
            continue
        if key not in seen:
            seen[key] = label
            ordered.append(label)
        if len(ordered) >= limit:
            break
    return ordered


def _topic_map(topics):
    mapping = {}
    for topic in _clean_topics(topics, limit=32):
        key = _normalize_topic_key(topic)
        if key and key not in mapping:
            mapping[key] = topic
    return mapping


def _infer_topics_from_text(text, syllabus_topics=None, limit=10):
    if not text:
        return []
    found = []
    seen_keys = set()

    def add_candidate(raw):
        cleaned = re.sub(r"\s+", " ", str(raw or "").strip(" \t\r\n.,;:*`\"'()[]"))
        key = _normalize_topic_key(cleaned)
        if not key or key in seen_keys or len(cleaned) > 70:
            return
        seen_keys.add(key)
        found.append(cleaned)

    text_cf = re.sub(r"[^a-z0-9+]+", " ", text.casefold())
    for s_topic in syllabus_topics or ():
        s_key = _normalize_topic_key(s_topic)
        s_cf = re.sub(r"[^a-z0-9+]+", " ", str(s_topic).casefold()).strip()
        if s_key and ((s_cf and f" {s_cf} " in f" {text_cf} ") or f" {s_key} " in f" {text_cf} "):
            add_candidate(s_topic)

    for line in text.splitlines():
        m = _TOPICS_LINE_RE.match(line)
        if m:
            for part in re.split(r"[,;|/]", m.group(1)):
                add_candidate(part)

    for match in _TITLE_TERM_RE.findall(text):
        if match.casefold() in _GENERIC_TOPICS:
            continue
        if len(match.split()) == 1 and len(match) < 3 and not match.isupper():
            continue
        add_candidate(match)

    return found[:limit]


def _make_summary_tag(text, fallback=""):
    raw = re.sub(r"\s+", " ", (text or fallback or "").strip())
    if not raw:
        return ""
    raw = re.sub(r"^#+\s*", "", raw)
    if len(raw) <= 72:
        return raw
    cut = raw[:69].rsplit(" ", 1)[0].strip()
    return (cut or raw[:69]) + "..."


def _resolve_processed_root(conn, processed_root=None):
    if processed_root is not None:
        return Path(processed_root)
    if conn is None:
        return None
    try:
        for row in conn.execute("pragma database_list").fetchall():
            if isinstance(row, dict):
                db_name, db_file = row.get("name"), row.get("file")
            else:
                db_name, db_file = row[1], row[2]
            if db_name == "main" and db_file and str(db_file).strip():
                return Path(str(db_file)).resolve().parent
    except Exception:
        pass
    return None


def _artifact_matches_source(data, source_row, workspace_id):
    if not isinstance(data, dict) or not data:
        return False
    art_w = data.get("workspace_id")
    if art_w is not None and int(art_w) != int(workspace_id):
        return False
    art_sid = data.get("source_id")
    if art_sid is not None and int(art_sid) != int(source_row["id"]):
        return False
    art_name = data.get("source_name")
    expected_name = source_row.get("name")
    if art_name and expected_name and str(art_name) != str(expected_name):
        return False
    return True


def _load_json_artifact(source_row, workspace_id, processed_root=None, conn=None):
    json_path = source_row.get("json_path") or ""
    candidates = []
    if json_path:
        candidates.append(Path(json_path))

    effective_root = _resolve_processed_root(conn, processed_root)
    roots = [effective_root] if effective_root is not None else []

    sid = source_row["id"]
    if dual_storage is not None and hasattr(dual_storage, "load_source_json"):
        for root in roots:
            ds_bases = [root]
            if root.name == "processed":
                ds_bases.append(root.parent)
            for ds_base in ds_bases:
                try:
                    loaded = dual_storage.load_source_json(str(ds_base), workspace_id, sid)
                    if _artifact_matches_source(loaded, source_row, workspace_id):
                        return loaded
                except TypeError:
                    try:
                        if json_path:
                            loaded = dual_storage.load_source_json(json_path)
                            if _artifact_matches_source(loaded, source_row, workspace_id):
                                return loaded
                    except Exception:
                        pass
                except Exception:
                    pass

    for root in roots:
        for folder in (root, root / f"w_{workspace_id}", root / "processed" / f"w_{workspace_id}"):
            if folder.is_dir():
                for match in sorted(folder.glob(f"{sid}_*.json")):
                    candidates.append(match)
                exact = folder / f"{sid}.json"
                if exact.exists():
                    candidates.append(exact)

    for path in candidates:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if _artifact_matches_source(data, source_row, workspace_id):
                    return data
        except Exception:
            continue
    return {}


def _parse_units_from_spans(spans):
    units = {}
    current_unit = None
    for span in spans:
        loc = span.get("loc") or ""
        body = span.get("body") or ""
        # Check loc for Unit heading if not repeated in body
        loc_match = _UNIT_INLINE_RE.search(loc)
        if loc_match and not _UNIT_LINE_RE.search(body):
            u_num = _parse_unit_num(loc_match.group("num"))
            if u_num:
                title = (loc_match.group("title") or "").strip(" -:\t")
                entry = units.setdefault(
                    u_num,
                    {
                        "unit_number": u_num,
                        "unit_title": title,
                        "topics": [],
                        "lines": [],
                        "span_id": span.get("id"),
                        "loc": loc,
                    },
                )
                if title and not entry["unit_title"]:
                    entry["unit_title"] = title
                current_unit = u_num

        for line in body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            m = _UNIT_LINE_RE.match(stripped)
            if m:
                u_num = _parse_unit_num(m.group("num"))
                if u_num:
                    title = (m.group("title") or "").strip(" -:*\t")
                    entry = units.setdefault(
                        u_num,
                        {
                            "unit_number": u_num,
                            "unit_title": title,
                            "topics": [],
                            "lines": [],
                            "span_id": span.get("id"),
                            "loc": loc,
                        },
                    )
                    if title and not entry["unit_title"]:
                        entry["unit_title"] = title
                    current_unit = u_num
                    continue
            if current_unit is not None:
                entry = units[current_unit]
                entry["lines"].append(stripped)
                tm = _TOPICS_LINE_RE.match(stripped)
                if tm:
                    for part in re.split(r"[,;|]", tm.group(1)):
                        cleaned = part.strip(" .*\t")
                        if cleaned:
                            entry["topics"].append(cleaned)
                elif stripped.startswith(("-", "*", "•")) and len(stripped) > 2:
                    bullet = stripped.lstrip("-*• ").strip()
                    for seg in re.split(r"[,;]", bullet):
                        seg = seg.strip()
                        if 2 <= len(seg) <= 60:
                            entry["topics"].append(seg)

    out = []
    for u_num in sorted(units):
        entry = units[u_num]
        combined = "\n".join(entry["lines"])
        inferred = _infer_topics_from_text(
            f"{entry['unit_title']}\n{combined}", limit=12
        )
        topics = _clean_topics(entry["topics"] + inferred, limit=14)
        out.append(
            {
                "unit_number": u_num,
                "unit_title": entry["unit_title"] or f"Unit {u_num}",
                "topics": topics,
                "summary_tag": _make_summary_tag(entry["unit_title"] or combined),
                "preview": _make_summary_tag(combined or entry["unit_title"]),
                "span_id": entry["span_id"],
                "loc": entry["loc"],
            }
        )
    return out


def _extract_syllabus_units(source_row, json_data, spans):
    raw_units = json_data.get("syllabus_units")
    parsed = _parse_units_from_spans(spans)
    parsed_by_num = {u["unit_number"]: u for u in parsed}
    merged = {}
    if isinstance(raw_units, list):
        for item in raw_units:
            if not isinstance(item, dict):
                continue
            u_num = _parse_unit_num(
                item.get("unit_number") or item.get("unit") or item.get("number")
            )
            if not u_num:
                continue
            title = str(
                item.get("unit_title") or item.get("title") or item.get("name") or ""
            ).strip()
            topics = _clean_topics(item.get("topics") or [], limit=16)
            fallback = parsed_by_num.get(u_num, {})
            if not title:
                title = fallback.get("unit_title") or f"Unit {u_num}"
            if fallback.get("topics"):
                topics = _clean_topics(topics + fallback["topics"], limit=16)
            merged[u_num] = {
                "unit_number": u_num,
                "unit_title": title,
                "topics": topics,
                "summary_tag": str(item.get("summary_tag") or item.get("summary") or "").strip()
                or _make_summary_tag(title),
                "preview": str(item.get("preview") or item.get("description") or item.get("summary") or "").strip()
                or fallback.get("preview")
                or title,
                "span_id": item.get("span_id") or fallback.get("span_id") or (spans[0]["id"] if spans else None),
                "loc": str(item.get("loc") or fallback.get("loc") or ""),
            }
    for u_num, item in parsed_by_num.items():
        if u_num not in merged:
            merged[u_num] = item
    return [merged[k] for k in sorted(merged)]


def _extract_unit_hint(text, loc="", filename=""):
    for candidate in (text, loc, filename):
        if not candidate:
            continue
        m = _UNIT_INLINE_RE.search(candidate)
        if m:
            u_num = _parse_unit_num(m.group("num"))
            if u_num:
                title = (m.group("title") or "").strip(" -:\t")
                return u_num, title
    return None, ""


def _detect_doc_type(source_row, json_data, spans, q_rows):
    explicit = str(json_data.get("doc_type") or "").strip().lower()
    alias_map = {
        "course_handout": "course_handout",
        "syllabus": "course_handout",
        "unit_ppt": "unit_ppt",
        "lecture": "unit_ppt",
        "notes": "unit_ppt",
        "practice_question": "practice_question",
        "practice_set": "practice_question",
        "practice": "practice_question",
        "tutorial": "practice_question",
        "assignment": "practice_question",
        "pyq": "pyq",
        "pyq_paper": "pyq",
        "pyq_question": "pyq",
        "exam": "pyq",
    }
    if explicit in alias_map:
        return alias_map[explicit]

    for row in list(q_rows) + list(spans):
        dt = str(row.get("doc_type") or "").strip().lower()
        if dt in alias_map:
            return alias_map[dt]

    name = (source_row.get("name") or "").lower()
    role = (source_row.get("role") or "").lower()
    sample_text = "\n".join(s.get("body") or "" for s in spans[:4])

    if role == "syllabus" or re.search(
        r"(?:course[-_ ]?handout|syllabus|course[-_ ]?outline|curriculum)", name
    ):
        return "course_handout"
    if role == "handout":
        if len(_parse_units_from_spans(spans)) >= 2 or re.search(
            r"\b(?:syllabus|course\s+handout|course\s+outline)\b", sample_text, re.I
        ):
            return "course_handout"
        return "unit_ppt"
    if role == "exam" or re.search(
        r"(?:pyq|past[-_ ]?paper|question[-_ ]?paper|mid[-_ ]?term|final[-_ ]?exam|\bexam\b|\bquiz\b)",
        name,
    ):
        return "pyq"
    if role in ("tutorial", "assignment") or re.search(
        r"(?:practice|tutorial|worksheet|exercise|assignment|problem[-_ ]?set|pset)",
        name,
    ):
        return "practice_question"
    if role == "lecture" or re.search(
        r"(?:\bppt\b|slides?|lecture|unit[-_ ]?\d+|module[-_ ]?\d+|week[-_ ]?\d+)",
        name,
    ) or name.endswith((".ppt", ".pptx")):
        return "unit_ppt"
    if "notes" in name and "." in name and len(sample_text.strip()) >= 30 and "->" not in sample_text:
        return "unit_ppt"

    # Content-based fallback if role/filename didn't trigger
    if len(_parse_units_from_spans(spans)) >= 2 and re.search(
        r"\b(?:syllabus|unit\s+1|module\s+1)\b", sample_text, re.I
    ):
        return "course_handout"
    if re.search(
        r"\b(?:previous\s+year\s+question|total\s+marks|time\s+allowed|final\s+examination|mid-?term\s+exam)\b",
        sample_text,
        re.I,
    ):
        return "pyq"
    if re.search(r"\b(?:practice\s+questions?|practice\s+set|tutorial\s+sheet)\b", sample_text, re.I):
        return "practice_question"
    if re.search(r"\b(?:lecture\s+notes|slide\s+\d+|learning\s+objectives)\b", sample_text, re.I):
        return "unit_ppt"
    return "generic"


def _infer_question_type(text):
    low = (text or "").casefold()
    if re.search(r"\b(?:a\)|b\)|c\)|d\)|choose\s+the\s+correct|mcq|multiple\s+choice)\b", low):
        return "mcq"
    if re.search(r"\b(?:derive|prove|show\s+that|theorem|proof)\b", low):
        return "derivation"
    if re.search(r"\b(?:calculate|compute|evaluate|solve|find\s+the\s+value|numerical)\b", low):
        return "numerical"
    if re.search(r"\b(?:case\s+study|scenario|given\s+the\s+following\s+system)\b", low):
        return "case_study"
    return "short_answer"


def _segment_questions(source_row, doc_type, json_data, spans, q_rows, syllabus_topics):
    if doc_type not in ("practice_question", "pyq"):
        return []
    source_name = source_row["name"]
    default_year = json_data.get("exam_year") or source_row.get("year")
    if not default_year:
        ym = _YEAR_RE.search(source_name)
        default_year = int(ym.group(1)) if ym else None
    default_unit = _parse_unit_num(json_data.get("unit_number"))
    if default_unit is None:
        default_unit, _ = _extract_unit_hint(source_name)

    def normalize_q(item, idx):
        text = str(item.get("text") or item.get("body") or "").strip()
        qnum = str(item.get("question_number") or item.get("num") or f"Q{idx + 1}").strip()
        if not qnum.upper().startswith(("Q", "P")):
            qnum = f"Q{qnum}"
        loc = str(item.get("loc") or "").strip()
        u_num = _parse_unit_num(item.get("unit_number"))
        u_title = str(item.get("unit_title") or "").strip()
        if u_num is None:
            u_num, hint_title = _extract_unit_hint(text, loc, "")
            if not u_title:
                u_title = hint_title
        if u_num is None:
            u_num = default_unit
        topics = _clean_topics(item.get("topics") or _parse_json_list(item.get("topics_json")))
        if not topics:
            topics = _infer_topics_from_text(text, syllabus_topics=syllabus_topics)
        elif syllabus_topics:
            topics = _clean_topics(
                topics + _infer_topics_from_text(text, syllabus_topics=syllabus_topics)
            )
        marks = item.get("marks")
        if marks is None:
            mm = _MARKS_RE.search(text)
            marks = int(mm.group(1)) if mm else None
        exam_year = item.get("exam_year") or default_year
        q_id = str(item.get("question_id") or "").strip()
        if not q_id:
            digest = hashlib.sha1(f"{source_name}\0{qnum}\0{text[:80]}".encode("utf-8")).hexdigest()[:8]
            q_id = f"{qnum}_{digest}"
        label_head = f"{qnum}"
        summary_tag = str(item.get("summary_tag") or "").strip() or _make_summary_tag(text)
        short_desc = _make_summary_tag(text, fallback=summary_tag)
        if short_desc and len(short_desc) > 52:
            short_desc = short_desc[:49].rsplit(" ", 1)[0] + "..."
        label = f"{label_head}: {short_desc}" if short_desc else f"{source_name} {label_head}"
        return {
            "question_id": q_id,
            "question_number": qnum,
            "text": text,
            "label": label,
            "loc": loc,
            "span_id": item.get("span_id"),
            "unit_number": u_num,
            "unit_title": u_title,
            "topics": topics,
            "question_type": str(item.get("question_type") or _infer_question_type(text)),
            "marks": marks,
            "exam_year": exam_year,
            "summary_tag": summary_tag,
            "preview": text[:280],
        }

    raw_qs = json_data.get("questions")
    if isinstance(raw_qs, list) and raw_qs:
        span_by_loc = {s.get("loc"): s.get("id") for s in spans if s.get("loc")}
        enriched = []
        for idx, item in enumerate(raw_qs):
            if not isinstance(item, dict):
                continue
            copy_item = dict(item)
            if not copy_item.get("span_id"):
                matched_sid = span_by_loc.get(copy_item.get("loc"))
                if matched_sid is None:
                    q_snippet = " ".join(str(copy_item.get("text") or "").split())[:48].casefold()
                    if q_snippet:
                        for s in spans:
                            if q_snippet in " ".join((s.get("body") or "").split()).casefold():
                                matched_sid = s.get("id")
                                break
                copy_item["span_id"] = matched_sid or (spans[0]["id"] if spans else None)
            enriched.append(normalize_q(copy_item, idx))
        if enriched:
            return enriched

    if q_rows:
        return [normalize_q(row, idx) for idx, row in enumerate(q_rows)]

    # Deterministic regex segmentation fallback from spans
    segmented = []
    for span in spans:
        loc = span.get("loc") or ""
        body = span.get("body") or ""
        span_unit = _parse_unit_num(span.get("unit_number"))
        if span_unit is None:
            span_unit, _ = _extract_unit_hint("", loc, "")
        active_unit = span_unit
        blocks = []
        current = None
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            u_m = _UNIT_LINE_RE.match(stripped)
            if u_m:
                parsed_u = _parse_unit_num(u_m.group("num"))
                if parsed_u:
                    active_unit = parsed_u
                continue
            qm = _QUESTION_LINE_RE.match(stripped) or _NUMBERED_Q_RE.match(stripped)
            if qm:
                if current is not None:
                    blocks.append(current)
                qnum = qm.group("num")
                meta_txt = qm.groupdict().get("meta") or ""
                rest = (qm.group("rest") or "").strip()
                first_line = f"{meta_txt} {rest}".strip() if meta_txt else rest
                current = {
                    "question_number": qnum,
                    "lines": [first_line] if first_line else [],
                    "unit_number": active_unit,
                    "loc": loc,
                    "span_id": span.get("id"),
                }
            elif current is not None:
                current["lines"].append(stripped)
        if current is not None:
            blocks.append(current)

        for block in blocks:
            text = " ".join(block["lines"]).strip()
            if not text:
                continue
            if block["unit_number"] is None:
                u_inline, _ = _extract_unit_hint(text)
                block["unit_number"] = u_inline
            block["text"] = text
            segmented.append(normalize_q(block, len(segmented)))

    return segmented


def _load_workspace_inputs(conn, workspace_id, approved_only=0, processed_root=None):
    src_cols = _table_columns(conn, "source")
    extra_src = [c for c in ("role", "year", "coverage", "md_path", "json_path", "stage") if c in src_cols]
    select_src = "select s.id, s.name, s.approved" + (
        "".join(f", s.{c}" for c in extra_src)
    ) + f" from source s where {READY_SCOPE_SQL} order by s.name, s.id"
    sources = [_row_dict(r) for r in conn.execute(select_src, (workspace_id, approved_only)).fetchall()]

    span_cols = _table_columns(conn, "span")
    extra_span = [
        c
        for c in ("doc_type", "unit_number", "unit_title", "topics_json", "summary_tag")
        if c in span_cols
    ]
    select_span = "select id, s, loc, body" + "".join(f", {c}" for c in extra_span)

    q_exists = _table_exists(conn, "question_index")
    q_cols = _table_columns(conn, "question_index") if q_exists else set()

    analyzed = []
    for src in sources:
        sid = src["id"]
        spans = [
            _row_dict(r)
            for r in conn.execute(
                f"{select_span} from span where s=? order by id", (sid,)
            ).fetchall()
        ]
        q_rows = []
        if q_exists:
            desired = [
                c
                for c in (
                    "span_id",
                    "question_id",
                    "question_number",
                    "text",
                    "loc",
                    "doc_type",
                    "course_name",
                    "unit_number",
                    "unit_title",
                    "topics_json",
                    "question_type",
                    "marks",
                    "exam_year",
                    "summary_tag",
                )
                if c in q_cols
            ]
            if desired and "s" in q_cols:
                q_rows = [
                    _row_dict(r)
                    for r in conn.execute(
                        f"select {', '.join(desired)} from question_index where s=? order by rowid",
                        (sid,),
                    ).fetchall()
                ]
        json_data = _load_json_artifact(
            src, workspace_id, processed_root=processed_root, conn=conn
        )
        doc_type = _detect_doc_type(src, json_data, spans, q_rows)
        analyzed.append(
            {
                "source": src,
                "spans": spans,
                "q_rows": q_rows,
                "json_data": json_data,
                "doc_type": doc_type,
            }
        )

    link_rows = []
    if _table_exists(conn, "link"):
        link_rows = [
            _row_dict(r)
            for r in conn.execute(
                "select l.id, l.p evidence, l.a, l.rel, l.b, p.s, s.name, p.loc "
                "from link l join span p on p.id=l.p join source s on s.id=p.s "
                f"where {READY_SCOPE_SQL} order by s.name, l.id",
                (workspace_id, approved_only),
            ).fetchall()
        ]
    return analyzed, link_rows


def _match_unit(unit_hint, title_hint, topics, text, syllabus_units):
    if not syllabus_units:
        return []
    by_num = {u["unit_number"]: u for u in syllabus_units}
    if unit_hint is not None:
        return [unit_hint] if unit_hint in by_num else []

    if title_hint:
        title_cf = re.sub(r"[^a-z0-9]+", " ", title_hint.casefold()).strip()
        for u in syllabus_units:
            ut_cf = re.sub(r"[^a-z0-9]+", " ", u["unit_title"].casefold()).strip()
            if title_cf and ut_cf and (title_cf == ut_cf or title_cf in ut_cf or ut_cf in title_cf):
                return [u["unit_number"]]

    item_keys = set(_topic_map(topics).keys())
    norm_text = _normalize_topic_key(text or "")
    text_tokens = set(w for w in norm_text.split() if len(w) > 2)
    best_u = None
    best_score = 0.0
    for u in syllabus_units:
        u_topics = _topic_map(u.get("topics") or [])
        u_title_keys = set(_topic_map([u.get("unit_title") or ""]).keys())
        u_keys = set(u_topics.keys()) | u_title_keys
        overlap = len(item_keys & u_keys)
        subphrase_hits = 0
        if not overlap and item_keys and u_keys:
            for ik in item_keys:
                for uk in u_keys:
                    if (len(uk) >= 4 and f" {uk} " in f" {ik} ") or (
                        len(ik) >= 4 and f" {ik} " in f" {uk} "
                    ):
                        subphrase_hits += 1
        token_hits = 0
        for key in u_keys:
            key_words = [w for w in key.split() if len(w) > 2]
            if key_words and all(w in text_tokens for w in key_words):
                token_hits += 1
        score = overlap * 3.0 + subphrase_hits * 2.0 + token_hits * 1.5
        if score > best_score:
            best_score = score
            best_u = u["unit_number"]

    if best_u is not None and best_score >= 1.5:
        return [best_u]
    return []


class _GraphBuilder:
    """Deterministic academic + legacy knowledge graph assembler."""

    def __init__(self, workspace_id):
        self.workspace_id = workspace_id
        self.nodes = {}
        self.edges = {}

    def add_node(
        self,
        node_id,
        label,
        node_type,
        *,
        unit_number=None,
        unit_title="",
        doc_type="",
        source_id=None,
        span_id=None,
        loc="",
        summary_tag="",
        topics=None,
        preview="",
        is_center=False,
        course_key="",
        unit_key="",
        parent_id="",
        meta=None,
    ):
        cleaned_topics = _clean_topics(topics or [])
        existing = self.nodes.get(node_id)
        if existing is None:
            meta_dict = dict(meta or {})
            source_ids = set(meta_dict.get("source_ids") or [])
            if source_id is not None:
                source_ids.add(source_id)
            if source_ids:
                meta_dict["source_ids"] = sorted(source_ids)
            if course_key:
                meta_dict.setdefault("course_key", course_key)
            if unit_key:
                meta_dict.setdefault("unit_key", unit_key)
            if parent_id:
                meta_dict.setdefault("parent_id", parent_id)
            self.nodes[node_id] = {
                "node_id": node_id,
                "id": node_id,
                "label": label,
                "node_type": node_type,
                "color": NODE_COLORS.get(node_type, "#94a3b8"),
                "unit_number": unit_number,
                "unit_title": unit_title or "",
                "doc_type": doc_type or "",
                "source_id": source_id,
                "span_id": span_id,
                "loc": loc or "",
                "summary_tag": summary_tag or "",
                "topics": cleaned_topics,
                "topics_json": json.dumps(cleaned_topics),
                "preview": (preview or "")[:320],
                "is_center": bool(is_center),
                "course_key": str(course_key or ""),
                "unit_key": str(unit_key or ""),
                "parent_id": str(parent_id or ""),
                "meta": meta_dict,
            }
            return self.nodes[node_id]

        if source_id is not None:
            sids = set(existing["meta"].get("source_ids") or [])
            sids.add(source_id)
            existing["meta"]["source_ids"] = sorted(sids)
            if existing["source_id"] is None:
                existing["source_id"] = source_id
        if cleaned_topics:
            merged = _clean_topics(existing["topics"] + cleaned_topics)
            existing["topics"] = merged
            existing["topics_json"] = json.dumps(merged)
        if is_center:
            existing["is_center"] = True
        if course_key and not existing.get("course_key"):
            existing["course_key"] = str(course_key)
        if unit_key and not existing.get("unit_key"):
            existing["unit_key"] = str(unit_key)
        if parent_id and not existing.get("parent_id"):
            existing["parent_id"] = str(parent_id)
        if meta:
            for k, v in meta.items():
                if k != "source_ids" and v is not None:
                    existing["meta"].setdefault(k, v)
        return existing

    def add_edge(
        self,
        src_id,
        dst_id,
        rel,
        *,
        style="solid",
        weight=1.0,
        evidence_span_id=None,
        source_id=None,
        source_name="",
        loc="",
        unit_number=None,
        shared_topics=None,
        course_key="",
        is_inferred=False,
        meta=None,
        support_count=1,
    ):
        src_node = self.nodes.get(src_id)
        dst_node = self.nodes.get(dst_id)
        if src_node is None or dst_node is None:
            return None
        unit_suffix = f"|u{unit_number}" if unit_number is not None and rel in PRIMARY_ACADEMIC_RELS else ""
        key = f"{src_id}\0{rel}\0{dst_id}{unit_suffix}"
        edge_id = "e_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        effective_course = str(course_key or src_node.get("course_key") or dst_node.get("course_key") or "")
        existing = self.edges.get(edge_id)
        if existing is None:
            meta_dict = dict(meta or {})
            if unit_number is not None:
                meta_dict["unit_number"] = unit_number
            if shared_topics:
                meta_dict["shared_topics"] = list(shared_topics)
            source_ids = set(meta_dict.get("source_ids") or [])
            if source_id is not None:
                source_ids.add(source_id)
            meta_dict["source_ids"] = sorted(source_ids)
            meta_dict["source_name"] = source_name or src_node["label"]
            meta_dict["loc"] = loc or ""
            meta_dict["support_count"] = int(support_count or 1)
            if effective_course:
                meta_dict["course_key"] = effective_course
            meta_dict["is_inferred"] = bool(is_inferred or meta_dict.get("is_inferred"))
            self.edges[edge_id] = {
                "edge_id": edge_id,
                "src_id": src_id,
                "dst_id": dst_id,
                "rel": rel,
                "style": style,
                "weight": float(weight),
                "evidence_span_id": evidence_span_id,
                "source_id": source_id,
                "course_key": effective_course,
                "is_inferred": bool(meta_dict["is_inferred"]),
                "meta": meta_dict,
            }
            return self.edges[edge_id]

        existing["weight"] = max(existing["weight"], float(weight))
        if source_id is not None:
            sids = set(existing["meta"].get("source_ids") or [])
            sids.add(source_id)
            existing["meta"]["source_ids"] = sorted(sids)
        if shared_topics:
            cur = existing["meta"].get("shared_topics") or []
            existing["meta"]["shared_topics"] = _clean_topics(cur + list(shared_topics))
        return existing


def _register_question_doc(
    builder,
    item,
    *,
    doc_type,
    container_type,
    item_type,
    contains_rel,
    default_summary_prefix,
    doc_unit_hint,
    doc_title_hint,
    doc_topics,
    combined_text,
    ordered_units,
    syllabus_units,
    unit_nodes,
    course_key,
    all_syllabus_topics,
    source_primary_node,
    containers_by_unit,
    items_by_unit,
    all_items,
    pending_items,
):
    """Register a Practice Set or PYQ Paper node and its segmented question nodes."""
    src = item["source"]
    sid = src["id"]
    spans = item["spans"]
    jdata = item["json_data"]
    first_span = spans[0] if spans else {}

    container_id = f"{container_type}:{sid}"
    questions = _segment_questions(
        src, doc_type, jdata, spans, item["q_rows"], all_syllabus_topics
    )
    container_topics = _clean_topics(doc_topics + [t for q in questions for t in q["topics"]])
    exam_year = None
    if doc_type == "pyq":
        exam_year = jdata.get("exam_year") or src.get("year")
        if not exam_year:
            ym = _YEAR_RE.search(src["name"])
            exam_year = int(ym.group(1)) if ym else None

    container_unit = doc_unit_hint if doc_unit_hint in syllabus_units else None
    container_unit_key = f"{course_key}:u{container_unit}" if (course_key and container_unit is not None) else ""
    container_meta = {"source_name": src["name"], "question_count": len(questions), "course_key": course_key}
    if exam_year is not None:
        container_meta["exam_year"] = exam_year

    container_node = builder.add_node(
        container_id,
        src["name"],
        container_type,
        unit_number=container_unit,
        unit_title=syllabus_units[doc_unit_hint]["unit_title"]
        if doc_unit_hint in syllabus_units
        else doc_title_hint,
        doc_type=doc_type,
        source_id=sid,
        span_id=first_span.get("id"),
        loc=first_span.get("loc") or "",
        summary_tag=str(jdata.get("summary_tag") or "").strip()
        or f"{default_summary_prefix} ({len(questions)} questions)",
        topics=container_topics,
        preview=(first_span.get("body") or "")[:280],
        course_key=course_key,
        unit_key=container_unit_key,
        meta=container_meta,
    )
    source_primary_node[sid] = (container_id, container_type, src["name"])

    matched_any_q = False
    for q in questions:
        explicit_q_unit = _parse_unit_num(q.get("unit_number"))
        q_units = _match_unit(
            q["unit_number"],
            q["unit_title"],
            q["topics"] or container_topics,
            q["text"],
            ordered_units,
        )
        q_u = q_units[0] if q_units else q["unit_number"]
        q_u_aligned = q_u if q_u in syllabus_units else None
        q_u_title = (
            syllabus_units[q_u]["unit_title"]
            if q_u in syllabus_units
            else q["unit_title"]
        )
        q_unit_key = f"{course_key}:u{q_u_aligned}" if (course_key and q_u_aligned is not None) else ""
        q_nid = f"{item_type}:{sid}:{q['question_id']}"
        q_meta = {
            "question_id": q["question_id"],
            "question_number": q["question_number"],
            "question_type": q["question_type"],
            "marks": q["marks"],
            "source_name": src["name"],
            "parent_id": container_id,
            "course_key": course_key,
            "tested_units": [u for u in q_units if u in syllabus_units],
        }
        if container_type == "pyq_paper":
            q_meta["parent_paper_id"] = container_id
            q_meta["exam_year"] = q["exam_year"] or exam_year
        else:
            q_meta["parent_set_id"] = container_id

        q_node = builder.add_node(
            q_nid,
            q["label"],
            item_type,
            unit_number=q_u_aligned,
            unit_title=q_u_title,
            doc_type=item_type,
            source_id=sid,
            span_id=q["span_id"] or first_span.get("id"),
            loc=q["loc"] or (first_span.get("loc") or ""),
            summary_tag=q["summary_tag"],
            topics=q["topics"],
            preview=q["preview"],
            course_key=course_key,
            unit_key=q_unit_key,
            parent_id=container_id,
            meta=q_meta,
        )
        all_items.append(q_node)
        builder.add_edge(
            container_id,
            q_nid,
            contains_rel,
            style="solid",
            weight=1.5 if item_type == "pyq_question" else 1.4,
            evidence_span_id=q_node["span_id"],
            source_id=sid,
            source_name=src["name"],
            loc=q_node["loc"],
            unit_number=q_u_aligned,
            course_key=course_key,
        )
        if q_units:
            matched_any_q = True
            for u_num in q_units:
                containers_by_unit.setdefault(u_num, {})[container_id] = container_node
                items_by_unit.setdefault(u_num, []).append(q_node)
                u_target = unit_nodes.get(u_num)
                if u_target is not None:
                    is_inferred = explicit_q_unit != u_num
                    builder.add_edge(
                        q_nid,
                        u_target["node_id"],
                        "tests_topic",
                        style="dashed" if is_inferred else "solid",
                        weight=1.1 if is_inferred else 1.4,
                        evidence_span_id=q_node["span_id"],
                        source_id=sid,
                        source_name=src["name"],
                        loc=q_node["loc"],
                        unit_number=u_num,
                        course_key=course_key,
                        is_inferred=is_inferred,
                    )
        elif syllabus_units:
            pending_items.append((q_node, src["name"], q_node["span_id"], q_node["loc"]))

    if not questions:
        doc_units = _match_unit(
            doc_unit_hint, doc_title_hint, container_topics, combined_text, ordered_units
        )
        if doc_units:
            for u_num in doc_units:
                containers_by_unit.setdefault(u_num, {})[container_id] = container_node
        else:
            pending_items.append(
                (container_node, src["name"], first_span.get("id"), first_span.get("loc") or "")
            )
    elif not matched_any_q:
        pending_items[:] = [p for p in pending_items if p[0].get("source_id") != sid]
        pending_items.append(
            (container_node, src["name"], first_span.get("id"), first_span.get("loc") or "")
        )


def _extract_course_name(source_row, json_data, spans):
    name = str(json_data.get("course_name") or "").strip()
    if name:
        return name
    src_cname = str(source_row.get("course_name") or "").strip()
    if src_cname:
        return src_cname
    for span in spans[:2]:
        for line in (span.get("body") or "").splitlines():
            stripped = line.strip().lstrip("#").strip()
            if stripped and not _UNIT_LINE_RE.match(stripped):
                if len(stripped) <= 80:
                    return stripped
                break
    return ""


_COURSE_STOP_TOKENS = {
    "course", "handout", "syllabus", "unit", "module", "chapter", "lecture",
    "notes", "slides", "ppt", "pptx", "pdf", "md", "practice", "questions",
    "set", "pyq", "paper", "exam", "final", "midterm", "2023", "2024", "2025", "2026",
}


def _make_course_key(course_name, filename, sid, used_keys):
    raw = (course_name or Path(filename or f"course-{sid}").stem or f"course-{sid}").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", raw.casefold()).strip("-")
    if not slug:
        slug = f"course-{sid}"
    slug = slug[:40].strip("-")
    if slug not in used_keys:
        used_keys.add(slug)
        return slug
    unique = f"{slug[:32]}-{sid}"
    used_keys.add(unique)
    return unique


def _course_signature_tokens(course_name, filename, units):
    raw = f"{course_name} {Path(filename or '').stem}"
    tokens = {
        t for t in re.findall(r"[a-z0-9]{2,}", raw.casefold())
        if t not in _COURSE_STOP_TOKENS and not t.isdigit()
    }
    words = [w for w in re.findall(r"[A-Za-z]{2,}", course_name or "") if w.casefold() not in _COURSE_STOP_TOKENS]
    if len(words) >= 2:
        acronym = "".join(w[0].casefold() for w in words if w.casefold() not in {"and", "of", "the", "for", "in"})
        if len(acronym) >= 2:
            tokens.add(acronym)
    return tokens


def _resolve_item_course(src, jdata, spans, combined_text, courses_list):
    """Resolve which Course Handout context a non-handout academic source belongs to."""
    if not courses_list:
        return None
    item_cname = str(jdata.get("course_name") or src.get("course_name") or "").strip().casefold()
    fname = str(src.get("name") or "")
    fname_cf = fname.casefold()
    fname_tokens = set(re.findall(r"[a-z0-9]{2,}", fname_cf))
    head_text_cf = (combined_text or "")[:1200].casefold()
    head_tokens = set(re.findall(r"[a-z0-9]{2,}", head_text_cf))

    if len(courses_list) == 1:
        only = courses_list[0]
        if item_cname and only["course_name"]:
            ocf = only["course_name"].casefold()
            if item_cname not in ocf and ocf not in item_cname and not (
                set(re.findall(r"[a-z0-9]{2,}", item_cname)) & only["sig_tokens"]
            ):
                return None
        return only

    scored = []
    for ctx in courses_list:
        sc = 0.0
        cname_cf = (ctx["course_name"] or "").casefold()
        if item_cname:
            if cname_cf and (item_cname == cname_cf or item_cname in cname_cf or cname_cf in item_cname):
                sc += 12.0
            elif set(re.findall(r"[a-z0-9]{2,}", item_cname)) & ctx["sig_tokens"]:
                sc += 8.0
        if cname_cf and len(cname_cf) >= 3 and (cname_cf in fname_cf or cname_cf in head_text_cf):
            sc += 7.0
        fname_sig = fname_tokens & ctx["sig_tokens"]
        if fname_sig:
            sc += 5.0 * len(fname_sig)
        head_sig = head_tokens & ctx["sig_tokens"]
        if head_sig:
            sc += 3.0 * len(head_sig)
        # Distinct unit title / unique topic matches
        unique_unit_hits = sum(
            1 for ut in ctx["unique_unit_titles"]
            if ut and ut in f"{fname_cf}\n{head_text_cf}"
        )
        sc += 2.0 * unique_unit_hits
        scored.append((sc, ctx))

    scored.sort(key=lambda item: -item[0])
    top_sc, top_ctx = scored[0]
    second_sc = scored[1][0] if len(scored) > 1 else 0.0
    if top_sc <= 0 or top_sc == second_sc:
        return None
    return top_ctx


def _build_academic_graph(conn, workspace_id, approved_only=0, processed_root=None):
    analyzed, link_rows = _load_workspace_inputs(
        conn, workspace_id, approved_only=approved_only, processed_root=processed_root
    )
    builder = _GraphBuilder(workspace_id)
    source_primary_node = {}

    handouts = [item for item in analyzed if item["doc_type"] == "course_handout"]
    used_course_keys = set()
    courses = {}
    courses_list = []

    for item in handouts:
        src = item["source"]
        spans = item["spans"]
        jdata = item["json_data"]
        sid = src["id"]
        course_name = _extract_course_name(src, jdata, spans)
        course_key = _make_course_key(course_name, src["name"], sid, used_course_keys)
        extracted_units = _extract_syllabus_units(src, jdata, spans)
        doc_topics = _clean_topics(
            (jdata.get("topics") or [])
            + [t for u in extracted_units for t in u["topics"]]
        )
        label = (
            f"{course_name} ({src['name']})"
            if course_name and course_name.casefold() not in src["name"].casefold()
            else src["name"]
        )
        node_id = f"course_handout:{sid}"
        first_span = spans[0] if spans else {}
        h_node = builder.add_node(
            node_id,
            label,
            "course_handout",
            doc_type="course_handout",
            source_id=sid,
            span_id=first_span.get("id"),
            loc=first_span.get("loc") or "",
            summary_tag=str(jdata.get("summary_tag") or "").strip()
            or f"Course Handout ({len(extracted_units)} units)",
            topics=doc_topics,
            preview=(first_span.get("body") or "")[:280],
            is_center=True,
            course_key=course_key,
            meta={"course_name": course_name, "course_key": course_key, "source_name": src["name"]},
        )
        source_primary_node[sid] = (node_id, "course_handout", src["name"])

        syllabus_units = {}
        for unit in extracted_units:
            u_num = unit["unit_number"]
            if u_num not in syllabus_units:
                syllabus_units[u_num] = unit
            else:
                existing_u = syllabus_units[u_num]
                existing_u["topics"] = _clean_topics(existing_u["topics"] + unit["topics"])
                if not existing_u["unit_title"] and unit["unit_title"]:
                    existing_u["unit_title"] = unit["unit_title"]

        ordered_units = [syllabus_units[k] for k in sorted(syllabus_units)]
        all_syllabus_topics = _clean_topics(
            [t for u in ordered_units for t in u["topics"]] + [u["unit_title"] for u in ordered_units],
            limit=80,
        )
        unit_nodes = {}
        for u in ordered_units:
            u_num = u["unit_number"]
            u_title = u["unit_title"]
            u_label = (
                f"Unit {u_num}: {u_title}"
                if u_title and not u_title.casefold().startswith(f"unit {u_num}")
                else (u_title or f"Unit {u_num}")
            )
            u_node_id = f"unit:{course_key}:{u_num}"
            u_key = f"{course_key}:u{u_num}"
            u_node = builder.add_node(
                u_node_id,
                u_label,
                "unit",
                unit_number=u_num,
                unit_title=u_title,
                doc_type="unit",
                source_id=u["source_id"] if "source_id" in u else sid,
                span_id=u.get("span_id"),
                loc=u.get("loc") or "",
                summary_tag=u.get("summary_tag") or u_label,
                topics=u.get("topics") or [],
                preview=u.get("preview") or u_label,
                course_key=course_key,
                unit_key=u_key,
                parent_id=node_id,
                meta={
                    "unit_number": u_num,
                    "unit_title": u_title,
                    "course_key": course_key,
                    "course_name": course_name,
                    "unit_key": u_key,
                    "parent_id": node_id,
                },
            )
            unit_nodes[u_num] = u_node
            builder.add_edge(
                node_id,
                u_node_id,
                "has_unit",
                style="solid",
                weight=2.0,
                evidence_span_id=u.get("span_id") or first_span.get("id"),
                source_id=sid,
                source_name=src["name"],
                loc=u.get("loc") or "",
                unit_number=u_num,
                course_key=course_key,
            )

        ctx = {
            "course_key": course_key,
            "course_name": course_name,
            "source": src,
            "handout_node": h_node,
            "syllabus_units": syllabus_units,
            "ordered_units": ordered_units,
            "all_syllabus_topics": all_syllabus_topics,
            "unit_nodes": unit_nodes,
            "unit_ppt_by_unit": {},
            "practice_sets_by_unit": {},
            "practice_qs_by_unit": {},
            "pyq_papers_by_unit": {},
            "pyq_qs_by_unit": {},
            "sig_tokens": _course_signature_tokens(course_name, src["name"], ordered_units),
            "unique_unit_titles": {
                (u.get("unit_title") or "").strip().casefold()
                for u in ordered_units
                if len((u.get("unit_title") or "").strip()) >= 4
            },
        }
        courses[course_key] = ctx
        courses_list.append(ctx)

    # Remove unit titles that appear in multiple courses from unique discriminators
    title_freq = {}
    for ctx in courses_list:
        for ut in ctx["unique_unit_titles"]:
            title_freq[ut] = title_freq.get(ut, 0) + 1
    for ctx in courses_list:
        ctx["unique_unit_titles"] = {ut for ut in ctx["unique_unit_titles"] if title_freq.get(ut, 0) == 1}

    pending_items = []
    all_practice_qs = []
    all_pyq_qs = []

    def ensure_pending_cluster():
        return builder.add_node(
            PENDING_CLUSTER_ID,
            PENDING_CLUSTER_LABEL,
            "pending_cluster",
            doc_type="pending_cluster",
            summary_tag="Documents awaiting Course Handout or unit alignment",
            preview=PENDING_CLUSTER_LABEL,
        )

    for item in analyzed:
        doc_type = item["doc_type"]
        if doc_type in ("course_handout", "generic"):
            continue
        src = item["source"]
        sid = src["id"]
        spans = item["spans"]
        jdata = item["json_data"]
        first_span = spans[0] if spans else {}
        combined_text = "\n".join((s.get("body") or "") for s in spans[:6])

        course_ctx = _resolve_item_course(src, jdata, spans, combined_text, courses_list)
        c_key = course_ctx["course_key"] if course_ctx else ""
        c_ordered_units = course_ctx["ordered_units"] if course_ctx else []
        c_syllabus_units = course_ctx["syllabus_units"] if course_ctx else {}
        c_unit_nodes = course_ctx["unit_nodes"] if course_ctx else {}
        c_all_topics = course_ctx["all_syllabus_topics"] if course_ctx else []

        doc_topics = _clean_topics(
            (jdata.get("topics") or [])
            + [t for ch in (jdata.get("chunks") or []) if isinstance(ch, dict) for t in (ch.get("topics") or [])]
            + [t for s in spans for t in _parse_json_list(s.get("topics_json"))]
            + _infer_topics_from_text(f"{src['name']}\n{combined_text}", syllabus_topics=c_all_topics)
        )
        doc_unit_hint = _parse_unit_num(jdata.get("unit_number"))
        doc_title_hint = str(jdata.get("unit_title") or "").strip()
        if doc_unit_hint is None:
            for s in spans:
                doc_unit_hint = _parse_unit_num(s.get("unit_number"))
                if doc_unit_hint is not None:
                    doc_title_hint = doc_title_hint or str(s.get("unit_title") or "")
                    break
        if doc_unit_hint is None:
            doc_unit_hint, hint_title = _extract_unit_hint(src["name"], "", combined_text[:500])
            doc_title_hint = doc_title_hint or hint_title

        if doc_type == "unit_ppt":
            node_id = f"unit_ppt:{sid}"
            matched_units = []
            if course_ctx is not None:
                if doc_unit_hint is not None:
                    matched_units = _match_unit(
                        doc_unit_hint, doc_title_hint, doc_topics, combined_text, c_ordered_units
                    )
                else:
                    chunk_units = []
                    for ch in (jdata.get("chunks") or []):
                        if isinstance(ch, dict):
                            cu = _parse_unit_num(ch.get("unit_number"))
                            if cu is not None and cu in c_unit_nodes and cu not in chunk_units:
                                chunk_units.append(cu)
                    for s in spans:
                        su = _parse_unit_num(s.get("unit_number"))
                        if su is None:
                            su, _ = _extract_unit_hint(s.get("body") or "", s.get("loc") or "", "")
                        if su is not None and su in c_unit_nodes and su not in chunk_units:
                            chunk_units.append(su)
                    if chunk_units:
                        matched_units = chunk_units
                    else:
                        matched_units = _match_unit(
                            None, doc_title_hint, doc_topics, combined_text, c_ordered_units
                        )
            ppt_unit = matched_units[0] if len(matched_units) == 1 else (doc_unit_hint if doc_unit_hint in c_syllabus_units else None)
            ppt_unit_title = (
                c_syllabus_units[ppt_unit]["unit_title"]
                if ppt_unit in c_syllabus_units
                else doc_title_hint
            )
            ppt_unit_key = f"{c_key}:u{ppt_unit}" if (c_key and ppt_unit is not None) else ""
            ppt_parent = c_unit_nodes[matched_units[0]]["node_id"] if (matched_units and matched_units[0] in c_unit_nodes) else ""
            ppt_node = builder.add_node(
                node_id,
                src["name"],
                "unit_ppt",
                unit_number=ppt_unit,
                unit_title=ppt_unit_title,
                doc_type="unit_ppt",
                source_id=sid,
                span_id=first_span.get("id"),
                loc=first_span.get("loc") or "",
                summary_tag=str(jdata.get("summary_tag") or "").strip()
                or _make_summary_tag(combined_text, fallback=src["name"]),
                topics=doc_topics,
                preview=(first_span.get("body") or "")[:280],
                course_key=c_key,
                unit_key=ppt_unit_key,
                parent_id=ppt_parent,
                meta={"source_name": src["name"], "matched_units": matched_units, "course_key": c_key},
            )
            source_primary_node[sid] = (node_id, "unit_ppt", src["name"])
            if matched_units and course_ctx is not None:
                for u_num in matched_units:
                    course_ctx["unit_ppt_by_unit"].setdefault(u_num, []).append(ppt_node)
                    builder.add_edge(
                        c_unit_nodes[u_num]["node_id"],
                        node_id,
                        "taught_in",
                        style="solid",
                        weight=1.8,
                        evidence_span_id=first_span.get("id"),
                        source_id=sid,
                        source_name=src["name"],
                        loc=first_span.get("loc") or "",
                        unit_number=u_num,
                        course_key=c_key,
                    )
            else:
                pending_items.append((ppt_node, src["name"], first_span.get("id"), first_span.get("loc") or ""))

        elif doc_type == "practice_question":
            _register_question_doc(
                builder,
                item,
                doc_type="practice_question",
                container_type="practice_set",
                item_type="practice_question",
                contains_rel="contains_question",
                default_summary_prefix="Practice Set",
                doc_unit_hint=doc_unit_hint,
                doc_title_hint=doc_title_hint,
                doc_topics=doc_topics,
                combined_text=combined_text,
                ordered_units=c_ordered_units,
                syllabus_units=c_syllabus_units,
                unit_nodes=c_unit_nodes,
                course_key=c_key,
                all_syllabus_topics=c_all_topics,
                source_primary_node=source_primary_node,
                containers_by_unit=course_ctx["practice_sets_by_unit"] if course_ctx else {},
                items_by_unit=course_ctx["practice_qs_by_unit"] if course_ctx else {},
                all_items=all_practice_qs,
                pending_items=pending_items,
            )

        elif doc_type == "pyq":
            _register_question_doc(
                builder,
                item,
                doc_type="pyq",
                container_type="pyq_paper",
                item_type="pyq_question",
                contains_rel="contains_pyq",
                default_summary_prefix="PYQ Paper",
                doc_unit_hint=doc_unit_hint,
                doc_title_hint=doc_title_hint,
                doc_topics=doc_topics,
                combined_text=combined_text,
                ordered_units=c_ordered_units,
                syllabus_units=c_syllabus_units,
                unit_nodes=c_unit_nodes,
                course_key=c_key,
                all_syllabus_topics=c_all_topics,
                source_primary_node=source_primary_node,
                containers_by_unit=course_ctx["pyq_papers_by_unit"] if course_ctx else {},
                items_by_unit=course_ctx["pyq_qs_by_unit"] if course_ctx else {},
                all_items=all_pyq_qs,
                pending_items=pending_items,
            )

    # Attach Standard Path vs Fallback Path per course + unit
    fallback_units = []
    standard_units = []
    total_units_count = 0
    for course_ctx in courses_list:
        c_key = course_ctx["course_key"]
        c_unit_nodes = course_ctx["unit_nodes"]
        for u in course_ctx["ordered_units"]:
            total_units_count += 1
            u_num = u["unit_number"]
            anchors = course_ctx["unit_ppt_by_unit"].get(u_num) or [c_unit_nodes[u_num]]
            u_psets = course_ctx["practice_sets_by_unit"].get(u_num) or {}
            u_pqs = course_ctx["practice_qs_by_unit"].get(u_num) or []
            u_papers = course_ctx["pyq_papers_by_unit"].get(u_num) or {}
            u_pyq_qs = course_ctx["pyq_qs_by_unit"].get(u_num) or []

            has_practice = bool(u_psets or u_pqs)
            has_pyq = bool(u_papers or u_pyq_qs)

            c_unit_nodes[u_num]["meta"].update(
                {
                    "has_ppt": bool(course_ctx["unit_ppt_by_unit"].get(u_num)),
                    "has_practice": has_practice,
                    "has_pyq": has_pyq,
                    "uses_fallback": bool(has_pyq and not has_practice),
                }
            )

            if has_practice:
                if has_pyq:
                    standard_units.append(u_num)
                for anchor in anchors:
                    for pset in sorted(u_psets.values(), key=lambda n: n["label"].casefold()):
                        if not pset.get("parent_id"):
                            pset["parent_id"] = anchor["node_id"]
                        builder.add_edge(
                            anchor["node_id"],
                            pset["node_id"],
                            "practiced_in",
                            style="solid",
                            weight=1.6,
                            evidence_span_id=pset["span_id"],
                            source_id=pset["source_id"],
                            source_name=pset["meta"].get("source_name") or pset["label"],
                            loc=pset["loc"],
                            unit_number=u_num,
                            course_key=c_key,
                        )
                if has_pyq:
                    for paper_id, paper in sorted(u_papers.items(), key=lambda kv: kv[1]["label"].casefold()):
                        paper_pyq_topics = set()
                        for pq_item in u_pyq_qs:
                            if pq_item["meta"].get("parent_paper_id") == paper_id:
                                paper_pyq_topics.update(_topic_map(pq_item["topics"]).keys())
                        topic_matched_pqs = [
                            pq
                            for pq in u_pqs
                            if paper_pyq_topics and (set(_topic_map(pq["topics"]).keys()) & paper_pyq_topics)
                        ]
                        prep_sources = topic_matched_pqs if topic_matched_pqs else u_pqs
                        if prep_sources:
                            if not paper.get("parent_id"):
                                paper["parent_id"] = prep_sources[0]["node_id"]
                            for pq in prep_sources:
                                builder.add_edge(
                                    pq["node_id"],
                                    paper_id,
                                    "prepares_for",
                                    style="solid",
                                    weight=1.5,
                                    evidence_span_id=pq["span_id"],
                                    source_id=pq["source_id"],
                                    source_name=pq["meta"].get("source_name") or pq["label"],
                                    loc=pq["loc"],
                                    unit_number=u_num,
                                    course_key=c_key,
                                )
                        else:
                            for pset in sorted(u_psets.values(), key=lambda n: n["label"].casefold()):
                                if not paper.get("parent_id"):
                                    paper["parent_id"] = pset["node_id"]
                                builder.add_edge(
                                    pset["node_id"],
                                    paper_id,
                                    "prepares_for",
                                    style="solid",
                                    weight=1.5,
                                    evidence_span_id=pset["span_id"],
                                    source_id=pset["source_id"],
                                    source_name=pset["meta"].get("source_name") or pset["label"],
                                    loc=pset["loc"],
                                    unit_number=u_num,
                                    course_key=c_key,
                                )
            elif has_pyq:
                fallback_units.append(u_num)
                for anchor in anchors:
                    for paper_id, paper in sorted(u_papers.items(), key=lambda kv: kv[1]["label"].casefold()):
                        if not paper.get("parent_id"):
                            paper["parent_id"] = anchor["node_id"]
                        builder.add_edge(
                            anchor["node_id"],
                            paper_id,
                            "direct_pyq_fallback",
                            style="solid",
                            weight=1.6,
                            evidence_span_id=paper["span_id"],
                            source_id=paper["source_id"],
                            source_name=paper["meta"].get("source_name") or paper["label"],
                            loc=paper["loc"],
                            unit_number=u_num,
                            course_key=c_key,
                        )

    # Pending syllabus attachments
    if pending_items:
        ensure_pending_cluster()
        for p_node, s_name, sp_id, sp_loc in pending_items:
            if not p_node.get("parent_id"):
                p_node["parent_id"] = PENDING_CLUSTER_ID
            builder.add_edge(
                p_node["node_id"],
                PENDING_CLUSTER_ID,
                "pending_syllabus",
                style="solid",
                weight=0.8,
                evidence_span_id=sp_id,
                source_id=p_node["source_id"],
                source_name=s_name,
                loc=sp_loc,
            )

    # Secondary dashed cross-links (`shares_topic`) - scoped within same course when courses exist
    def q_sort_key(node):
        return (
            0 if node["node_type"] == "practice_question" else 1,
            (node["meta"].get("source_name") or "").casefold(),
            node["loc"].casefold(),
            node["label"].casefold(),
        )

    cross_link_count = 0
    seen_pairs = set()

    def maybe_add_cross_link(n1, n2):
        nonlocal cross_link_count
        if n1["node_id"] == n2["node_id"]:
            return
        c1 = n1.get("course_key") or ""
        c2 = n2.get("course_key") or ""
        if (c1 or c2) and c1 != c2:
            return
        first, second = (n1, n2) if q_sort_key(n1) <= q_sort_key(n2) else (n2, n1)
        t1 = _topic_map(first["topics"])
        t2 = _topic_map(second["topics"])
        shared_keys = sorted(set(t1.keys()) & set(t2.keys()))
        shared_labels = [t1[k] for k in shared_keys]
        if not shared_labels:
            for k1, lbl1 in t1.items():
                for k2 in t2.keys():
                    if (len(k1) >= 4 and f" {k1} " in f" {k2} ") or (
                        len(k2) >= 4 and f" {k2} " in f" {k1} "
                    ):
                        shared_labels.append(lbl1 if len(k1) <= len(k2) else t2[k2])
        if not shared_labels:
            return
        pair_key = (first["node_id"], second["node_id"])
        if pair_key in seen_pairs:
            return
        seen_pairs.add(pair_key)
        shared_display = sorted(set(shared_labels), key=str.casefold)
        builder.add_edge(
            first["node_id"],
            second["node_id"],
            "shares_topic",
            style="dashed",
            weight=float(len(shared_display)),
            evidence_span_id=first["span_id"],
            source_id=first["source_id"],
            source_name=first["meta"].get("source_name") or first["label"],
            loc=first["loc"],
            shared_topics=shared_display,
            course_key=c1 or c2,
            is_inferred=True,
            meta={
                "shared_topics": shared_display,
                "unit_numbers": sorted(
                    {u for u in (first["unit_number"], second["unit_number"]) if u is not None}
                ),
            },
        )
        cross_link_count += 1

    for pq in all_practice_qs:
        for pyq_q in all_pyq_qs:
            maybe_add_cross_link(pq, pyq_q)

    for i, q1 in enumerate(all_pyq_qs):
        for q2 in all_pyq_qs[i + 1 :]:
            if q1["source_id"] != q2["source_id"]:
                maybe_add_cross_link(q1, q2)

    # Preserve/merge explicit, reviewed, suggested, and mention edges from link table
    link_groups = {}
    for row in link_rows:
        raw_a = (row.get("a") or "").strip()
        rel = row["rel"]
        b_label = row["b"]
        sid = row["s"]
        if not raw_a:
            if sid in source_primary_node:
                a_id, a_type, a_label = source_primary_node[sid]
            else:
                a_id, a_type, a_label = f"source:{sid}", "source", row["name"]
            g_key = ("source", row["name"].casefold(), rel, b_label.casefold())
        else:
            a_id, a_type, a_label = f"entity:{raw_a.casefold()}", "entity", raw_a
            g_key = ("entity", raw_a.casefold(), rel, b_label.casefold())

        b_id = f"entity:{b_label.casefold()}"
        entry = link_groups.get(g_key)
        if entry is None:
            entry = {
                "a_id": a_id,
                "a_type": a_type,
                "a_label": a_label,
                "rel": rel,
                "b_id": b_id,
                "b_label": b_label,
                "rows": [],
                "evidences": set(),
                "source_ids": set(),
            }
            link_groups[g_key] = entry
        entry["rows"].append(row)
        entry["evidences"].add(row["evidence"])
        entry["source_ids"].add(sid)

    for entry in link_groups.values():
        rep = min(entry["rows"], key=lambda r: (r["name"].casefold(), r["loc"], r["id"]))
        if entry["a_id"] not in builder.nodes:
            builder.add_node(
                entry["a_id"],
                entry["a_label"],
                entry["a_type"],
                source_id=rep["s"] if entry["a_type"] == "source" else None,
                span_id=rep["evidence"] if entry["a_type"] == "source" else None,
                loc=rep["loc"] if entry["a_type"] == "source" else "",
                meta={"source_ids": sorted(entry["source_ids"])},
            )
        else:
            sids = set(builder.nodes[entry["a_id"]]["meta"].get("source_ids") or [])
            sids.update(entry["source_ids"])
            builder.nodes[entry["a_id"]]["meta"]["source_ids"] = sorted(sids)

        builder.add_node(
            entry["b_id"],
            entry["b_label"],
            "entity",
            meta={"source_ids": sorted(entry["source_ids"])},
        )
        builder.add_edge(
            entry["a_id"],
            entry["b_id"],
            entry["rel"],
            style="solid",
            weight=float(len(entry["evidences"])),
            evidence_span_id=rep["evidence"],
            source_id=rep["s"],
            source_name=rep["name"],
            loc=rep["loc"],
            support_count=len(entry["evidences"]),
            meta={
                "source_ids": sorted(entry["source_ids"]),
                "from_link_table": True,
                "raw_link_count": len(entry["rows"]),
            },
        )

    stats = {
        "unit_count": total_units_count,
        "course_count": len(courses_list),
        "courses": [{"course_key": c["course_key"], "course_name": c["course_name"]} for c in courses_list],
        "fallback_units": sorted(set(fallback_units)),
        "standard_units": sorted(set(standard_units)),
        "pending_count": len(pending_items),
        "cross_link_count": cross_link_count,
        "has_course_handout": bool(handouts),
    }
    coverage = _compute_coverage(analyzed, builder.edges)
    return builder.nodes, builder.edges, stats, coverage


def _compute_coverage(analyzed, edges_dict):
    edge_counts = {}
    semantic_counts = {}
    for edge in edges_dict.values():
        rel = edge["rel"]
        is_semantic = rel not in NON_SEMANTIC_RELS
        sids = set(edge["meta"].get("source_ids") or [])
        if edge["source_id"] is not None:
            sids.add(edge["source_id"])
        for sid in sids:
            edge_counts[sid] = edge_counts.get(sid, 0) + 1
            if is_semantic:
                semantic_counts[sid] = semantic_counts.get(sid, 0) + 1

    ready = []
    for item in analyzed:
        src = item["source"]
        sid = src["id"]
        ready.append(
            {
                "id": sid,
                "name": src["name"],
                "role": src.get("role") or "",
                "year": src.get("year"),
                "edge_count": edge_counts.get(sid, 0),
                "semantic_edge_count": semantic_counts.get(sid, 0),
            }
        )
    ready.sort(key=lambda r: r["name"].casefold())
    return {
        "ready_sources": len(ready),
        "sources_with_edges": sum(1 for r in ready if r["edge_count"] > 0),
        "sources_with_semantic_edges": sum(1 for r in ready if r["semantic_edge_count"] > 0),
        "zero_edge_sources": [
            {"id": r["id"], "name": r["name"], "role": r["role"], "year": r["year"]}
            for r in ready
            if r["edge_count"] == 0
        ],
        "zero_semantic_edge_sources": [
            {
                "id": r["id"],
                "name": r["name"],
                "role": r["role"],
                "year": r["year"],
                "edge_count": r["edge_count"],
            }
            for r in ready
            if r["semantic_edge_count"] == 0
        ],
    }


def rebuild_academic_graph(conn, workspace_id, approved_only=0, processed_root=None):
    """Rebuild and persist kg_node and kg_edge for workspace_id."""
    ensure_graph_schema(conn)
    nodes, edges, stats, coverage = _build_academic_graph(
        conn, workspace_id, approved_only=approved_only, processed_root=processed_root
    )
    conn.execute("delete from kg_edge where w=?", (workspace_id,))
    conn.execute("delete from kg_node where w=?", (workspace_id,))

    node_rows = [
        (
            workspace_id,
            n["node_id"],
            n["label"],
            n["node_type"],
            n["color"],
            n["unit_number"],
            n["unit_title"],
            n["doc_type"],
            n["source_id"],
            n["span_id"],
            n["loc"],
            n["summary_tag"],
            n["topics_json"],
            n["preview"],
            1 if n["is_center"] else 0,
            n.get("course_key") or "",
            n.get("unit_key") or "",
            n.get("parent_id") or "",
            json.dumps(n["meta"]),
        )
        for n in nodes.values()
    ]
    edge_rows = [
        (
            workspace_id,
            e["edge_id"],
            e["src_id"],
            e["dst_id"],
            e["rel"],
            e["style"],
            e["weight"],
            e["evidence_span_id"],
            e["source_id"],
            e.get("course_key") or "",
            1 if (e.get("is_inferred") or (e.get("meta") or {}).get("is_inferred")) else 0,
            json.dumps(e["meta"]),
        )
        for e in edges.values()
    ]
    if node_rows:
        conn.executemany(
            "insert into kg_node("
            "w,node_id,label,node_type,color,unit_number,unit_title,doc_type,"
            "source_id,span_id,loc,summary_tag,topics_json,preview,is_center,"
            "course_key,unit_key,parent_id,meta_json"
            ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            node_rows,
        )
    if edge_rows:
        conn.executemany(
            "insert into kg_edge("
            "w,edge_id,src_id,dst_id,rel,style,weight,evidence_span_id,source_id,"
            "course_key,is_inferred,meta_json"
            ") values(?,?,?,?,?,?,?,?,?,?,?,?)",
            edge_rows,
        )
    return {
        "stats": stats,
        "coverage": coverage,
        "node_count": len(node_rows),
        "edge_count": len(edge_rows),
    }


def _load_persisted_graph(conn, workspace_id, approved_only=0):
    if not _table_exists(conn, "kg_node") or not _table_exists(conn, "kg_edge"):
        return None
    node_rows = conn.execute(
        "select * from kg_node where w=?", (workspace_id,)
    ).fetchall()
    edge_rows = conn.execute(
        "select * from kg_edge where w=?", (workspace_id,)
    ).fetchall()

    src_cols = _table_columns(conn, "source")
    role_expr = "coalesce(s.role, '')" if "role" in src_cols else "''"
    year_expr = "s.year" if "year" in src_cols else "null"
    ready_rows = conn.execute(
        f"select s.id, s.name, {role_expr} role, {year_expr} year "
        f"from source s where {READY_SCOPE_SQL} order by s.name",
        (workspace_id, approved_only),
    ).fetchall()
    ready_sources = {_row_dict(r)["id"]: _row_dict(r) for r in ready_rows}

    if not node_rows and ready_sources:
        return None
    if not node_rows and not ready_sources:
        return {}, {}, ready_sources

    # If approved_only=1 and persisted nodes reference unapproved sources, rebuild in-memory
    # so fallback/standard paths recompute accurately for approved sources only.
    if approved_only:
        persisted_sids = set()
        for r in node_rows:
            d = _row_dict(r)
            if d.get("source_id") is not None:
                persisted_sids.add(d["source_id"])
            persisted_sids.update(_parse_json_dict(d.get("meta_json")).get("source_ids") or [])
        if persisted_sids - set(ready_sources.keys()):
            return None

    # Detect stale persisted graph relative to link table
    if _table_exists(conn, "link"):
        link_count = conn.execute(
            "select count(*) from link l join span p on p.id=l.p join source s on s.id=p.s "
            f"where {READY_SCOPE_SQL}",
            (workspace_id, approved_only),
        ).fetchone()[0]
        persisted_raw_links = sum(
            _parse_json_dict(r["meta_json"]).get("raw_link_count") or 0
            for r in edge_rows
            if _parse_json_dict(r["meta_json"]).get("from_link_table")
        )
        if link_count != persisted_raw_links:
            return None

    nodes = {}
    for r in node_rows:
        d = _row_dict(r)
        meta = _parse_json_dict(d.get("meta_json"))
        sids = set(meta.get("source_ids") or [])
        if d.get("source_id") is not None:
            sids.add(d["source_id"])
        if sids and not (sids & set(ready_sources.keys())):
            continue
        topics = _parse_json_list(d.get("topics_json"))
        nodes[d["node_id"]] = {
            "node_id": d["node_id"],
            "id": d["node_id"],
            "label": d["label"],
            "node_type": d["node_type"],
            "color": d["color"],
            "unit_number": d["unit_number"],
            "unit_title": d["unit_title"],
            "doc_type": d["doc_type"],
            "source_id": d["source_id"],
            "span_id": d["span_id"],
            "loc": d["loc"],
            "summary_tag": d["summary_tag"],
            "topics": topics,
            "topics_json": d.get("topics_json") or "[]",
            "preview": d["preview"],
            "is_center": bool(d["is_center"]),
            "course_key": d.get("course_key") or meta.get("course_key") or "",
            "unit_key": d.get("unit_key") or meta.get("unit_key") or "",
            "parent_id": d.get("parent_id") or meta.get("parent_id") or "",
            "meta": meta,
        }

    edges = {}
    for r in edge_rows:
        d = _row_dict(r)
        if d["src_id"] not in nodes or d["dst_id"] not in nodes:
            continue
        meta = _parse_json_dict(d.get("meta_json"))
        sids = set(meta.get("source_ids") or [])
        if d.get("source_id") is not None:
            sids.add(d["source_id"])
        if sids and not (sids & set(ready_sources.keys())):
            continue
        edges[d["edge_id"]] = {
            "edge_id": d["edge_id"],
            "src_id": d["src_id"],
            "dst_id": d["dst_id"],
            "rel": d["rel"],
            "style": d["style"] or "solid",
            "weight": float(d["weight"] if d["weight"] is not None else 1.0),
            "evidence_span_id": d["evidence_span_id"],
            "source_id": d["source_id"],
            "course_key": d.get("course_key") or meta.get("course_key") or "",
            "is_inferred": bool(d.get("is_inferred") or meta.get("is_inferred")),
            "meta": meta,
        }

    # Prune shared unit/pending/entity nodes left isolated after approved_only filtering
    if approved_only and ready_sources != {
        _row_dict(r)["id"]: _row_dict(r)
        for r in conn.execute(
            f"select s.id, s.name from source s where {READY_SCOPE_SQL}", (workspace_id, 0)
        ).fetchall()
    }:
        connected = set()
        for e in edges.values():
            connected.add(e["src_id"])
            connected.add(e["dst_id"])
        nodes = {
            nid: n
            for nid, n in nodes.items()
            if nid in connected or (n.get("source_id") in ready_sources)
        }
    return nodes, edges, ready_sources


def _edge_tier(rel):
    if rel.startswith("Reviewed: ") or rel in PRIMARY_ACADEMIC_RELS:
        return 0
    if rel == "mentions":
        return 3
    if rel.startswith("Suggested: ") or rel == "pending_syllabus":
        return 2
    return 1


def _format_edge(edge, nodes):
    src = nodes[edge["src_id"]]
    dst = nodes[edge["dst_id"]]
    meta = edge.get("meta") or {}
    source_name = meta.get("source_name") or src["label"]
    shared_topics = meta.get("shared_topics") or []
    sids = meta.get("source_ids") or ([] if edge["source_id"] is None else [edge["source_id"]])
    return {
        "id": edge["edge_id"],
        "edge_id": edge["edge_id"],
        "src_id": edge["src_id"],
        "dst_id": edge["dst_id"],
        "a_id": edge["src_id"],
        "b_id": edge["dst_id"],
        "a": src["label"],
        "rel": edge["rel"],
        "b": dst["label"],
        "a_type": src["node_type"],
        "b_type": dst["node_type"],
        "style": edge["style"],
        "weight": edge["weight"],
        "evidence": edge["evidence_span_id"],
        "s": edge["source_id"],
        "name": source_name,
        "loc": meta.get("loc") or "",
        "support_count": int(meta.get("support_count") or 1),
        "source_count": len(sids) if sids else 1,
        "shared_topics": shared_topics,
        "unit_number": meta.get("unit_number"),
        "course_key": edge.get("course_key") or meta.get("course_key") or "",
        "is_inferred": bool(edge.get("is_inferred") or meta.get("is_inferred")),
        "_source_ids": set(sids),
        "_tier": _edge_tier(edge["rel"]),
    }


def _balance_edges(formatted_edges, limit=180):
    def round_robin(items):
        buckets = {}
        for item in items:
            buckets.setdefault((item["name"] or "").casefold(), []).append(item)
        ordered_sources = sorted(buckets.keys())
        for key in ordered_sources:
            buckets[key].sort(
                key=lambda e: (
                    e["_tier"],
                    -e["support_count"],
                    e["a"].casefold(),
                    e["rel"].casefold(),
                    e["b"].casefold(),
                )
            )
        out = []
        idx = 0
        while len(out) < limit:
            progressed = False
            for key in ordered_sources:
                bucket = buckets[key]
                if idx < len(bucket):
                    out.append(bucket[idx])
                    progressed = True
                    if len(out) >= limit:
                        break
            if not progressed:
                break
            idx += 1
        return out

    primary = [e for e in formatted_edges if e["_tier"] == 0]
    semantic = [e for e in formatted_edges if e["_tier"] in (1, 2)]
    mentions = [e for e in formatted_edges if e["_tier"] == 3]

    picked = round_robin(primary)
    if len(picked) < limit and semantic:
        picked.extend(round_robin(semantic)[: limit - len(picked)])
    if len(picked) < limit and mentions:
        picked.extend(round_robin(mentions)[: limit - len(picked)])
    return [{k: v for k, v in item.items() if not k.startswith("_")} for item in picked[:limit]]


def _stats_from_graph(nodes, edges):
    unit_nodes = [n for n in nodes.values() if n["node_type"] == "unit"]
    fallback_units = sorted(
        {
            e["meta"].get("unit_number")
            for e in edges.values()
            if e["rel"] == "direct_pyq_fallback" and e["meta"].get("unit_number") is not None
        }
    )
    standard_units = sorted(
        {
            e["meta"].get("unit_number")
            for e in edges.values()
            if e["rel"] == "prepares_for" and e["meta"].get("unit_number") is not None
        }
    )
    pending_count = sum(1 for e in edges.values() if e["rel"] == "pending_syllabus")
    cross_link_count = sum(1 for e in edges.values() if e["rel"] == "shares_topic")
    return {
        "unit_count": len(unit_nodes),
        "fallback_units": fallback_units,
        "standard_units": standard_units,
        "pending_count": pending_count,
        "cross_link_count": cross_link_count,
        "has_course_handout": any(n["node_type"] == "course_handout" for n in nodes.values()),
    }


def _coverage_from_graph(ready_sources, edges):
    edge_counts = {}
    semantic_counts = {}
    for edge in edges.values():
        is_semantic = edge["rel"] not in NON_SEMANTIC_RELS
        sids = set(edge["meta"].get("source_ids") or [])
        if edge["source_id"] is not None:
            sids.add(edge["source_id"])
        for sid in sids:
            edge_counts[sid] = edge_counts.get(sid, 0) + 1
            if is_semantic:
                semantic_counts[sid] = semantic_counts.get(sid, 0) + 1

    ordered = sorted(ready_sources.values(), key=lambda r: r["name"].casefold())
    return {
        "ready_sources": len(ordered),
        "sources_with_edges": sum(1 for r in ordered if edge_counts.get(r["id"], 0) > 0),
        "sources_with_semantic_edges": sum(1 for r in ordered if semantic_counts.get(r["id"], 0) > 0),
        "zero_edge_sources": [
            {"id": r["id"], "name": r["name"], "role": r.get("role") or "", "year": r.get("year")}
            for r in ordered
            if edge_counts.get(r["id"], 0) == 0
        ],
        "zero_semantic_edge_sources": [
            {
                "id": r["id"],
                "name": r["name"],
                "role": r.get("role") or "",
                "year": r.get("year"),
                "edge_count": edge_counts.get(r["id"], 0),
            }
            for r in ordered
            if semantic_counts.get(r["id"], 0) == 0
        ],
    }


def _get_graph_state(conn, workspace_id, approved_only=0, processed_root=None):
    persisted = _load_persisted_graph(conn, workspace_id, approved_only=approved_only)
    if persisted is not None:
        nodes, edges, ready_sources = persisted
        stats = _stats_from_graph(nodes, edges)
        coverage = _coverage_from_graph(ready_sources, edges)
        return nodes, edges, stats, coverage

    nodes, edges, stats, coverage = _build_academic_graph(
        conn, workspace_id, approved_only=approved_only, processed_root=processed_root
    )
    return nodes, edges, stats, coverage


def _node_sort_key(node):
    return (
        0 if node.get("is_center") else 1,
        NODE_TYPE_ORDER.get(node.get("node_type"), 10),
        node.get("unit_number") if node.get("unit_number") is not None else 9999,
        (node.get("label") or "").casefold(),
    )


def _format_node(node):
    return {
        "id": node["node_id"],
        "node_id": node["node_id"],
        "label": node["label"],
        "node_type": node["node_type"],
        "color": node["color"],
        "unit_number": node["unit_number"],
        "unit_title": node["unit_title"],
        "doc_type": node["doc_type"],
        "source_id": node["source_id"],
        "span_id": node["span_id"],
        "loc": node["loc"],
        "summary_tag": node["summary_tag"],
        "topics": list(node["topics"]),
        "topics_json": node["topics_json"],
        "preview": node["preview"],
        "is_center": bool(node["is_center"]),
        "course_key": node.get("course_key") or (node.get("meta") or {}).get("course_key") or "",
        "unit_key": node.get("unit_key") or (node.get("meta") or {}).get("unit_key") or "",
        "parent_id": node.get("parent_id") or (node.get("meta") or {}).get("parent_id") or "",
        "meta": dict(node["meta"]),
    }


def get_graph_payload(
    conn,
    workspace_id,
    approved_only=0,
    q="",
    node_type="",
    unit=None,
    source_id=None,
    node_id=None,
    relation="",
    limit=180,
    node="",
):
    """Return filtered nodes, balanced edges, stats, and coverage for the graph UI."""
    nodes, edges, stats, coverage = _get_graph_state(
        conn, workspace_id, approved_only=approved_only
    )

    unit_int = None
    if unit is not None and str(unit).strip() != "":
        unit_int = _parse_unit_num(unit)
        if unit_int is None:
            return {
                "nodes": [],
                "edges": [],
                "stats": stats,
                "coverage": coverage,
                "truncated": False,
                "total_edges": 0,
            }

    src_int = int(source_id) if source_id is not None and str(source_id).strip() != "" else None
    rel_cf = (relation or "").strip().casefold()
    nt_cf = (node_type or "").strip().casefold()
    q_cf = (q or "").strip().casefold()
    node_cf = (node or "").strip().casefold()
    target_nid = (node_id or "").strip()
    if target_nid and target_nid not in nodes:
        um = re.fullmatch(r"unit:(\d+)", target_nid)
        if um:
            u_suff = f":{um.group(1)}"
            matches = [nid for nid, n in nodes.items() if n.get("node_type") == "unit" and nid.endswith(u_suff)]
            if len(matches) == 1:
                target_nid = matches[0]

    formatted = [_format_edge(e, nodes) for e in edges.values()]

    if rel_cf:
        formatted = [e for e in formatted if e["rel"].casefold() == rel_cf]

    if src_int is not None:
        formatted = [
            e
            for e in formatted
            if src_int in e["_source_ids"]
            or e["s"] == src_int
            or nodes[e["src_id"]].get("source_id") == src_int
            or nodes[e["dst_id"]].get("source_id") == src_int
        ]

    if target_nid:
        formatted = [
            e for e in formatted if e["src_id"] == target_nid or e["dst_id"] == target_nid
        ]

    if node_cf:
        formatted = [
            e
            for e in formatted
            if (nt_cf and (
                (e["a_type"] == nt_cf and e["a"].casefold() == node_cf)
                or (e["b_type"] == nt_cf and e["b"].casefold() == node_cf)
            ))
            or (not nt_cf and (e["a"].casefold() == node_cf or e["b"].casefold() == node_cf))
        ]
    elif nt_cf:
        formatted = [
            e for e in formatted if e["a_type"].casefold() == nt_cf or e["b_type"].casefold() == nt_cf
        ]

    if unit_int is not None:
        def edge_in_unit(e):
            if e["unit_number"] is not None:
                return e["unit_number"] == unit_int
            src_u = nodes[e["src_id"]].get("unit_number")
            dst_u = nodes[e["dst_id"]].get("unit_number")
            return src_u == unit_int or dst_u == unit_int

        formatted = [e for e in formatted if edge_in_unit(e)]

    if q_cf:
        def matches_query(e):
            if q_cf in e["a"].casefold() or q_cf in e["b"].casefold() or q_cf in e["rel"].casefold():
                return True
            if any(q_cf in t.casefold() for t in e["shared_topics"]):
                return True
            src_n = nodes[e["src_id"]]
            dst_n = nodes[e["dst_id"]]
            for n in (src_n, dst_n):
                if q_cf in (n.get("summary_tag") or "").casefold():
                    return True
                if any(q_cf in t.casefold() for t in (n.get("topics") or [])):
                    return True
            return False

        formatted = [e for e in formatted if matches_query(e)]

    total_edges = len(formatted)
    kept_edges = _balance_edges(formatted, limit=limit)
    truncated = total_edges > limit

    has_filter = any([rel_cf, src_int is not None, target_nid, node_cf, nt_cf, unit_int is not None, q_cf])
    kept_node_ids = set()
    for e in kept_edges:
        kept_node_ids.add(e["src_id"])
        kept_node_ids.add(e["dst_id"])

    if not has_filter:
        kept_node_ids.update(nodes.keys())
    else:
        for nid, n in nodes.items():
            if target_nid and nid == target_nid:
                kept_node_ids.add(nid)
            elif not kept_edges:
                if nt_cf and n["node_type"].casefold() != nt_cf:
                    continue
                if unit_int is not None and n.get("unit_number") != unit_int:
                    continue
                if src_int is not None and n.get("source_id") != src_int:
                    continue
                if q_cf and q_cf not in (n.get("label") or "").casefold():
                    continue
                if nt_cf or unit_int is not None or src_int is not None or q_cf:
                    kept_node_ids.add(nid)

    kept_nodes = sorted(
        [_format_node(nodes[nid]) for nid in kept_node_ids if nid in nodes],
        key=_node_sort_key,
    )

    return {
        "nodes": kept_nodes,
        "edges": kept_edges,
        "stats": stats,
        "coverage": coverage,
        "truncated": truncated,
        "total_edges": total_edges,
    }


def _node_to_candidate(conn, node, source_names):
    sid = node.get("source_id")
    if sid is None:
        return None
    span_id = node.get("span_id")
    loc = node.get("loc") or ""
    if span_id is None:
        row = conn.execute(
            "select id, loc from span where s=? order by id limit 1", (sid,)
        ).fetchone()
        if row is None:
            return None
        span_id = row["id"]
        loc = loc or row["loc"]
    return {
        "id": span_id,
        "s": sid,
        "name": (node.get("meta") or {}).get("source_name") or source_names.get(sid) or node["label"],
        "loc": loc,
        "doc_type": node.get("doc_type") or "",
        "unit_number": node.get("unit_number"),
        "unit_title": node.get("unit_title") or "",
        "topics": list(node.get("topics") or []),
        "summary_tag": node.get("summary_tag") or "",
        "page_num": _extract_page_num(loc),
        "superseded": False,
    }


def _collect_candidates(conn, nodes_list):
    if not nodes_list:
        return []
    sids = {n.get("source_id") for n in nodes_list if n.get("source_id") is not None}
    source_names = {}
    if sids:
        marks = ",".join("?" for _ in sids)
        for row in conn.execute(f"select id, name from source where id in ({marks})", tuple(sids)).fetchall():
            source_names[row["id"]] = row["name"]
    candidates = []
    seen_spans = set()
    for node in nodes_list:
        cand = _node_to_candidate(conn, node, source_names)
        if cand and cand["id"] not in seen_spans:
            seen_spans.add(cand["id"])
            candidates.append(cand)
    return candidates


def query_graph(conn, workspace_id, question, approved_only=0, processed_root=None):
    """Answer structural GRAPH_QUERY questions directly from the graph and JSON index."""
    nodes, edges, stats, coverage = _get_graph_state(
        conn, workspace_id, approved_only=approved_only, processed_root=processed_root
    )
    q = (question or "").strip()
    low = q.casefold()

    unit_nodes = sorted(
        [n for n in nodes.values() if n["node_type"] == "unit"],
        key=lambda n: n.get("unit_number") or 0,
    )
    ppts = [n for n in nodes.values() if n["node_type"] == "unit_ppt"]
    practice_sets = [n for n in nodes.values() if n["node_type"] == "practice_set"]
    practice_qs = [n for n in nodes.values() if n["node_type"] == "practice_question"]
    pyq_papers = [n for n in nodes.values() if n["node_type"] == "pyq_paper"]
    pyq_qs = [n for n in nodes.values() if n["node_type"] == "pyq_question"]

    def nodes_for_unit(u_num, node_types=None):
        result = []
        for n in nodes.values():
            if node_types and n["node_type"] not in node_types:
                continue
            if n.get("unit_number") == u_num:
                result.append(n)
                continue
            # Also include unit_ppt/practice_set/pyq_paper connected to unit u_num via edges
            for e in edges.values():
                if e["meta"].get("unit_number") == u_num and (
                    e["src_id"] == n["node_id"] or e["dst_id"] == n["node_id"]
                ):
                    result.append(n)
                    break
        return sorted(result, key=_node_sort_key)

    # 1. Units with PYQs but no practice questions / units missing practice questions
    missing_practice_q = bool(
        re.search(r"\b(?:no|without|missing|lack(?:ing)?|absent)\b.*\b(?:practice|tutorial)\b", low)
    )
    if (
        (("pyq" in low or "exam" in low or "past paper" in low) and missing_practice_q)
        or "fallback" in low
        or (missing_practice_q and "unit" in low)
    ):
        want_pyq_only = "pyq" in low or "exam" in low or "past paper" in low or "fallback" in low
        fallback = stats.get("fallback_units") or []
        target_units = (
            fallback
            if want_pyq_only
            else [
                u["unit_number"]
                for u in unit_nodes
                if not u["meta"].get("has_practice")
            ]
        )
        rows = []
        matched_nodes = []
        for u_num in target_units:
            u_node = next((u for u in unit_nodes if u["unit_number"] == u_num), None)
            u_pyqs = nodes_for_unit(u_num, {"pyq_question"})
            u_papers = nodes_for_unit(u_num, {"pyq_paper"})
            if u_node:
                matched_nodes.append(u_node)
            matched_nodes.extend(u_papers)
            matched_nodes.extend(u_pyqs)
            rows.append(
                {
                    "unit_number": u_num,
                    "unit_title": u_node["unit_title"] if u_node else f"Unit {u_num}",
                    "practice_question_count": 0,
                    "pyq_question_count": len(u_pyqs),
                    "pyq_papers": [p["label"] for p in u_papers],
                    "pyqs": [q_item["label"] for q_item in u_pyqs],
                    "path": "fallback" if (u_papers or u_pyqs) else "no_practice",
                }
            )
        if rows:
            bullets = []
            for r in rows:
                pq_preview = ", ".join(r["pyqs"][:4]) or ", ".join(r["pyq_papers"]) or "no PYQs yet"
                bullets.append(
                    f"- **Unit {r['unit_number']} ({r['unit_title']})**: "
                    f"{r['pyq_question_count']} PYQ question(s) ({pq_preview}), 0 practice questions."
                )
            heading = (
                "Units with PYQs but no practice questions (using direct PYQ fallback):"
                if want_pyq_only
                else "Units missing practice questions:"
            )
            answer = heading + "\n" + "\n".join(bullets)
        else:
            answer = (
                "No units currently have PYQs without practice questions."
                if want_pyq_only
                else "All syllabus units currently have practice questions."
            )
        return {
            "answer": answer,
            "rows": rows,
            "nodes": [_format_node(n) for n in matched_nodes],
            "candidates": _collect_candidates(conn, matched_nodes),
        }

    # 2. Pending syllabus alignment
    if any(tok in low for tok in ("pending", "unassigned", "unlinked", "not aligned", "unmatched")):
        pending_edges = [e for e in edges.values() if e["rel"] == "pending_syllabus"]
        pending_nodes = sorted(
            [nodes[e["src_id"]] for e in pending_edges if e["src_id"] in nodes],
            key=_node_sort_key,
        )
        rows = [
            {
                "node_id": n["node_id"],
                "label": n["label"],
                "doc_type": n["doc_type"],
                "source_id": n["source_id"],
                "reason": "No Course Handout uploaded yet"
                if not stats.get("has_course_handout")
                else "No matching syllabus unit found",
            }
            for n in pending_nodes
        ]
        if rows:
            answer = "Pending syllabus documents/items:\n" + "\n".join(
                f"- **{r['label']}** ({r['doc_type']}) — {r['reason']}" for r in rows
            )
        else:
            answer = "All academic documents are aligned with syllabus units; 0 documents are pending."
        return {
            "answer": answer,
            "rows": rows,
            "nodes": [_format_node(n) for n in pending_nodes],
            "candidates": _collect_candidates(conn, pending_nodes),
        }

    # 3. Cross-links / shared topics
    if any(tok in low for tok in ("cross-link", "cross link", "shared topic", "shares_topic", "overlap")):
        cross_edges = [e for e in edges.values() if e["rel"] == "shares_topic"]
        rows = []
        matched_nodes = {}
        for e in cross_edges:
            s_n = nodes.get(e["src_id"])
            d_n = nodes.get(e["dst_id"])
            if not s_n or not d_n:
                continue
            matched_nodes[s_n["node_id"]] = s_n
            matched_nodes[d_n["node_id"]] = d_n
            rows.append(
                {
                    "from": s_n["label"],
                    "to": d_n["label"],
                    "shared_topics": e["meta"].get("shared_topics") or [],
                }
            )
        rows.sort(key=lambda r: (r["from"].casefold(), r["to"].casefold()))
        node_list = sorted(matched_nodes.values(), key=_node_sort_key)
        if rows:
            answer = "Cross-topic connections (`shares_topic`):\n" + "\n".join(
                f"- **{r['from']}** <-> **{r['to']}** (topics: {', '.join(r['shared_topics'])})"
                for r in rows
            )
        else:
            answer = "No shared-topic cross-links found yet."
        return {
            "answer": answer,
            "rows": rows,
            "nodes": [_format_node(n) for n in node_list],
            "candidates": _collect_candidates(conn, node_list),
        }

    # 4. Specific Unit listing (e.g. "List all Unit 3 PYQs", "Show Unit 1 practice questions")
    u_m = re.search(r"\b(?:unit|module)\s+(\d+|[ivx]{1,4})\b", low, re.I)
    if u_m:
        target_u = _parse_unit_num(u_m.group(1))
        want_pyq = any(k in low for k in ("pyq", "exam", "past paper"))
        want_practice = any(k in low for k in ("practice", "tutorial", "worksheet"))
        want_ppt = any(k in low for k in ("ppt", "slide", "notes", "lecture"))
        if want_pyq and not want_practice and not want_ppt:
            types = {"pyq_question", "pyq_paper"}
        elif want_practice and not want_pyq and not want_ppt:
            types = {"practice_question", "practice_set"}
        elif want_ppt and not want_pyq and not want_practice:
            types = {"unit_ppt"}
        else:
            types = {"unit_ppt", "practice_set", "practice_question", "pyq_paper", "pyq_question"}

        matched = nodes_for_unit(target_u, types)
        u_node = next((u for u in unit_nodes if u["unit_number"] == target_u), None)
        if want_pyq and any(n["node_type"] == "pyq_question" for n in matched):
            item_nodes = [n for n in matched if n["node_type"] == "pyq_question"]
        elif want_practice and any(n["node_type"] == "practice_question" for n in matched):
            item_nodes = [n for n in matched if n["node_type"] == "practice_question"]
        else:
            item_nodes = matched

        rows = [
            {
                "node_id": n["node_id"],
                "label": n["label"],
                "node_type": n["node_type"],
                "unit_number": target_u,
                "topics": n["topics"],
                "summary_tag": n["summary_tag"],
                "source_id": n["source_id"],
                "loc": n["loc"],
                "preview": n["preview"],
            }
            for n in item_nodes
        ]
        u_heading = f"Unit {target_u}" + (f" ({u_node['unit_title']})" if u_node and u_node["unit_title"] else "")
        if rows:
            answer = f"{u_heading} items ({len(rows)}):\n" + "\n".join(
                f"- **{r['label']}** [{r['node_type']}]"
                + (f" — topics: {', '.join(r['topics'][:4])}" if r["topics"] else "")
                for r in rows
            )
        elif u_node and u_node["topics"]:
            answer = f"{u_heading} syllabus topics: {', '.join(u_node['topics'])}."
        else:
            answer = f"No matching items found for {u_heading}."
        all_nodes = ([u_node] if u_node else []) + matched
        return {
            "answer": answer,
            "rows": rows,
            "nodes": [_format_node(n) for n in all_nodes],
            "candidates": _collect_candidates(conn, item_nodes or matched),
        }

    # 5. All PYQs / All Practice Questions list (with optional year filter)
    if re.search(r"\b(?:list|show|all|which)\b", low) and ("pyq" in low or "practice" in low) and "coverage" not in low:
        want_pyq = "pyq" in low or "exam" in low
        ym = _YEAR_RE.search(q)
        target_year = int(ym.group(1)) if ym else None
        pool = pyq_qs or pyq_papers if want_pyq else (practice_qs or practice_sets)
        if target_year is not None:
            pool = [
                n
                for n in pool
                if n["meta"].get("exam_year") == target_year
                or str(target_year) in (n["meta"].get("source_name") or n["label"])
            ]
        target_nodes = sorted(pool, key=_node_sort_key)
        rows = [
            {
                "node_id": n["node_id"],
                "label": n["label"],
                "node_type": n["node_type"],
                "unit_number": n["unit_number"],
                "exam_year": n["meta"].get("exam_year"),
                "topics": n["topics"],
                "loc": n["loc"],
            }
            for n in target_nodes
        ]
        kind_label = (f"{target_year} " if target_year else "") + ("PYQs" if want_pyq else "Practice Questions")
        if rows:
            answer = f"All {kind_label} ({len(rows)}):\n" + "\n".join(
                f"- **{r['label']}**" + (f" (Unit {r['unit_number']})" if r["unit_number"] else "")
                for r in rows
            )
        else:
            answer = f"No {kind_label} indexed yet."
        return {
            "answer": answer,
            "rows": rows,
            "nodes": [_format_node(n) for n in target_nodes],
            "candidates": _collect_candidates(conn, target_nodes),
        }

    # 6. Default: Syllabus coverage across units
    rows = []
    for u in unit_nodes:
        u_num = u["unit_number"]
        u_ppts = nodes_for_unit(u_num, {"unit_ppt"})
        u_psets = nodes_for_unit(u_num, {"practice_set"})
        u_pqs = nodes_for_unit(u_num, {"practice_question"})
        u_papers = nodes_for_unit(u_num, {"pyq_paper"})
        u_pyqs = nodes_for_unit(u_num, {"pyq_question"})
        has_practice = bool(u_psets or u_pqs)
        has_pyq = bool(u_papers or u_pyqs)
        path_type = (
            "standard"
            if (has_practice and has_pyq)
            else ("fallback" if has_pyq else ("practice_only" if has_practice else ("notes_only" if u_ppts else "empty")))
        )
        rows.append(
            {
                "unit_number": u_num,
                "unit_title": u["unit_title"],
                "ppt_count": len(u_ppts),
                "practice_set_count": len(u_psets),
                "practice_question_count": len(u_pqs),
                "pyq_paper_count": len(u_papers),
                "pyq_question_count": len(u_pyqs),
                "path_type": path_type,
            }
        )

    if rows:
        lines = [
            "| Unit | Title | PPTs | Practice Qs | PYQs | Path |",
            "|---|---|---:|---:|---:|---|",
        ]
        for r in rows:
            lines.append(
                f"| Unit {r['unit_number']} | {r['unit_title']} | {r['ppt_count']} | "
                f"{r['practice_question_count']} | {r['pyq_question_count']} | {r['path_type']} |"
            )
        lines.append(
            f"\nPending syllabus items: {stats['pending_count']} · Cross-topic links: {stats['cross_link_count']}"
        )
        answer = "Syllabus coverage across units:\n\n" + "\n".join(lines)
    else:
        answer = (
            f"No syllabus units indexed yet. Ready sources: {coverage['ready_sources']}, "
            f"pending syllabus items: {stats['pending_count']}."
        )
    all_core = sorted(
        unit_nodes + ppts + practice_sets + pyq_papers,
        key=_node_sort_key,
    )
    return {
        "answer": answer,
        "rows": rows,
        "nodes": [_format_node(n) for n in all_core],
        "candidates": _collect_candidates(conn, all_core),
    }


def _hydrate_kg_node_row(r):
    d = _row_dict(r)
    meta = _parse_json_dict(d.get("meta_json"))
    topics = _parse_json_list(d.get("topics_json"))
    return {
        "node_id": d["node_id"],
        "id": d["node_id"],
        "label": d["label"],
        "node_type": d["node_type"],
        "color": d["color"],
        "unit_number": d["unit_number"],
        "unit_title": d["unit_title"],
        "doc_type": d["doc_type"],
        "source_id": d["source_id"],
        "span_id": d["span_id"],
        "loc": d["loc"],
        "summary_tag": d["summary_tag"],
        "topics": topics,
        "topics_json": d.get("topics_json") or "[]",
        "preview": d["preview"],
        "is_center": bool(d["is_center"]),
        "course_key": d.get("course_key") or meta.get("course_key") or "",
        "unit_key": d.get("unit_key") or meta.get("unit_key") or "",
        "parent_id": d.get("parent_id") or meta.get("parent_id") or "",
        "meta": meta,
    }


def _hydrate_kg_edge_row(r):
    d = _row_dict(r)
    meta = _parse_json_dict(d.get("meta_json"))
    return {
        "edge_id": d["edge_id"],
        "src_id": d["src_id"],
        "dst_id": d["dst_id"],
        "rel": d["rel"],
        "style": d["style"] or "solid",
        "weight": float(d["weight"] if d["weight"] is not None else 1.0),
        "evidence_span_id": d["evidence_span_id"],
        "source_id": d["source_id"],
        "course_key": d.get("course_key") or meta.get("course_key") or "",
        "is_inferred": bool(d.get("is_inferred") or meta.get("is_inferred")),
        "meta": meta,
    }


def get_graph_context_for_rag(
    conn,
    workspace_id,
    unit_number=None,
    topics=None,
    source_ids=None,
    approved_only=0,
    limit=6,
    query_text=None,
    course_key=None,
    target_node_id=None,
):
    """Indexed 1-2 hop SQLite traversal from resolved seeds (strictly course-scoped when resolved)."""
    from heapq import nsmallest

    ready_ids = {
        r[0]
        for r in conn.execute(
            f"select s.id from source s where {READY_SCOPE_SQL}", (workspace_id, approved_only)
        ).fetchall()
    }
    if not ready_ids:
        return []

    has_kg_tables = _table_exists(conn, "kg_node") and _table_exists(conn, "kg_edge")
    if has_kg_tables:
        need_rebuild = not conn.execute("select 1 from kg_node where w=? limit 1", (workspace_id,)).fetchone()
        if not need_rebuild and source_ids:
            s_check = [sid for sid in source_ids if sid in ready_ids]
            if s_check:
                marks = ",".join("?" for _ in s_check)
                if not conn.execute(
                    f"select 1 from kg_node where w=? and source_id in ({marks}) limit 1",
                    (workspace_id, *s_check),
                ).fetchone():
                    need_rebuild = True
        if need_rebuild:
            rebuild_academic_graph(conn, workspace_id, approved_only=0)

    target_unit = _parse_unit_num(unit_number)
    target_topic_keys = set(_topic_map(topics or []).keys())
    seed_source_ids = [sid for sid in (source_ids or []) if sid in ready_ids]
    seed_source_set = set(seed_source_ids)
    q_cf = (query_text or "").strip().casefold()
    q_tokens = {
        t for t in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", q_cf)
        if len(t) >= 3 and t not in _GENERIC_TOPICS
    }
    q_tokens_all = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", q_cf))

    nodes = {}
    edges = {}
    resolved_course_key = (course_key or "").strip()

    def load_nodes_by_ids(nids):
        missing = [nid for nid in nids if nid and nid not in nodes]
        if not missing or not has_kg_tables:
            return
        for i in range(0, len(missing), 200):
            batch = missing[i : i + 200]
            marks = ",".join("?" for _ in batch)
            for r in conn.execute(
                f"select * from kg_node where w=? and node_id in ({marks})",
                (workspace_id, *batch),
            ).fetchall():
                n = _hydrate_kg_node_row(r)
                if n["source_id"] is not None and n["source_id"] not in ready_ids:
                    continue
                nodes[n["node_id"]] = n

    if has_kg_tables:
        # 1. Resolve strict course_key scope from query text or seed sources
        if not resolved_course_key:
            handouts = conn.execute(
                "select * from kg_node where w=? and node_type='course_handout' limit 24",
                (workspace_id,),
            ).fetchall()
            h_objs = [_hydrate_kg_node_row(r) for r in handouts]
            if h_objs and q_cf:
                c_scores = []
                for hn in h_objs:
                    cname = (hn.get("meta") or {}).get("course_name") or hn.get("label") or ""
                    ck = hn.get("course_key") or ""
                    sig = _course_signature_tokens(cname, hn.get("label") or "", [])
                    if ck:
                        sig.update(t for t in ck.split("-") if len(t) >= 2)
                    hits = len(q_tokens_all & sig)
                    if cname and cname.casefold() in q_cf:
                        hits += 3
                    c_scores.append((hits, ck))
                c_scores.sort(key=lambda item: -item[0])
                if c_scores[0][0] > 0 and (len(c_scores) == 1 or c_scores[0][0] > c_scores[1][0]):
                    resolved_course_key = c_scores[0][1]

        if not resolved_course_key and seed_source_ids:
            marks = ",".join("?" for _ in seed_source_ids)
            ck_rows = conn.execute(
                f"select distinct course_key from kg_node where w=? and course_key <> '' and source_id in ({marks})",
                (workspace_id, *seed_source_ids),
            ).fetchall()
            distinct_cks = [r[0] for r in ck_rows if r[0]]
            if len(distinct_cks) == 1:
                resolved_course_key = distinct_cks[0]

        # 2. Fetch candidate seed nodes via indexed SQL queries (never loading entire workspace)
        candidate_seed_rows = []
        if target_node_id:
            candidate_seed_rows.extend(
                conn.execute(
                    "select * from kg_node where w=? and node_id=?",
                    (workspace_id, target_node_id),
                ).fetchall()
            )
        if seed_source_ids:
            marks = ",".join("?" for _ in seed_source_ids)
            candidate_seed_rows.extend(
                conn.execute(
                    f"select * from kg_node where w=? and source_id in ({marks}) limit 64",
                    (workspace_id, *seed_source_ids),
                ).fetchall()
            )
        if target_unit is not None:
            if resolved_course_key:
                candidate_seed_rows.extend(
                    conn.execute(
                        "select * from kg_node where w=? and unit_number=? and course_key=? limit 64",
                        (workspace_id, target_unit, resolved_course_key),
                    ).fetchall()
                )
            else:
                candidate_seed_rows.extend(
                    conn.execute(
                        "select * from kg_node where w=? and unit_number=? limit 64",
                        (workspace_id, target_unit),
                    ).fetchall()
                )
        if q_cf:
            if resolved_course_key:
                candidate_seed_rows.extend(
                    conn.execute(
                        "select * from kg_node where w=? and course_key=? "
                        "and node_type in ('pyq_question','practice_question','unit_ppt','unit','pyq_paper','practice_set') "
                        "limit 120",
                        (workspace_id, resolved_course_key),
                    ).fetchall()
                )
            else:
                candidate_seed_rows.extend(
                    conn.execute(
                        "select * from kg_node where w=? "
                        "and node_type in ('pyq_question','practice_question','unit_ppt','unit','pyq_paper','practice_set') "
                        "limit 120",
                        (workspace_id,),
                    ).fetchall()
                )

        for r in candidate_seed_rows:
            n = _hydrate_kg_node_row(r)
            if n["source_id"] is not None and n["source_id"] not in ready_ids:
                continue
            if resolved_course_key and n.get("course_key") and n["course_key"] != resolved_course_key:
                continue
            nodes[n["node_id"]] = n

    seed_scores = {}
    for nid, n in nodes.items():
        score = 0.0
        if target_node_id and nid == target_node_id:
            score += 8.0
        if target_unit is not None and n.get("unit_number") == target_unit:
            score += 3.0
        if n.get("source_id") in seed_source_set:
            score += 3.0
        if target_topic_keys:
            n_keys = set(_topic_map(n.get("topics") or []).keys())
            overlap = len(target_topic_keys & n_keys)
            if overlap:
                score += 2.5 * overlap
        if q_cf:
            lbl_cf = (n.get("label") or "").casefold()
            if lbl_cf and len(lbl_cf) >= 3 and lbl_cf in q_cf:
                score += 4.5
            elif q_tokens and lbl_cf:
                lbl_tokens = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", lbl_cf))
                tok_overlap = len(q_tokens & lbl_tokens)
                if tok_overlap:
                    score += 1.8 * tok_overlap
            # Match specific question labels like Q23 / Q23(a)
            q_num = ((n.get("meta") or {}).get("question_number") or "").casefold()
            if q_num and q_num in q_tokens_all:
                score += 6.0
        if score > 0:
            seed_scores[nid] = score

    seeds = sorted(seed_scores, key=lambda nid: (-seed_scores[nid], nid))[:32]
    adj = {}

    def fetch_hop_edges(frontier_ids):
        if not frontier_ids or not has_kg_tables:
            return []
        marks = ",".join("?" for _ in frontier_ids)
        ck_sql = " and (course_key='' or course_key=?)" if resolved_course_key else ""
        ck_params = (resolved_course_key,) if resolved_course_key else ()
        sql = (
            f"select * from kg_edge where w=? and rel not in ('mentions','pending_syllabus'){ck_sql} "
            f"and (src_id in ({marks}) or dst_id in ({marks})) limit 200"
        )
        raw_edges = conn.execute(sql, (workspace_id, *ck_params, *frontier_ids, *frontier_ids)).fetchall()
        hydrated = []
        to_load = set()
        for r in raw_edges:
            e = _hydrate_kg_edge_row(r)
            if e["source_id"] is not None and e["source_id"] not in ready_ids:
                continue
            edges[e["edge_id"]] = e
            hydrated.append(e)
            to_load.add(e["src_id"])
            to_load.add(e["dst_id"])
        load_nodes_by_ids(list(to_load))
        out = []
        for e in hydrated:
            if e["src_id"] in nodes and e["dst_id"] in nodes:
                adj.setdefault(e["src_id"], []).append((e["dst_id"], e["rel"], e))
                adj.setdefault(e["dst_id"], []).append((e["src_id"], e["rel"], e))
                out.append(e)
        return out

    # Bounded 2-hop indexed SQL traversal
    if seeds:
        hop1_edges = fetch_hop_edges(seeds)
        hop1_nodes = sorted(
            {
                dst
                for e in hop1_edges
                for dst in (e["src_id"], e["dst_id"])
                if dst not in seeds and dst in nodes
            }
        )[:32]
        if hop1_nodes:
            fetch_hop_edges(hop1_nodes)

    neighbor_records = {}
    type_priority = {
        "unit_ppt": 2.4,
        "practice_question": 2.2,
        "practice_set": 1.6,
        "pyq_question": 1.8,
        "pyq_paper": 1.2,
        "unit": 1.0,
        "course_handout": 0.8,
        "entity": 0.4,
    }

    def record_candidate(nid, base_score, rel, hop, origin_label, step_chain=None, inferred=False):
        n = nodes.get(nid)
        if not n or n.get("source_id") is None:
            return
        if resolved_course_key and n.get("course_key") and n["course_key"] != resolved_course_key:
            return
        matched_units = (n.get("meta") or {}).get("matched_units") or []
        if target_unit is not None:
            if n.get("node_type") == "course_handout":
                return
            if n.get("unit_number") != target_unit and target_unit not in matched_units:
                return
        rel_bonus = 1.5 if rel in ("taught_in", "shares_topic", "tests_topic", "prepares_for", "direct_pyq_fallback", "practiced_in") else 0.7
        t_bonus = type_priority.get(n.get("node_type"), 0.5)
        n_keys = set(_topic_map(n.get("topics") or []).keys())
        topic_bonus = 2.0 * len(target_topic_keys & n_keys) if target_topic_keys else 0.0
        cross_source_bonus = 1.0 if n.get("source_id") not in seed_source_set else 0.0
        total = (base_score / hop) + rel_bonus + t_bonus + topic_bonus + cross_source_bonus
        prev = neighbor_records.get(nid)
        if prev is None or total > prev["score"]:
            neighbor_records[nid] = {
                "node": n,
                "relation": rel,
                "reason": f"Connected via {rel} to {origin_label}",
                "path_steps": list(step_chain or []),
                "is_inferred": bool(inferred),
                "score": round(total, 4),
            }

    expanded = set()
    for seed_id in seeds:
        s_score = seed_scores[seed_id]
        seed_label = nodes[seed_id]["label"]
        record_candidate(seed_id, s_score, "seed_match", 1.0, seed_label, [], False)
        for nbr1, rel1, edge1 in adj.get(seed_id, []):
            s_lbl = nodes[edge1["src_id"]]["label"]
            d_lbl = nodes[edge1["dst_id"]]["label"]
            inf1 = bool(edge1.get("is_inferred"))
            step1 = [{"src": s_lbl, "rel": rel1, "dst": d_lbl, "is_inferred": inf1}]
            record_candidate(nbr1, s_score, rel1, 1.2, seed_label, step1, inf1)
            if nbr1 in expanded:
                continue
            expanded.add(nbr1)
            for nbr2, rel2, edge2 in adj.get(nbr1, []):
                if nbr2 != seed_id:
                    s2_lbl = nodes[edge2["src_id"]]["label"]
                    d2_lbl = nodes[edge2["dst_id"]]["label"]
                    inf2 = inf1 or bool(edge2.get("is_inferred"))
                    step2 = step1 + [{"src": s2_lbl, "rel": rel2, "dst": d2_lbl, "is_inferred": inf2}]
                    record_candidate(nbr2, s_score, rel2, 2.0, nodes[nbr1]["label"], step2, inf2)

    span_cols = _table_columns(conn, "span")
    extra_span = [
        c
        for c in ("doc_type", "unit_number", "unit_title", "topics_json", "summary_tag")
        if c in span_cols
    ]
    select_span = "select p.id, p.s, s.name, p.loc, p.body" + "".join(
        f", p.{c}" for c in extra_span
    ) + f" from span p join source s on s.id=p.s where {READY_SCOPE_SQL}"

    ranked_nodes = sorted(
        neighbor_records.values(),
        key=lambda rec: (-rec["score"], _node_sort_key(rec["node"])),
    )

    results = []
    seen_span_ids = set()
    for rec in ranked_nodes:
        if len(results) >= limit:
            break
        n = rec["node"]
        sid = n["source_id"]
        sp_id = n.get("span_id")
        rows = []
        if sp_id is not None:
            rows = conn.execute(
                select_span + " and p.id=?", (workspace_id, approved_only, sp_id)
            ).fetchall()
        if not rows or n["node_type"] == "unit_ppt":
            all_src_rows = conn.execute(
                select_span + " and p.s=? order by p.id", (workspace_id, approved_only, sid)
            )
            if target_topic_keys:
                def span_topic_score(r):
                    body_cf = re.sub(r"[^a-z0-9+]+", " ", (r["body"] or "").casefold())
                    hits = sum(1 for k in target_topic_keys if f" {k} " in f" {body_cf} ")
                    return (-hits, r["id"])
                rows = nsmallest(2, all_src_rows, key=span_topic_score)
            elif not rows:
                rows = all_src_rows.fetchmany(2)

        for r in rows:
            rd = _row_dict(r)
            if rd["id"] in seen_span_ids:
                continue
            seen_span_ids.add(rd["id"])
            row_topics = _clean_topics(
                _parse_json_list(rd.get("topics_json")) or n.get("topics") or []
            )
            effective_unit = (
                rd.get("unit_number")
                if rd.get("unit_number") is not None
                else (n.get("unit_number") if n.get("unit_number") is not None else target_unit)
            )
            neighbor_paths = []
            for nb_id, nb_rel, edge in adj.get(n["node_id"], [])[:5]:
                nb_node = nodes.get(nb_id)
                if nb_node:
                    src_n, dst_n = nodes[edge["src_id"]], nodes[edge["dst_id"]]
                    neighbor_paths.append(f"{src_n['label']} --[{nb_rel}]--> {dst_n['label']}")
            results.append(
                {
                    "id": rd["id"],
                    "s": rd["s"],
                    "name": rd["name"],
                    "loc": rd["loc"],
                    "body": rd["body"],
                    "node_id": n["node_id"],
                    "node_label": n.get("label") or "",
                    "node_type": n["node_type"],
                    "course_key": n.get("course_key") or "",
                    "doc_type": rd.get("doc_type") or n.get("doc_type") or "",
                    "unit_number": effective_unit,
                    "unit_title": rd.get("unit_title") or n.get("unit_title") or "",
                    "topics": row_topics,
                    "summary_tag": rd.get("summary_tag") or n.get("summary_tag") or "",
                    "page_num": _extract_page_num(rd["loc"]),
                    "relation": rec["relation"],
                    "graph_reason": rec["reason"],
                    "path_steps": rec.get("path_steps") or [],
                    "is_inferred": bool(rec.get("is_inferred")),
                    "neighbor_paths": neighbor_paths,
                    "score": rec["score"],
                }
            )
            if len(results) >= limit:
                break

    # Also traverse general/business entity-relation triples stored in the `link` table
    if len(results) < limit and (q_cf or seed_source_ids):
        try:
            link_rows = conn.execute(
                "select l.p, l.a, l.rel, l.b, s.id as sid, s.name, p.loc, p.body "
                "from link l join span p on p.id=l.p join source s on s.id=p.s "
                f"where {READY_SCOPE_SQL} and l.a <> '' and l.b <> '' limit 300",
                (workspace_id, approved_only),
            ).fetchall()
        except Exception:
            link_rows = []
        matched_links = []
        for lr in link_rows:
            a_cf = (lr["a"] or "").casefold()
            b_cf = (lr["b"] or "").casefold()
            a_toks = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", a_cf))
            b_toks = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", b_cf))
            sc = 0.0
            if q_cf and ((a_cf and a_cf in q_cf) or (b_cf and b_cf in q_cf)):
                sc += 4.5
            elif q_tokens and ((q_tokens & a_toks) or (q_tokens & b_toks)):
                sc += 2.0 * len(q_tokens & (a_toks | b_toks))
            if lr["sid"] in seed_source_ids:
                sc += 1.5
            if sc > 0:
                matched_links.append((sc, lr))
        matched_links.sort(key=lambda item: -item[0])
        if matched_links:
            by_span = {}
            for sc, lr in matched_links:
                pid = int(lr["p"])
                entry = by_span.setdefault(pid, {
                    "row": lr,
                    "score": sc,
                    "paths": [],
                    "target_label": lr["a"] if ((lr["a"] or "").casefold() in q_cf) else lr["b"],
                    "rel": lr["rel"],
                })
                path_str = f"{lr['a']} --[{lr['rel']}]--> {lr['b']}"
                if path_str not in entry["paths"]:
                    entry["paths"].append(path_str)
            for pid, entry in sorted(by_span.items(), key=lambda kv: -kv[1]["score"]):
                lr = entry["row"]
                if pid in seen_span_ids:
                    for existing in results:
                        if existing.get("id") == pid:
                            existing["neighbor_paths"] = list(
                                dict.fromkeys((existing.get("neighbor_paths") or []) + entry["paths"])
                            )[:6]
                            if not existing.get("node_label"):
                                existing["node_label"] = entry["target_label"]
                    continue
                seen_span_ids.add(pid)
                results.append({
                    "id": pid,
                    "s": lr["sid"],
                    "name": lr["name"],
                    "loc": lr["loc"],
                    "body": lr["body"],
                    "node_id": f"entity:{entry['target_label']}",
                    "node_label": entry["target_label"],
                    "node_type": "entity",
                    "doc_type": "general",
                    "unit_number": None,
                    "unit_title": "",
                    "topics": [],
                    "summary_tag": "",
                    "page_num": _extract_page_num(lr["loc"]),
                    "relation": entry["rel"],
                    "graph_reason": f"Connected via {', '.join(entry['paths'][:3])}",
                    "neighbor_paths": entry["paths"][:5],
                    "score": round(entry["score"], 4),
                })
                if len(results) >= limit:
                    break

    return results[:limit]


_CPU_TRIPLE_PATTERNS = [
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:is\s+a|is\s+an|refers\s+to|means)\s+([A-Za-z][A-Za-z0-9 _/-]{2,48}?)(?:[.,;\n]|$)"), "is_a", 3.0),
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:contains|includes|consists\s+of|comprises)\s+([A-Za-z0-9][A-Za-z0-9 _/-]{2,48}?)(?:[.,;\n]|$)"), "contains", 3.2),
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:belongs\s+to|(?:is|are|was|were)\s+(?:a\s+)?part\s+of|(?:(?:is|are|was|were)\s+)?owned\s+by|(?:(?:is|are|was|were)\s+)?managed\s+by)\s+([A-Z0-9][A-Za-z0-9 _/-]{1,48}?)(?:[.,;\n]|$)"), "belongs_to", 3.2),
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:(?:is|are|was|were)\s+)?(?:supplied\s+by|provided\s+by|manufactured\s+by)\s+([A-Z0-9][A-Za-z0-9 _/-]{1,48}?)(?:[.,;\n]|$)"), "supplied_by", 3.4),
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:depends\s+on|requires|uses|connects\s+to)\s+([A-Za-z0-9][A-Za-z0-9 _/-]{2,48}?)(?:[.,;\n]|$)"), "depends_on", 3.0),
    (re.compile(r"\b([A-Z][A-Za-z0-9 _/-]{1,42}?)\s+(?:causes|produces|leads\s+to|triggers)\s+([A-Za-z0-9][A-Za-z0-9 _/-]{2,48}?)(?:[.,;\n]|$)"), "leads_to", 2.9),
]
_CPU_ENTITY_STOP = {
    "it", "this", "that", "these", "those", "they", "we", "you", "he", "she",
    "there", "here", "which", "who", "what", "when", "where", "note", "section",
    "table", "figure", "page", "slide", "chapter", "example", "summary",
}


def _clean_cpu_endpoint(raw):
    text = re.sub(r"^(?:the|a|an|this|that|these|those)\s+", "", (raw or "").strip(), flags=re.I)
    text = re.sub(r"\s+(?:is|are|was|were)$", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" .,:;-•")
    if len(text) < 2 or len(text) > 55:
        return ""
    if text.casefold() in _CPU_ENTITY_STOP:
        return ""
    if text.isdigit():
        return ""
    return text


def extract_cpu_semantic_triples(body, limit=25):
    """Fast pure-CPU decision-scored semantic relation extractor for unstructured prose & docs."""
    text = (body or "").strip()
    if not text:
        return []
    scored = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or len(s) < 8:
            continue
        # Key: Value structured metadata lines (common in business & technical docs)
        kv = re.match(r"^([A-Z][A-Za-z0-9 /_-]{2,28}):\s+(.{2,55})$", s)
        if kv:
            k_rel = re.sub(r"[^a-z0-9]+", "_", kv.group(1).strip().casefold()).strip("_")
            val = _clean_cpu_endpoint(kv.group(2))
            if k_rel and val and k_rel not in ("http", "https", "note", "date"):
                triple = (kv.group(1).strip()[:40], k_rel[:30], val[:65])
                scored[triple] = max(scored.get(triple, 0.0), 2.8)
        for pat, rel, base_score in _CPU_TRIPLE_PATTERNS:
            for m in pat.finditer(s):
                subj = _clean_cpu_endpoint(m.group(1))
                obj = _clean_cpu_endpoint(m.group(2))
                if not subj or not obj or subj.casefold() == obj.casefold():
                    continue
                score = base_score
                if re.search(r"\b[A-Z]{1,5}-\d+\b", subj) or re.search(r"\b[A-Z]{1,5}-\d+\b", obj):
                    score += 0.8
                if subj[0].isupper() and obj[0].isupper():
                    score += 0.5
                triple = (subj[:65], rel, obj[:65])
                if score > scored.get(triple, 0.0):
                    scored[triple] = score
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))
    return [t for t, _ in ranked[:limit]]
