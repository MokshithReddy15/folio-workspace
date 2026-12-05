import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path

from flask import Flask, Response, abort, g, jsonify, render_template, request, send_file, stream_with_context
from werkzeug.exceptions import HTTPException

_ENV_PATH = Path(__file__).resolve().with_name(".env")
try:
    from dotenv import load_dotenv as _load_dotenv
except ImportError:  # pragma: no cover - optional dependency in offline sandbox
    _load_dotenv = None


def _load_env_file():
    if _load_dotenv is not None:
        _load_dotenv(_ENV_PATH, override=False)
        return
    if not _ENV_PATH.is_file():
        return
    try:
        lines = _ENV_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key and key not in os.environ:
            os.environ[key] = val


_load_env_file()

import auth
import chat_provider
import chat_routes
import db_schema
import graph_engine
import ingest
import rag_engine
import retrieval_planner
from math_display import format_math
from ingest import PDF_LOCK, chunk_unit, extract, infer_source_metadata

try:
    import ai_tagger
except ImportError:  # pragma: no cover
    ai_tagger = None

try:
    import dual_storage
except ImportError:  # pragma: no cover
    dual_storage = None

_ORIGINAL_EXTRACT = extract

BUILD = "2026.12.05-math.2"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 48 * 1024 * 1024
app.register_blueprint(auth.auth_bp)
app.register_blueprint(chat_routes.chat_bp)
DB = Path(os.environ.get("ATLAS_DB", Path(__file__).with_name("data") / "workspace.sqlite"))
EMBED_MODEL = os.environ.get("ATLAS_EMBED_MODEL", "")
RERANK_MODEL = os.environ.get("ATLAS_RERANK_MODEL", "")
GRAPH_MODEL = os.environ.get("ATLAS_GRAPH_MODEL", "")
ranker = None
wake = threading.Event()

SCOPE = db_schema.SCOPE
EVIDENCE_SCOPE = db_schema.EVIDENCE_SCOPE
FIELDS = db_schema.FIELDS
JOIN = db_schema.JOIN

STOP = rag_engine.STOP

MENTION_STOP = set(
    "A ALL AN AND ANY ARE AS AT BE BOTH BUT BY CAN DID DO DOES DONE EACH ELSE ETC EVERY FOR FROM GET GOT "
    "HAD HAS HAVE HE HER HERE HERS HIM HIS HOW IF IN INTO IS IT ITS JUST LET MANY MAY ME MORE MOST MUCH "
    "MUST MY NO NONE NOR NOT NOW OF OFF ON ONE ONLY OR OTHER OUR OUT OVER OWN PER PRO PUT SAME SAY SEE "
    "SET SHE SHOULD SO SOME SUCH THAN THAT THE THEIR THEM THEN THERE THESE THEY THIS THOSE TO TOO TRUE "
    "FALSE TWO UNDER UP UPON US USE USED USING VERY VIA WAS WE WERE WHAT WHEN WHERE WHICH WHILE WHO WHOM "
    "WHY WILL WITH WOULD YES YET YOU YOUR "
    "ABSTRACT APPENDIX ANSWER ANSWERS CHAPTER CHECKLIST CODE CONTENT CONTENTS COURSE DATE DAY DEFINITION "
    "DIAGRAM DOC DOCX DRAFT DUE DURATION EDITION EMAIL END EXAM EXAMPLE EXAMPLES EXERCISE EXERCISES FIGURE "
    "FILE FILES FINAL FORMAT GRADE GRADING GUIDE HANDOUT HEADER HOUR HOURS HTTP HTTPS ID IMAGE INDEX INFO "
    "INSTRUCTIONS ITEM ITEMS JPEG JPG JSON KEY LECTURE LESSON LINE LINES LINK LIST LOG MARKS MAX MEANING "
    "METHOD METHODS MIN MINUTE MINUTES MODULE NAME NOTE NOTES NULL NUMBER PAGE PAGES PAPER PART PARTS "
    "PASSAGE PDF PM AM POINT POINTS PRACTICE PROBLEM PROBLEMS QUESTION QUESTIONS QUIZ READ READING README "
    "RECORD RECORDS REF REFERENCE REFERENCES REPORT RESULT RESULTS REVIEW REVISION ROOM ROW ROWS RULE RULES "
    "SAMPLE SCALE SCORE SECTION SECTIONS SEMESTER SHEET SLIDE SLIDES SOLUTION SOLUTIONS SOURCE SOURCES "
    "STATUS STEP STEPS SUBJECT SUMMARY SYLLABUS TABLE TERM TEST TEXT TIME TITLE TODO TOTAL TOPIC TOPICS "
    "TUTORIAL TYPE UNIT UNITS UNKNOWN URL URI VERSION WEEK WEEKS WORKSHEET WRITE XML XLSX ZIP".split()
)

ROLE_KEYWORDS = (
    ("exam", ("exam", "midterm", "final", "past paper", "paper", "quiz")),
    ("syllabus", ("syllabus", "curriculum", "course outline")),
    ("lecture", ("lecture", "slides", "deck")),
    ("tutorial", ("tutorial", "exercise", "worksheet", "practice")),
    ("assignment", ("assignment", "homework", "coursework", "lab")),
    ("handout", ("handout", "reading", "notes")),
)

_CATEGORY_ALIASES = {
    "course handout": "course_handout",
    "course_handout": "course_handout",
    "handout": "course_handout",
    "syllabus": "course_handout",
    "unit ppt / notes": "unit_ppt",
    "unit ppt": "unit_ppt",
    "unit_ppt": "unit_ppt",
    "ppt": "unit_ppt",
    "notes": "unit_ppt",
    "lecture": "unit_ppt",
    "practice questions": "practice_question",
    "practice_questions": "practice_question",
    "practice question": "practice_question",
    "practice_question": "practice_question",
    "practice": "practice_question",
    "tutorial": "practice_question",
    "pyq": "pyq",
    "pyqs": "pyq",
    "past paper": "pyq",
    "exam": "pyq",
    "auto-detect": "",
    "auto": "",
    "": "",
}


def _normalize_upload_category(raw):
    if raw is None:
        return ""
    cleaned = " ".join(str(raw).strip().lower().split())
    return _CATEGORY_ALIASES.get(cleaned, cleaned if cleaned in ("course_handout", "unit_ppt", "practice_question", "pyq") else "")


def _get_dual_storage():
    global dual_storage
    if dual_storage is None:
        try:
            import dual_storage as ds
            dual_storage = ds
        except ImportError:
            return None
    return dual_storage


def _get_ai_tagger():
    global ai_tagger
    if ai_tagger is None:
        try:
            import ai_tagger as at
            ai_tagger = at
        except ImportError:
            return None
    return ai_tagger


def db():
    return db_schema.connect_db(DB)


def _ensure_columns(conn, table, columns):
    return db_schema.ensure_columns(conn, table, columns)


def init():
    return db_schema.init_db(DB, rag_engine.ensure_rag_schema, graph_engine.ensure_graph_schema)


def ollama(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as response:
        return json.load(response)


def embedding(body):
    return ollama("embed", {"model": EMBED_MODEL, "input": body})["embeddings"][0]


def _split_structured_row(line):
    if " · " in line:
        parts = line.split(" · ")
    elif " | " in line:
        parts = line.split(" | ")
    else:
        return []
    if len(parts) < 2:
        return []
    fields = []
    for part in parts:
        key, sep, value = part.partition(": ")
        if not sep and part.rstrip().endswith(":"):
            key, sep, value = part.rstrip()[:-1], ":", ""
        if not sep or not key.strip():
            return []
        fields.append((key.strip(), value.strip()))
    non_empty = [(k, v) for k, v in fields if v]
    if len(non_empty) < 2:
        return []
    subject = non_empty[0][1][:75]
    return [(subject, key[:45], value[:75]) for key, value in non_empty[1:]]


def relationships(body):
    explicit_triples = set()
    mention_triples = set()
    for line in body.splitlines():
        m = re.fullmatch(r"\s*(.{1,75}?)\s+->\s+([\w -]{1,45}?)\s+->\s+(.{1,75}?)\s*", line)
        if m:
            explicit_triples.add(tuple(m.groups()))
            continue
        for triple in _split_structured_row(line):
            explicit_triples.add(triple)
    for term in re.findall(r"\b(?:[A-Z]{2,}[A-Z0-9_-]*|[A-Z]{1,6}-?\d+[A-Z0-9-]*)\b", body):
        if term in MENTION_STOP or term.isdigit():
            continue
        mention_triples.add(("", "mentions", term))
    cpu_triples = []
    try:
        cpu_triples = graph_engine.extract_cpu_semantic_triples(body, limit=25)
    except Exception:
        cpu_triples = []
    combined = list(dict.fromkeys(sorted(explicit_triples) + cpu_triples + sorted(mention_triples)))
    return combined[:60]


def model_links(body):
    instruction = (
        "Extract explicit relationships from the input. Return JSON with a links array of objects "
        "with keys subject, relation, object, quote. Use exact phrases from the input for endpoints "
        "and a verbatim supporting quote containing both endpoints. Omit speculative links."
    )
    result = ollama(
        "chat",
        {
            "model": GRAPH_MODEL,
            "stream": False,
            "format": "json",
            "messages": [{"role": "system", "content": instruction}, {"role": "user", "content": body}],
        },
    )
    links = []
    for record in json.loads(result["message"]["content"])["links"][:20]:
        a, rel, b, quote = (record[k] for k in ("subject", "relation", "object", "quote"))
        if all(isinstance(v, str) and v.strip() for v in (a, rel, b, quote)) and quote in body and a in quote and b in quote:
            links.append((a[:75], "Suggested: " + rel[:45], b[:75]))
    return links


def _infer_page_num(loc):
    if not loc:
        return None
    m = re.match(r"^(?:Page|Slide)\s+(\d+)\b", str(loc), re.I)
    return int(m.group(1)) if m else None


def insert_passage(c, row, loc, chunk, vec, links, meta=None, model_name=None):
    meta = meta or {}
    topics = meta.get("topics") or []
    topics_json = json.dumps(topics) if isinstance(topics, list) else (topics if isinstance(topics, str) else "[]")
    page_num = meta.get("page_num") if meta.get("page_num") is not None else _infer_page_num(loc)
    actual_model = model_name if model_name is not None else EMBED_MODEL
    formatted = format_math(chunk, row["name"])
    pid = c.execute(
        "insert into span(s,loc,body,vec,model,doc_type,course_name,unit_number,unit_title,topics_json,summary_tag,page_num,display_math) "
        "values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            row["id"],
            loc,
            chunk,
            vec,
            actual_model,
            str(meta.get("doc_type") or ""),
            str(meta.get("course_name") or ""),
            meta.get("unit_number"),
            str(meta.get("unit_title") or ""),
            topics_json,
            str(meta.get("summary_tag") or ""),
            page_num,
            formatted if formatted != chunk else "",
        ),
    ).lastrowid
    c.execute("insert into idx(rowid,title,body) values(?,?,?)", (pid, row["name"] + " " + loc, chunk))
    c.executemany("insert into link(p,a,rel,b) values(?,?,?,?)", [(pid, *v) for v in links])
    return pid


def _extract_chunk_metadata(chunk, issues, state, api_key=None):
    links = relationships(chunk)
    if state["graph_ok"]:
        try:
            links.extend(model_links(chunk))
        except Exception:
            state["graph_ok"] = False
            issues.append("Graph model unavailable. Explicit links and identifiers are indexed.")
    vec = None
    vec_model = EMBED_MODEL
    if state["embed_ok"]:
        try:
            vec = json.dumps(embedding(chunk))
            vec_model = EMBED_MODEL
        except Exception:
            state["embed_ok"] = False
            issues.append("Embedding service unavailable. Keyword index remains available.")
    elif not EMBED_MODEL:
        try:
            vec_list, vec_model = rag_engine.compute_embedding(chunk, api_key=api_key)
            vec = json.dumps(vec_list)
        except Exception:
            vec, vec_model = None, ""
    return links, vec, vec_model


def _workspace_api_key(workspace_id):
    with workspace_keys_lock:
        wk = workspace_keys.get((DB, workspace_id))
    return wk or os.getenv("OPENROUTER_API_KEY", "").strip() or None


def _workspace_syllabus_context(c, workspace_id):
    rows = c.execute(
        "select s.id, s.name, s.course_name, s.json_path from source s where " + SCOPE
        + " and (s.doc_type='course_handout' or s.role='syllabus' or lower(s.name) like '%handout%' or lower(s.name) like '%syllabus%') "
        "order by s.id desc",
        (workspace_id, 0),
    ).fetchall()
    if not rows:
        return None
    ds = _get_dual_storage()
    tagger = _get_ai_tagger()
    merged_units = {}
    course_name = ""
    for r in rows:
        data = None
        if r["json_path"]:
            p = Path(r["json_path"])
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    data = None
        if not data and ds is not None and hasattr(ds, "load_source_json"):
            try:
                data = ds.load_source_json(str(DB.parent), workspace_id, r["id"])
            except Exception:
                data = None
        if isinstance(data, dict):
            if not course_name and data.get("course_name"):
                course_name = str(data["course_name"])
            for u in data.get("syllabus_units") or []:
                if isinstance(u, dict) and u.get("unit_number") is not None:
                    merged_units.setdefault(u["unit_number"], u)
        elif tagger is not None and hasattr(tagger, "extract_syllabus_units"):
            spans = c.execute("select body from span where s=? order by id", (r["id"],)).fetchall()
            txt = "\n\n".join(sp["body"] for sp in spans)
            cn, extracted = tagger.extract_syllabus_units(txt)
            if not course_name and cn:
                course_name = cn
            for u in extracted:
                merged_units.setdefault(u["unit_number"], u)
    if not merged_units:
        return None
    return {
        "course_name": course_name,
        "syllabus_units": [merged_units[k] for k in sorted(merged_units)],
    }


def _realign_workspace_to_syllabus(c, workspace_id, syllabus_context, exclude_source_id=None):
    """When a Course Handout arrives out of order, align earlier workspace spans/questions/JSONs."""
    tagger = _get_ai_tagger()
    ds = _get_dual_storage()
    if not syllabus_context or not syllabus_context.get("syllabus_units"):
        return
    rows = c.execute(
        "select s.id, s.name, s.json_path, s.md_path, s.doc_type from source s where " + SCOPE,
        (workspace_id, 0),
    ).fetchall()
    for r in rows:
        if exclude_source_id is not None and r["id"] == exclude_source_id:
            continue
        if r["doc_type"] == "course_handout":
            continue
        jdata = None
        if r["json_path"] and Path(r["json_path"]).is_file():
            try:
                jdata = json.loads(Path(r["json_path"]).read_text(encoding="utf-8"))
            except Exception:
                jdata = None
        if not isinstance(jdata, dict) and ds is not None and hasattr(ds, "load_source_json"):
            try:
                jdata = ds.load_source_json(str(DB.parent), workspace_id, r["id"])
            except Exception:
                jdata = None
        if isinstance(jdata, dict) and tagger is not None and hasattr(tagger, "align_to_syllabus"):
            aligned = tagger.align_to_syllabus(jdata, syllabus_context)
            if ds is not None and hasattr(ds, "save_dual_artifacts"):
                try:
                    paths = ds.save_dual_artifacts(DB.parent, workspace_id, r["id"], r["name"], aligned)
                    c.execute(
                        "update source set md_path=?,json_path=?,course_name=coalesce(nullif(course_name,''),?) where id=?",
                        (paths.get("md_path", ""), paths.get("json_path", ""), aligned.get("course_name", ""), r["id"]),
                    )
                except Exception:
                    pass
            for ch in aligned.get("chunks") or []:
                if ch.get("unit_number") is not None:
                    c.execute(
                        "update span set unit_number=coalesce(unit_number,?), unit_title=coalesce(nullif(unit_title,''),?) "
                        "where s=? and loc=?",
                        (ch.get("unit_number"), ch.get("unit_title") or "", r["id"], ch.get("loc") or ""),
                    )
            for q in aligned.get("questions") or []:
                if q.get("unit_number") is not None:
                    c.execute(
                        "update question_index set unit_number=coalesce(unit_number,?), unit_title=coalesce(nullif(unit_title,''),?) "
                        "where s=? and question_id=?",
                        (q.get("unit_number"), q.get("unit_title") or "", r["id"], q.get("question_id") or ""),
                    )


def refresh_pdf(row):
    # Extend immutable evidence spans so existing citations and reviewed links survive.
    issues, additions = [], []
    state = {"embed_ok": bool(EMBED_MODEL), "graph_ok": bool(GRAPH_MODEL)}
    api_key = _workspace_api_key(row["w"])
    try:
        all_units = []
        for loc, body in extract(row["name"], row["content"], issues):
            all_units.append((loc, body))
            with db() as c:
                old = c.execute("select body from span where s=? and loc=? order by id", (row["id"], loc)).fetchall()
                seen_lines = {
                    " ".join(line.casefold().split())
                    for record in old
                    for line in record["body"].splitlines()
                    if line.strip()
                }
                seen_blob = " " + " ".join(" ".join(record["body"] for record in old).casefold().split()) + " "
            new_lines = []
            for line in body.splitlines():
                normalized = " ".join(line.casefold().split())
                if normalized and normalized not in seen_lines and f" {normalized} " not in seen_blob:
                    new_lines.append(line)
                    seen_lines.add(normalized)
                    seen_blob += normalized + " "
            extra = "\n".join(new_lines).strip()
            if not extra:
                continue
            for chunk in chunk_unit(extra):
                links, vec, vec_model = _extract_chunk_metadata(chunk, issues, state, api_key=api_key)
                additions.append((loc, chunk, vec, links, vec_model))
        if any("OCR unavailable" in issue or "rendering unavailable" in issue for issue in issues):
            raise ValueError("; ".join(issues))
        meta = infer_source_metadata(row["name"], all_units, issues)
        role = str(meta.get("role") or "")
        year = meta.get("year")
        coverage = meta.get("coverage") or {}
        with db() as c:
            c.execute("begin immediate")
            if not c.execute("select 1 from pdf_refresh where s=? and state='Processing'", (row["id"],)).fetchone():
                return
            for loc, chunk, vec, links, vec_model in additions:
                insert_passage(
                    c,
                    row,
                    loc,
                    chunk,
                    vec,
                    links,
                    meta={"doc_type": row["doc_type"], "course_name": row["course_name"], "unit_number": row["unit_number"], "unit_title": row["unit_title"]},
                    model_name=vec_model,
                )
            detail = f"Added {len(additions)} evidence passages."
            if issues:
                detail += " " + " ".join(issues)[:400]
            c.execute("update pdf_refresh set state='Complete',detail=? where s=?", (detail, row["id"]))
            c.execute(
                "update source set coverage=?, role=coalesce(nullif(role,''),?), year=coalesce(year,?) where id=?",
                (json.dumps(coverage), role, year, row["id"]),
            )
            graph_engine.rebuild_academic_graph(c, row["w"], approved_only=0, processed_root=DB.parent)
    except Exception as exc:
        with db() as c:
            c.execute("update pdf_refresh set state='Failed',detail=? where s=?", (str(exc)[:500], row["id"]))


def _match_question_span_id(q, inserted_spans):
    if not inserted_spans:
        return None
    q_loc = (q.get("loc") or "").strip()
    q_text = (q.get("text") or "").strip()
    first_line = ""
    for ln in q_text.splitlines():
        if ln.strip():
            first_line = ln.strip().casefold()[:80]
            break
    if first_line:
        for loc, body_cf, pid in inserted_spans:
            if (not q_loc or loc == q_loc or q_loc in loc) and first_line in body_cf:
                return pid
        for _, body_cf, pid in inserted_spans:
            if first_line in body_cf:
                return pid
    if q_loc:
        for loc, _, pid in inserted_spans:
            if loc == q_loc:
                return pid
    return inserted_spans[0][2]


def process_one():
    with db() as c:
        c.execute("begin immediate")
        row = c.execute("select * from source where status='Queued' order by id limit 1").fetchone()
        refresh = row is None
        if refresh:
            row = c.execute(
                "select s.* from source s join pdf_refresh r on r.s=s.id where r.state='Queued' order by s.id limit 1"
            ).fetchone()
            if row is None:
                return False
            c.execute("update pdf_refresh set state='Processing' where s=?", (row["id"],))
        else:
            c.execute("update source set status='Processing', stage='OCR/Parsing' where id=?", (row["id"],))
    if refresh:
        refresh_pdf(row)
        return True

    api_key = _workspace_api_key(row["w"])
    issues, count = [], 0
    units_pairs = []
    doc_type = ""
    course_name = ""
    doc_unit_num = None
    doc_unit_title = ""
    summary_tag = ""
    doc_topics = []
    md_path = ""
    json_path = ""
    role, year, coverage = "", None, {}

    try:
        state = {"embed_ok": bool(EMBED_MODEL), "graph_ok": bool(GRAPH_MODEL)}
        category_hint = row["category_hint"] if "category_hint" in row.keys() else ""

        if extract is not _ORIGINAL_EXTRACT:
            raw_units = []
            for loc, body in extract(row["name"], row["content"], issues):
                cleaned = body.strip()
                if not cleaned:
                    continue
                units_pairs.append((loc, cleaned))
                raw_units.append({"loc": loc, "body": cleaned, "page_num": _infer_page_num(loc), "method": "extract"})
            parsed_doc = {
                "name": row["name"],
                "raw_markdown": "\n\n".join(u["body"] for u in raw_units),
                "units": raw_units,
                "coverage": ingest.summarize_coverage(raw_units, issues),
                "parser_used": "custom-extract",
            }
        else:
            parsed_doc = ingest.parse_document(row["name"], row["content"], issues, category=category_hint or None)
            for u in parsed_doc.get("units") or []:
                body = str(u.get("body", "")).strip()
                if body:
                    units_pairs.append((str(u.get("loc") or ""), body))

        if not units_pairs:
            issues.append("No readable evidence was extracted.")
            status = "Failed"
            stage = "Failed"
        else:
            with db() as c:
                c.execute("update source set stage='AI Tagging' where id=?", (row["id"],))
                syllabus_ctx = _workspace_syllabus_context(c, row["w"])
                w_row = c.execute("select chat_provider, chat_model from work where id=?", (row["w"],)).fetchone()
            db_prov = (w_row["chat_provider"] or "").strip().lower() if w_row else ""
            db_model = (w_row["chat_model"] or "").strip() if w_row else ""
            with workspace_keys_lock:
                sess_key = workspace_keys.get((DB, row["w"]))
                sess_model = workspace_models.get((DB, row["w"]))
            if db_prov:
                tagger_prov = db_prov
                tagger_model = db_model or None
            elif sess_key:
                tagger_prov = "openrouter"
                tagger_model = sess_model
            else:
                tagger_prov = os.getenv("ATLAS_CHAT_PROVIDER", "").strip().lower() or None
                tagger_model = (
                    os.getenv("ATLAS_CHAT_MODEL", "").strip()
                    or os.getenv("OPENROUTER_CHAT_MODEL", "").strip()
                    or None
                )

            tagger = _get_ai_tagger()
            if tagger is not None and hasattr(tagger, "enrich_document"):
                enriched = tagger.enrich_document(
                    row["name"],
                    parsed_doc,
                    syllabus_context=syllabus_ctx,
                    category=category_hint or None,
                    api_key=api_key,
                    provider=tagger_prov,
                    model=tagger_model,
                )
            else:
                enriched = {
                    "source_name": row["name"],
                    "doc_type": category_hint or "general",
                    "course_name": "",
                    "exam_year": None,
                    "unit_number": None,
                    "unit_title": "",
                    "topics": [],
                    "summary_tag": "",
                    "syllabus_units": [],
                    "chunks": [
                        {"loc": loc, "text": piece, "page_num": _infer_page_num(loc)}
                        for loc, body in units_pairs
                        for piece in chunk_unit(body)
                    ],
                    "questions": [],
                }

            doc_type = str(enriched.get("doc_type") or "")
            course_name = str(enriched.get("course_name") or "")
            doc_unit_num = enriched.get("unit_number")
            doc_unit_title = str(enriched.get("unit_title") or "")
            summary_tag = str(enriched.get("summary_tag") or "")
            doc_topics = enriched.get("topics") or []

            with db() as c:
                c.execute("update source set stage='Indexed' where id=?", (row["id"],))

            ds = _get_dual_storage()
            if ds is not None and hasattr(ds, "save_dual_artifacts"):
                try:
                    artifact_paths = ds.save_dual_artifacts(
                        DB.parent,
                        row["w"],
                        row["id"],
                        row["name"],
                        enriched,
                        parsed_doc=parsed_doc,
                    )
                    md_path = str(artifact_paths.get("md_path") or "")
                    json_path = str(artifact_paths.get("json_path") or "")
                except Exception as exc:
                    issues.append(f"Dual artifact save skipped ({exc}).")

            chunk_entries = enriched.get("chunks") or []
            if not chunk_entries:
                chunk_entries = [
                    {
                        "loc": loc,
                        "text": piece,
                        "page_num": _infer_page_num(loc),
                        "doc_type": doc_type,
                        "course_name": course_name,
                        "unit_number": doc_unit_num,
                        "unit_title": doc_unit_title,
                        "topics": doc_topics,
                        "summary_tag": summary_tag,
                    }
                    for loc, body in units_pairs
                    for piece in chunk_unit(body)
                ]

            inserted_spans = []
            for ch in chunk_entries:
                chunk_text = str(ch.get("text") or ch.get("body") or "").strip()
                if not chunk_text:
                    continue
                loc = str(ch.get("loc") or "Section 1")
                links, vec, vec_model = _extract_chunk_metadata(chunk_text, issues, state, api_key=api_key)
                with db() as c:
                    c.execute("begin immediate")
                    if not c.execute("select id from source where id=?", (row["id"],)).fetchone():
                        return True
                    pid = insert_passage(
                        c,
                        row,
                        loc,
                        chunk_text,
                        vec,
                        links,
                        meta={
                            "doc_type": ch.get("doc_type") or doc_type,
                            "course_name": ch.get("course_name") or course_name,
                            "unit_number": ch.get("unit_number") if ch.get("unit_number") is not None else doc_unit_num,
                            "unit_title": ch.get("unit_title") or doc_unit_title,
                            "topics": ch.get("topics") or doc_topics,
                            "summary_tag": ch.get("summary_tag") or summary_tag,
                            "page_num": ch.get("page_num"),
                        },
                        model_name=vec_model,
                    )
                inserted_spans.append((loc, chunk_text.casefold(), pid))
                count += 1

            questions = enriched.get("questions") or []
            if questions and inserted_spans:
                q_rows_to_insert = []
                for q_item in questions:
                    q_text = str(q_item.get("text") or "").strip()
                    if not q_text:
                        continue
                    sp_id = _match_question_span_id(q_item, inserted_spans)
                    try:
                        q_vec_list, q_model = rag_engine.compute_embedding(q_text, api_key=api_key)
                        q_vec = json.dumps(q_vec_list)
                    except Exception:
                        q_vec, q_model = None, ""
                    q_rows_to_insert.append(
                        (
                            row["w"],
                            row["id"],
                            sp_id,
                            str(q_item.get("question_id") or ""),
                            str(q_item.get("question_number") or ""),
                            q_text,
                            str(q_item.get("loc") or ""),
                            str(q_item.get("doc_type") or doc_type),
                            str(q_item.get("course_name") or course_name),
                            q_item.get("unit_number"),
                            str(q_item.get("unit_title") or ""),
                            json.dumps(q_item.get("topics") or []),
                            str(q_item.get("question_type") or ""),
                            q_item.get("marks"),
                            q_item.get("exam_year") or enriched.get("exam_year"),
                            str(q_item.get("summary_tag") or ""),
                            q_vec,
                            q_model,
                        )
                    )
                if q_rows_to_insert:
                    with db() as c:
                        c.executemany(
                            "insert into question_index("
                            "w,s,span_id,question_id,question_number,text,loc,doc_type,course_name,"
                            "unit_number,unit_title,topics_json,question_type,marks,exam_year,summary_tag,vec,model"
                            ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            q_rows_to_insert,
                        )

            status = "Ready" if count else "Failed"
            stage = "Graph Updated" if count else "Failed"
            meta = infer_source_metadata(row["name"], units_pairs, issues)
            role = str(meta.get("role") or "")
            year = meta.get("year") if meta.get("year") is not None else enriched.get("exam_year")
            coverage = parsed_doc.get("coverage") or meta.get("coverage") or {}
    except Exception as exc:
        issues, status, stage = [str(exc)[:400]], "Failed", "Failed"
        role, year, coverage = "", None, {}

    with db() as c:
        if status == "Failed":
            c.execute("delete from span where s=?", (row["id"],))
            c.execute("delete from question_index where s=?", (row["id"],))
        current = c.execute("select role, year from source where id=?", (row["id"],)).fetchone()
        final_role = (current["role"] if current and current["role"] else role) or ""
        final_year = current["year"] if current and current["year"] is not None else year
        c.execute(
            "update source set status=?,stage=?,warnings=?,role=?,year=?,coverage=?,"
            "doc_type=?,course_name=?,unit_number=?,unit_title=?,summary_tag=?,topics_json=?,md_path=?,json_path=? "
            "where id=?",
            (
                status,
                stage,
                json.dumps(issues),
                final_role,
                final_year,
                json.dumps(coverage),
                doc_type,
                course_name,
                doc_unit_num,
                doc_unit_title,
                summary_tag,
                json.dumps(doc_topics),
                md_path,
                json_path,
                row["id"],
            ),
        )
        if status == "Ready":
            if doc_type == "course_handout":
                s_ctx = _workspace_syllabus_context(c, row["w"])
                if s_ctx:
                    _realign_workspace_to_syllabus(c, row["w"], s_ctx, exclude_source_id=row["id"])
            graph_engine.rebuild_academic_graph(c, row["w"], approved_only=0, processed_root=DB.parent)
    return True


def worker():
    while True:
        try:
            processed = process_one()
        except sqlite3.OperationalError:
            app.logger.exception("Ingestion database operation failed; retrying in two seconds")
            time.sleep(2)
            continue
        if not processed:
            wake.wait(2)
            wake.clear()


def normalize_upload_name(raw):
    cleaned = (raw or "").strip().replace("\\", "/")
    cleaned = re.sub(r"^[A-Za-z]:", "", cleaned)
    parts = [part.strip() for part in cleaned.split("/") if part.strip() and part.strip() not in (".", "..")]
    if not parts:
        return ""
    joined = "/".join(parts)
    if len(joined) > 200:
        base = parts[-1]
        if len(base) <= 200:
            return base
        stem, dot, ext = base.rpartition(".")
        if dot and len(ext) < 16:
            return (stem[: 200 - len(ext) - 1] + "." + ext)[:200]
        return base[:200]
    return joined


def enqueue_batch(w, files, categories=None):
    normalized = []
    for idx, (raw_name, content) in enumerate(files):
        name = normalize_upload_name(raw_name)
        if not name:
            abort(400, "Every uploaded file needs a filename.")
        cat = ""
        if categories and idx < len(categories):
            cat = _normalize_upload_category(categories[idx])
        normalized.append((name, content, hashlib.sha256(content).hexdigest(), cat))
    now = int(time.time())
    queued = 0
    duplicates = []
    same_content = []
    with db() as c:
        for name, content, digest, cat in normalized:
            cur = c.execute(
                "insert into source(w,name,hash,content,status,stage,created,category_hint) "
                "values(?,?,?,?,'Queued','Uploaded',?,?) on conflict(w,name,hash) do nothing",
                (w, name, digest, content, now, cat),
            )
            if cur.rowcount:
                queued += 1
                other = c.execute(
                    "select name from source where w=? and hash=? and name<>? order by id desc limit 1",
                    (w, digest, name),
                ).fetchone()
                if other:
                    same_content.append({"name": name, "matches": other["name"]})
            else:
                duplicates.append(name)
    if queued:
        wake.set()
    return {"queued": queued, "duplicates": duplicates, "skipped": len(duplicates), "same_content": same_content}


def enqueue(w, name, content, category=None):
    cats = [category] if category is not None else None
    return enqueue_batch(w, [(name, content)], categories=cats)


@app.before_request
def local_only():
    host = request.host.split(":")[0].lower()
    if auth.is_auth_enabled():
        if host not in auth.allowed_hosts():
            abort(403)
    elif host not in ("localhost", "127.0.0.1"):
        abort(403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-Workspace-Request") != "1":
        abort(403)
    if request.is_json and not isinstance(request.get_json(), dict):
        abort(400, "Expected a JSON object.")
    if auth.is_auth_enabled():
        g.current_user = None
        public_paths = ("/", "/api/health", "/api/ready", "/api/auth/me", "/api/auth/login", "/api/auth/register", "/api/auth/logout")
        if request.path.startswith("/static/") or request.path in public_paths:
            return
        with db() as c:
            user = auth.get_authenticated_user(c, request)
            if not user:
                abort(401, "Authentication required.")
            g.current_user = user
            w = (request.view_args or {}).get("w")
            if w is not None and not auth.user_has_workspace_access(c, user["id"], w):
                abort(403, "Access to this workspace is denied.")


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def too_large(e):
    return jsonify(error="Maximum request size is 48 MiB."), 413


@app.errorhandler(HTTPException)
def api_http_error(exc):
    if request.path.startswith("/api/"):
        return jsonify(error=exc.description or exc.name), exc.code
    return exc


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/health")
def health():
    diag = ingest.ocr_diagnostics()
    return jsonify(
        ok=True,
        build=BUILD,
        db=str(DB),
        db_resolved=str(Path(DB).resolve()),
        db_name=Path(DB).name,
        root=str(Path(__file__).resolve().parent),
        pid=os.getpid(),
        auth_enabled=auth.is_auth_enabled(),
        ocr_engine=diag["active_engine"],
    )


@app.get("/api/ocr/diagnostics")
def ocr_diagnostics_route():
    return jsonify(ingest.ocr_diagnostics())


@app.get("/api/ready")
def readiness():
    try:
        with db() as c:
            c.execute("pragma busy_timeout=1000")
            for table in ("work", "source", "span", "idx", "kg_edge", "question_index"):
                c.execute(f"select 1 from {table} limit 1").fetchone()
    except sqlite3.Error:
        return jsonify(ready=False, build=BUILD), 503
    return jsonify(ready=True, build=BUILD)


@app.route("/api/workspaces", methods=["GET", "POST"])
def workspaces():
    with db() as c:
        uid = getattr(g, "current_user", None)["id"] if auth.is_auth_enabled() and getattr(g, "current_user", None) else None
        if request.method == "POST":
            name = str(request.json.get("name", "")).strip()[:100]
            if not name:
                abort(400)
            ws_id = c.execute("insert into work(name, owner_id) values(?,?)", (name, uid)).lastrowid
            if uid is not None:
                c.execute(
                    "insert into workspace_member(w, user_id, role, created) values(?,?, 'owner', ?)",
                    (ws_id, uid, int(time.time())),
                )
            return jsonify(id=ws_id)
        if uid is not None:
            rows = c.execute(
                "select w.* from work w where w.owner_id=? or exists("
                "select 1 from workspace_member m where m.w=w.id and m.user_id=?"
                ") order by w.id",
                (uid, uid),
            )
            return jsonify([dict(r) for r in rows])
        return jsonify([dict(r) for r in c.execute("select * from work order by id")])


def workspace(c, w):
    return c.execute("select * from work where id=?", (w,)).fetchone() or abort(404)


@app.route("/api/w/<int:w>/settings", methods=["POST"])
def settings(w):
    data = request.json
    with db() as c:
        c.execute("begin immediate")
        current = workspace(c, w)
        instructions = data.get("instructions", current["instructions"])
        rules = data.get("rules", current["rules"])
        approved_only = data.get("approved_only", bool(current["approved_only"]))
        if not isinstance(instructions, str) or not isinstance(rules, str) or not isinstance(approved_only, bool):
            abort(400, "Invalid workspace settings.")
        c.execute(
            "update work set instructions=?,rules=?,approved_only=? where id=?",
            (instructions[:6000], rules[:6000], int(approved_only), w),
        )
        graph_engine.rebuild_academic_graph(c, w, approved_only=int(approved_only), processed_root=DB.parent)
    return jsonify(ok=True)


@app.route("/api/w/<int:w>/sources", methods=["GET", "POST"])
def sources(w):
    with db() as c:
        cfg = workspace(c, w)
        if request.method == "GET":
            rows = c.execute(
                "select s.id,s.name,s.status,coalesce(s.stage,'Uploaded') stage,s.approved,s.warnings,s.created,"
                "coalesce(s.role,'') role,s.year,coalesce(s.coverage,'{}') coverage,"
                "coalesce(s.doc_type,'') doc_type,coalesce(s.course_name,'') course_name,"
                "s.unit_number,coalesce(s.unit_title,'') unit_title,"
                "coalesce(s.summary_tag,'') summary_tag,coalesce(s.topics_json,'[]') topics_json,"
                "coalesce(s.md_path,'') md_path,coalesce(s.json_path,'') json_path,"
                "r.state refresh_state,r.detail refresh_detail,"
                "(select count(*) from span where s=s.id) spans,"
                "(select count(*) from link l join span p on p.id=l.p where p.s=s.id) edge_count,"
                "(select count(*) from link l join span p on p.id=l.p where p.s=s.id and l.rel<>'mentions') semantic_edge_count,"
                "(" + SCOPE + ") searchable from source s left join pdf_refresh r on r.s=s.id "
                "where s.w=? order by s.id desc",
                (w, cfg["approved_only"], w),
            )
            items = []
            for row in rows:
                item = dict(row)
                try:
                    cov = json.loads(item["coverage"] or "{}")
                    item["coverage"] = cov if isinstance(cov, dict) else {}
                except ValueError:
                    item["coverage"] = {}
                try:
                    tlist = json.loads(item.pop("topics_json", "[]") or "[]")
                    item["topics"] = tlist if isinstance(tlist, list) else []
                except ValueError:
                    item["topics"] = []
                items.append(item)
            return jsonify(items)
    files = request.files.getlist("files")
    if not files:
        abort(400)
    paths = request.form.getlist("paths")
    use_paths = len(paths) == len(files)
    cat_list = request.form.getlist("categories")
    single_cat = request.form.get("category", "")
    categories = []
    batch = []
    for idx, f in enumerate(files):
        raw_name = paths[idx] if use_paths and paths[idx] else (f.filename or "")
        batch.append((raw_name, f.read()))
        categories.append(cat_list[idx] if idx < len(cat_list) and cat_list[idx] else single_cat)
    summary = enqueue_batch(w, batch, categories=categories)
    return jsonify(ok=True, **summary), 202


@app.get("/api/w/<int:w>/source/<int:s>/artifacts")
def source_artifacts(w, s):
    with db() as c:
        workspace(c, w)
        row = c.execute(
            "select id,name,status,coalesce(stage,'') stage,coalesce(doc_type,'') doc_type,"
            "coalesce(course_name,'') course_name,unit_number,coalesce(unit_title,'') unit_title,"
            "coalesce(md_path,'') md_path,coalesce(json_path,'') json_path "
            "from source where id=? and w=?",
            (s, w),
        ).fetchone() or abort(404)
    md_path = row["md_path"] or ""
    json_path = row["json_path"] or ""
    md_content = ""
    json_data = None
    if md_path and Path(md_path).is_file():
        try:
            md_content = Path(md_path).read_text(encoding="utf-8")
        except OSError:
            md_content = ""
    if json_path and Path(json_path).is_file():
        try:
            json_data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        except Exception:
            json_data = None
    if json_data is None:
        ds = _get_dual_storage()
        if ds is not None and hasattr(ds, "load_source_json"):
            try:
                json_data = ds.load_source_json(str(DB.parent), w, s)
            except Exception:
                json_data = None
    return jsonify(
        id=row["id"],
        name=row["name"],
        status=row["status"],
        stage=row["stage"],
        doc_type=row["doc_type"],
        course_name=row["course_name"],
        unit_number=row["unit_number"],
        unit_title=row["unit_title"],
        md_path=md_path,
        json_path=json_path,
        md_content=md_content,
        json_data=json_data,
    )


@app.post("/api/w/<int:w>/example")
def example(w):
    with db() as c:
        workspace(c, w)
    enqueue(
        w,
        "Maintenance log.md",
        b"# June service record\nPump P7 -> contains -> Bearing B-17\nThe P7 pump overheated on June 12. Its replacement bearing was B-17 from lot L-204.\n",
    )
    enqueue(w, "Purchasing ledger.csv", b"Lot,Component,Supplier\nL-204,B-17,Northline Supply\n")
    return jsonify(ok=True), 202


@app.route("/api/w/<int:w>/source/<int:s>", methods=["GET", "DELETE", "PATCH"])
def source(w, s):
    with db() as c:
        row = c.execute("select * from source where id=? and w=?", (s, w)).fetchone() or abort(404)
        if request.method == "DELETE":
            c.execute(
                "delete from message where w=? and exists(select 1 from json_each(message.refs) j where json_extract(j.value,'$.s')=?)",
                (w, s),
            )
            ds = _get_dual_storage()
            if ds is not None and hasattr(ds, "delete_source_artifacts"):
                try:
                    ds.delete_source_artifacts(DB.parent, w, s)
                except TypeError:
                    try:
                        ds.delete_source_artifacts(DB.parent, w, s, row["md_path"], row["json_path"])
                    except Exception:
                        pass
                except Exception:
                    pass
            else:
                for path_col in ("md_path", "json_path"):
                    if path_col in row.keys() and row[path_col]:
                        try:
                            Path(row[path_col]).unlink(missing_ok=True)
                        except OSError:
                            pass
            c.execute("delete from source where id=?", (s,))
            graph_engine.rebuild_academic_graph(c, w, approved_only=0, processed_root=DB.parent)
            return jsonify(ok=True)
        elif request.method == "PATCH":
            data = request.json
            if data.get("refresh_ocr"):
                if row["status"] != "Ready" or not row["name"].lower().endswith(".pdf"):
                    abort(409)
                c.execute(
                    "insert into pdf_refresh(s,state) values(?,'Queued') on conflict(s) do update set state='Queued',detail='' where state in ('Complete','Failed')",
                    (s,),
                )
                wake.set()
                return jsonify(ok=True)
            elif data.get("retry"):
                if row["status"] != "Failed":
                    abort(409)
                c.execute("delete from span where s=?", (s,))
                c.execute("delete from question_index where s=?", (s,))
                c.execute("update source set status='Queued',stage='Uploaded',warnings='[]' where id=?", (s,))
                wake.set()
                return jsonify(ok=True)
            elif any(k in data for k in ("approved", "role", "year", "doc_type", "course_name", "unit_number", "unit_title")):
                updates, params = [], []
                if "approved" in data:
                    if not isinstance(data["approved"], bool):
                        abort(400, "Invalid approved flag.")
                    updates.append("approved=?")
                    params.append(int(data["approved"]))
                if "role" in data:
                    role_val = data["role"]
                    if role_val is None:
                        role_val = ""
                    if not isinstance(role_val, str):
                        abort(400, "Invalid source role.")
                    updates.append("role=?")
                    params.append(" ".join(role_val.strip().lower().split())[:40])
                if "year" in data:
                    year_val = data["year"]
                    if year_val is None or (isinstance(year_val, str) and not year_val.strip()):
                        parsed_year = None
                    elif isinstance(year_val, bool):
                        abort(400, "Invalid source year.")
                    elif isinstance(year_val, int):
                        parsed_year = year_val
                    elif isinstance(year_val, str) and re.fullmatch(r"\d{4}", year_val.strip()):
                        parsed_year = int(year_val.strip())
                    else:
                        abort(400, "Year must be a 4-digit integer or empty.")
                    if parsed_year is not None and not (1900 <= parsed_year <= 2100):
                        abort(400, "Year must be between 1900 and 2100.")
                    updates.append("year=?")
                    params.append(parsed_year)
                if "doc_type" in data:
                    dt_val = str(data["doc_type"] or "").strip().lower()
                    updates.append("doc_type=?")
                    params.append(_normalize_upload_category(dt_val) or dt_val[:40])
                if "course_name" in data:
                    updates.append("course_name=?")
                    params.append(str(data["course_name"] or "").strip()[:120])
                if "unit_number" in data:
                    uval = data["unit_number"]
                    parsed_u = int(uval) if isinstance(uval, int) and not isinstance(uval, bool) else (int(uval) if isinstance(uval, str) and uval.strip().isdigit() else None)
                    updates.append("unit_number=?")
                    params.append(parsed_u)
                if "unit_title" in data:
                    updates.append("unit_title=?")
                    params.append(str(data["unit_title"] or "").strip()[:120])
                if not updates:
                    abort(400)
                params.append(s)
                c.execute(f"update source set {','.join(updates)} where id=?", params)
                updated = c.execute("select role, year, doc_type, course_name, unit_number, unit_title from source where id=?", (s,)).fetchone()
                graph_engine.rebuild_academic_graph(c, w, approved_only=0, processed_root=DB.parent)
                return jsonify(
                    ok=True,
                    role=updated["role"] or "",
                    year=updated["year"],
                    doc_type=updated["doc_type"] or "",
                    course_name=updated["course_name"] or "",
                    unit_number=updated["unit_number"],
                    unit_title=updated["unit_title"] or "",
                )
            else:
                abort(400)
        else:
            return send_file(
                io.BytesIO(row["content"]),
                download_name=row["name"],
                as_attachment=True,
                mimetype="application/octet-stream",
            )


def identifier_neighbors(c, w, policy, question, seeds):
    """Follow distinctive identifiers from top lexical hits into other sources."""
    if not seeds:
        return []
    if isinstance(seeds, (dict, sqlite3.Row)):
        seeds = [seeds]
    query_tokens = set(re.findall(r"[\w-]+", question.casefold()))
    neighbors = {}
    matched_seeds = []
    seen_identifiers = set()
    checked = 0
    for seed in seeds[:3]:
        mentions = c.execute(
            "select distinct b from link where p=? and rel='mentions' order by b",
            (seed["id"],),
        ).fetchall()
        seed_hit = False
        for (identifier,) in mentions:
            if len(identifier) < 2 or not re.search(r"\d", identifier):
                continue
            ident_cf = identifier.casefold()
            if ident_cf in query_tokens or ident_cf in seen_identifiers:
                continue
            seen_identifiers.add(ident_cf)
            checked += 1
            matches = c.execute(
                "select distinct " + FIELDS + JOIN + "join link l on l.p=p.id where " + SCOPE
                + " and p.s<>? and lower(l.b)=? and l.rel='mentions' order by p.id limit 9",
                (w, policy, seed["s"], identifier.lower()),
            ).fetchall()
            if 0 < len(matches) <= 8:
                seed_hit = True
                for r in matches:
                    neighbors.setdefault(r["id"], _enrich_span_row(r))
            if checked >= 8:
                break
        if seed_hit:
            matched_seeds.append(_enrich_span_row(seed))
        if checked >= 8:
            break
    if not neighbors:
        return []
    combined = {r["id"]: r for r in matched_seeds}
    combined.update(neighbors)
    return list(combined.values())


def semantic_candidates(c, w, policy, question, allowed_sources=None):
    from heapq import nlargest
    import numpy as np

    try:
        query = np.asarray(embedding(question), dtype=float)
        norm = np.linalg.norm(query)
        if query.ndim != 1 or not np.isfinite(norm) or norm == 0:
            return []
        query = query / norm
    except Exception:
        app.logger.warning("Query embedding unavailable; using other retrieval methods.")
        return []

    sql = "select " + FIELDS + ",p.vec" + JOIN + "where " + SCOPE + " and p.model=? and p.vec is not null"
    params = [w, policy, EMBED_MODEL]
    if allowed_sources is not None:
        if not allowed_sources:
            return []
        marks = ",".join("?" for _ in allowed_sources)
        sql += f" and p.s in ({marks})"
        params.extend(allowed_sources)
    candidates = c.execute(sql, params)

    def scored():
        for row in candidates:
            try:
                vector = np.asarray(json.loads(row["vec"]), dtype=float)
            except (ValueError, TypeError, OverflowError):
                continue
            if vector.shape != query.shape:
                continue
            length = np.linalg.norm(vector)
            if np.isfinite(length) and length > 0:
                score = float((vector / length) @ query)
                yield score, _enrich_span_row(row)

    return [row for _, row in nlargest(24, scored(), key=lambda item: item[0])]


def _enrich_span_row(row):
    return retrieval_planner.enrich_span_row(row)


def _searchable_sources(c, w, policy):
    return retrieval_planner.searchable_sources(c, w, policy)


def _extract_query_targets(q, sources, active_sources=None):
    return retrieval_planner.extract_query_targets(q, sources, ROLE_KEYWORDS, active_sources=active_sources)


def _stream_marker_spans_for_source(c, sid, marker, remaining_limit):
    return retrieval_planner.stream_marker_spans_for_source(c, sid, marker, remaining_limit)


def _extract_section_spans(c, source_ids, section_markers, limit=18):
    return retrieval_planner.extract_section_spans(c, source_ids, section_markers, limit=limit)


def _query_has_span_text(c, w, policy, needle):
    return retrieval_planner.query_has_span_text(c, w, policy, needle)


def plan_search(c, w, policy, q, active_sources=None, scope=None, prior_cited_ids=None):
    return retrieval_planner.plan_search(
        c,
        w,
        policy,
        q,
        ROLE_KEYWORDS,
        active_sources=active_sources,
        scope=scope,
        prior_cited_ids=prior_cited_ids,
        embed_fn=embedding if EMBED_MODEL else None,
        embed_model=EMBED_MODEL,
        ranker=ranker,
    )


def _hybrid_search(c, w, policy, q, allowed_sources=None, limit=6, scope=None):
    return rag_engine.hybrid_retrieve(
        c,
        w,
        q,
        approved_only=policy,
        allowed_sources=allowed_sources,
        scope=scope,
        limit=limit,
        embed_fn=embedding if EMBED_MODEL else None,
        embed_model=EMBED_MODEL,
        ranker=ranker,
    )["refs"]


def search(c, w, policy, q):
    return plan_search(c, w, policy, q)["refs"]


def _graph_coverage(c, w, policy):
    rows = c.execute(
        "select s.id, s.name, coalesce(s.role,'') role, s.year, "
        "(select count(*) from link l join span p on p.id=l.p where p.s=s.id) edge_count, "
        "(select count(*) from link l join span p on p.id=l.p where p.s=s.id and l.rel<>'mentions') semantic_edge_count "
        "from source s where " + SCOPE + " order by s.name",
        (w, policy),
    ).fetchall()
    ready = [dict(r) for r in rows]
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
            {"id": r["id"], "name": r["name"], "role": r["role"], "year": r["year"], "edge_count": r["edge_count"]}
            for r in ready
            if r["semantic_edge_count"] == 0
        ],
    }


@app.post("/api/w/<int:w>/graph/relink")
def graph_relink(w):
    with db() as c:
        cfg = workspace(c, w)
        s_ctx = _workspace_syllabus_context(c, w)
        if s_ctx:
            _realign_workspace_to_syllabus(c, w, s_ctx)
        res = graph_engine.rebuild_academic_graph(
            c, w, approved_only=cfg["approved_only"], processed_root=DB.parent
        )
    return jsonify(ok=True, **res)


@app.get("/api/w/<int:w>/graph")
def graph(w):
    term = request.args.get("q", "").strip()
    relation = request.args.get("relation", "").strip()
    source_arg = request.args.get("source", "").strip()
    node_arg = request.args.get("node", "").strip()
    node_id_arg = request.args.get("node_id", "").strip()
    node_type = request.args.get("node_type", "").strip().lower()
    unit_arg = request.args.get("unit", "").strip()
    if len(term) > 250 or len(relation) > 250 or len(node_arg) > 250 or len(node_id_arg) > 250:
        return jsonify(error="Graph filters must be 250 characters or fewer"), 400
    source_id = None
    if source_arg:
        if not source_arg.isascii() or not source_arg.isdecimal():
            return jsonify(error="Invalid source filter"), 400
        source_id = int(source_arg)

    with db() as c:
        policy = workspace(c, w)["approved_only"]
        payload = graph_engine.get_graph_payload(
            c,
            w,
            approved_only=policy,
            q=term,
            node_type=node_type,
            unit=unit_arg or None,
            source_id=source_id,
            node_id=node_id_arg or None,
            relation=relation,
            node=node_arg,
        )
        if request.args.get("details") == "1":
            return jsonify(payload)
        return jsonify(payload["edges"])


@app.get("/api/w/<int:w>/study-cards")
def study_cards(w):
    kind = (request.args.get("kind") or "all").strip().lower()
    if kind not in ("all", "pyq", "practice"):
        return jsonify(error="Invalid study card kind"), 400
    term = (request.args.get("q") or "").strip()
    unit_arg = (request.args.get("unit") or "").strip()
    if len(term) > 250 or len(unit_arg) > 50:
        return jsonify(error="Study card filters must be 250 characters or fewer"), 400

    with db() as c:
        policy = workspace(c, w)["approved_only"]
        payload = graph_engine.get_graph_payload(
            c,
            w,
            approved_only=policy,
            q=term,
            unit=unit_arg or None,
        )
        nodes = payload.get("nodes") or []
        q_nodes = [n for n in nodes if n.get("node_type") in ("practice_question", "pyq_question")]
        ppt_nodes = [n for n in nodes if n.get("node_type") == "unit_ppt"]

        span_ids = sorted({
            int(n["span_id"])
            for n in (q_nodes + ppt_nodes)
            if n.get("span_id") is not None and str(n["span_id"]).isdigit()
        })
        span_bodies = {}
        if span_ids:
            placeholders = ",".join("?" for _ in span_ids)
            rows = c.execute(
                f"select p.id, p.body {JOIN} where p.id in ({placeholders}) and {EVIDENCE_SCOPE}",
                (*span_ids, w, policy),
            ).fetchall()
            span_bodies = {int(r["id"]): (r["body"] or "").strip() for r in rows}

        pyq_count = sum(1 for n in q_nodes if n.get("node_type") == "pyq_question")
        practice_count = sum(1 for n in q_nodes if n.get("node_type") == "practice_question")

        cards = []
        units_seen = {}
        for n in q_nodes:
            ntype = n.get("node_type")
            ckind = "pyq" if ntype == "pyq_question" else "practice"
            if kind != "all" and ckind != kind:
                continue
            u_num = n.get("unit_number")
            u_title = n.get("unit_title") or ""
            if u_num is not None:
                units_seen[u_num] = u_title
            topics = list(n.get("topics") or [])
            topic_set = {str(t).lower() for t in topics if t}
            meta = n.get("metadata") or {}
            sid = n.get("span_id")
            body = span_bodies.get(int(sid), "") if sid is not None and str(sid).isdigit() else ""
            question_text = body or (n.get("preview") or n.get("label") or "").strip()

            related = []
            for pnode in ppt_nodes:
                p_topics = {str(t).lower() for t in (pnode.get("topics") or []) if t}
                same_unit = u_num is not None and pnode.get("unit_number") == u_num
                shared = len(topic_set & p_topics) if topic_set and p_topics else 0
                if same_unit or shared > 0:
                    psid = pnode.get("span_id")
                    pbody = span_bodies.get(int(psid), "") if psid is not None and str(psid).isdigit() else ""
                    related.append((
                        (2 if same_unit else 0) + shared,
                        {
                            "span_id": psid,
                            "label": pnode.get("label") or pnode.get("source_name") or "Unit Notes",
                            "source_name": pnode.get("source_name") or "",
                            "loc": pnode.get("loc") or "",
                            "preview": (pbody or pnode.get("preview") or "")[:240],
                        },
                    ))
            related.sort(key=lambda item: -item[0])

            cards.append({
                "id": n.get("id"),
                "node_type": ntype,
                "kind": ckind,
                "label": n.get("label") or "",
                "question": question_text,
                "summary_tag": n.get("summary_tag") or "",
                "unit_number": u_num,
                "unit_title": u_title,
                "topics": topics[:8],
                "source_id": n.get("source_id"),
                "source_name": n.get("source_name") or "",
                "loc": n.get("loc") or "",
                "span_id": sid,
                "question_type": meta.get("question_type") or "",
                "marks": meta.get("marks"),
                "exam_year": meta.get("exam_year"),
                "related_notes": [item[1] for item in related[:2]],
            })

        units_list = [
            {"unit_number": k, "unit_title": v}
            for k, v in sorted(units_seen.items(), key=lambda x: (int(x[0]) if str(x[0]).isdigit() else 999, str(x[0])))
        ]
        return jsonify({
            "ok": True,
            "cards": cards,
            "counts": {"total": len(q_nodes), "pyq": pyq_count, "practice": practice_count},
            "units": units_list,
        })


@app.get("/api/w/<int:w>/evidence/<int:e>")
def evidence(w, e):
    with db() as c:
        row = (
            c.execute(
                "select "
                + FIELDS
                + ",p.display_math,coalesce(s.role,'') role,s.year,"
                "(s.id<>(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready')) superseded "
                + JOIN
                + "where p.id=? and "
                + EVIDENCE_SCOPE,
                (e, w, workspace(c, w)["approved_only"]),
            ).fetchone()
            or abort(404)
        )
        item = _enrich_span_row(row)
        stored = item.pop("display_math")
        item["display_body"] = (stored or item["body"]) if stored is not None else format_math(item["body"], item["name"])
        item["superseded"] = bool(item["superseded"])
        return jsonify(item)


@app.get("/api/w/<int:w>/source/<int:s>/passages")
def source_passages(w, s):
    query = request.args.get("q", "").strip()
    cursor = request.args.get("after", "0")
    if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 18 or len(query) > 200:
        abort(400, "Invalid passage search.")
    with db() as c:
        c.execute("begin")
        scope_args = (w, workspace(c, w)["approved_only"])
        source = c.execute("select s.name from source s where s.id=? and " + SCOPE, (s, *scope_args)).fetchone() or abort(404)
        matches = c.execute(
            "select p.id,p.loc,substr(p.body,1,240) preview from span p "
            "where p.s=? and p.id>? and (instr(lower(p.body),lower(?)) "
            "or instr(lower(p.loc),lower(?))) order by p.id limit 21",
            (s, int(cursor), query, query),
        ).fetchall()
        page = [dict(row, display_preview=format_math(row["preview"], source["name"])) for row in matches[:20]]
        return jsonify(items=page, next_after=page[-1]["id"] if len(matches) > 20 else None)


@app.get("/api/w/<int:w>/evidence/<int:e>/page")
def page_preview(w, e):
    import pypdfium2 as pdfium

    with db() as c:
        row = (
            c.execute(
                "select s.content,s.name,p.loc " + JOIN + "where p.id=? and " + EVIDENCE_SCOPE,
                (e, w, workspace(c, w)["approved_only"]),
            ).fetchone()
            or abort(404)
        )
    page = re.fullmatch(r"Page (\d+)", row["loc"])
    if not page or not row["name"].lower().endswith(".pdf"):
        abort(404)
    page_index = int(page[1]) - 1
    with PDF_LOCK, pdfium.PdfDocument(row["content"]) as pdf:
        if page_index < 0 or page_index >= len(pdf):
            abort(404)
        p = pdf[page_index]
        try:
            out = io.BytesIO()
            p.render(scale=min(2, 1500 / max(p.get_size()))).to_pil().save(out, format="PNG")
        finally:
            p.close()
    out.seek(0)
    return send_file(out, mimetype="image/png", max_age=0)


@app.route("/api/w/<int:w>/evidence/<int:e>/links", methods=["GET", "POST"])
def evidence_links(w, e):
    with db() as c:
        if request.method == "POST":
            c.execute("begin immediate")
        c.execute("select p.id " + JOIN + "where p.id=? and " + EVIDENCE_SCOPE, (e, w, workspace(c, w)["approved_only"])).fetchone() or abort(404)
        if request.method == "POST":
            triple = [str(request.json.get(k, "")).strip()[:100] for k in ("subject", "relation", "object")]
            if not all(triple):
                abort(400)
            record = (e, triple[0], "Reviewed: " + triple[1], triple[2])
            if not c.execute("select 1 from link where p=? and a=? and rel=? and b=?", record).fetchone():
                c.execute("insert into link(p,a,rel,b) values(?,?,?,?)", record)
            graph_engine.rebuild_academic_graph(c, w, approved_only=0, processed_root=DB.parent)
        return jsonify([dict(r) for r in c.execute("select a,rel,b from link where p=? order by id", (e,))])


@app.get("/api/ollama/models")
def ollama_models():
    return jsonify(chat_provider.list_ollama_models())


@app.get("/api/model/config")
def model_config():
    provider, model = chat_provider.configuration()
    modes = {"off": "off", "ollama": "local", "openai": "hosted", "openrouter": "hosted"}
    allow_paid = chat_provider.allow_paid_models()
    or_embed = os.getenv("OPENROUTER_EMBED_MODEL", "").strip() if allow_paid else ""
    return jsonify(
        provider=provider,
        model=model,
        mode=modes.get(provider, "unknown"),
        allow_paid=allow_paid,
        embed_model=or_embed or EMBED_MODEL or rag_engine.LOCAL_EMBED_MODEL,
    )


workspace_keys = {}
workspace_models = {}
resolved_models = {}
workspace_keys_lock = threading.Lock()


def _workspace_db_model_override(w):
    if not DB.exists():
        return "", ""
    try:
        with closing(sqlite3.connect(DB, timeout=5)) as conn:
            row = conn.execute("select chat_provider, chat_model from work where id=?", (w,)).fetchone()
            if row:
                return (row[0] or "").strip().lower(), (row[1] or "").strip()
    except sqlite3.Error:
        pass
    return "", ""


@app.before_request
def bind_workspace_key():
    w = (request.view_args or {}).get("w")
    if w is not None:
        db_prov, db_model = _workspace_db_model_override(w)
        with workspace_keys_lock:
            key = workspace_keys.get((DB, w))
            sess_model = workspace_models.get((DB, w))
        g.prov_token = chat_provider.workspace_provider.set(db_prov or None)
        g.key_token = chat_provider.workspace_key.set(key)
        g.model_token = chat_provider.workspace_model.set(db_model or sess_model or None)


@app.teardown_request
def release_workspace_key(error):
    ptoken = g.pop("prov_token", None)
    if ptoken is not None:
        chat_provider.workspace_provider.reset(ptoken)
    token = g.pop("key_token", None)
    if token is not None:
        chat_provider.workspace_key.reset(token)
    mtoken = g.pop("model_token", None)
    if mtoken is not None:
        chat_provider.workspace_model.reset(mtoken)


def _record_resolved_model(w, model_name):
    if model_name:
        with workspace_keys_lock:
            resolved_models[DB, w] = model_name


@app.route("/api/w/<int:w>/model", methods=["GET", "PUT", "DELETE"])
def workspace_model(w):
    with db() as c:
        w_row = workspace(c, w)
    if request.method == "GET":
        response = model_config()
        with workspace_keys_lock:
            resolved = resolved_models.get((DB, w))
            has_sess_key = bool(workspace_keys.get((DB, w)))
        db_prov = (w_row["chat_provider"] if "chat_provider" in w_row.keys() else "") or ""
        source = "workspace" if (db_prov.strip() or has_sess_key) else "default"
        return jsonify(
            **response.get_json(),
            session_key=bool(chat_provider.workspace_key.get()),
            resolved_model=resolved,
            source=source,
            has_env_openrouter_key=bool(os.getenv("OPENROUTER_API_KEY", "").strip()),
        )
    if request.method == "DELETE":
        with db() as c:
            c.execute("update work set chat_provider='', chat_model='' where id=?", (w,))
        with workspace_keys_lock:
            resolved_models.pop((DB, w), None)
            workspace_keys.pop((DB, w), None)
            workspace_models.pop((DB, w), None)
        return jsonify(ok=True)

    payload = request.json
    raw_prov = payload.get("provider")
    if raw_prov is not None:
        if not isinstance(raw_prov, str):
            return jsonify(error="Invalid provider."), 400
        prov = raw_prov.strip().lower()
        if prov not in ("ollama", "openrouter", "off"):
            return jsonify(error="Unsupported provider."), 400
    else:
        prov = "openrouter"

    raw_model = payload.get("model")
    if raw_model is not None and not isinstance(raw_model, str):
        return jsonify(error="Invalid model name."), 400

    if prov == "off":
        with db() as c:
            c.execute("update work set chat_provider='off', chat_model='' where id=?", (w,))
        with workspace_keys_lock:
            resolved_models.pop((DB, w), None)
            workspace_models.pop((DB, w), None)
        return jsonify(ok=True, provider="off", model="")

    if prov == "ollama":
        chosen_model = (raw_model or "").strip()[:120] or "qwen3.5:4b"
        with db() as c:
            c.execute("update work set chat_provider='ollama', chat_model=? where id=?", (chosen_model, w))
        with workspace_keys_lock:
            resolved_models.pop((DB, w), None)
            workspace_models[DB, w] = chosen_model
        return jsonify(ok=True, provider="ollama", model=chosen_model)

    # OpenRouter branch
    raw_key = payload.get("key")
    new_key = None
    if raw_key is not None and (not isinstance(raw_key, str) or raw_key.strip()):
        if not isinstance(raw_key, str) or not re.fullmatch(r"sk-or-[A-Za-z0-9_-]{12,500}", raw_key.strip()):
            return jsonify(error="Enter a valid OpenRouter API key."), 400
        new_key = raw_key.strip()
    else:
        with workspace_keys_lock:
            existing_key = workspace_keys.get((DB, w))
        if not existing_key and not os.getenv("OPENROUTER_API_KEY", "").strip():
            return jsonify(error="Enter a valid OpenRouter API key."), 400

    chosen_model = (raw_model or "").strip()[:120] or "openrouter/free"
    if (
        not chat_provider.allow_paid_models()
        and chosen_model != "openrouter/free"
        and not chosen_model.endswith(":free")
    ):
        return jsonify(error="Select a free OpenRouter model (openrouter/free or ending in :free)."), 400

    with db() as c:
        c.execute("update work set chat_provider='openrouter', chat_model=? where id=?", (chosen_model, w))
    with workspace_keys_lock:
        resolved_models.pop((DB, w), None)
        if new_key is not None:
            workspace_keys[DB, w] = new_key
        workspace_models[DB, w] = chosen_model
    return jsonify(ok=True, provider="openrouter", model=chosen_model)


@app.post("/api/w/<int:w>/model/check")
def workspace_model_check(w):
    with db() as c:
        workspace(c, w)
    status = chat_provider.check()
    _record_resolved_model(w, status.get("resolved_model"))
    return jsonify(status)


@app.post("/api/model/check")
def check_chat_provider():
    return jsonify(chat_provider.check())


_resolve_or_create_conversation = chat_routes._resolve_or_create_conversation
_load_committed_client_message = chat_routes._load_committed_client_message
_format_candidate_obj = chat_routes._format_candidate_obj
_extract_citation_indices = chat_routes._extract_citation_indices
_validate_generated_answer = chat_routes._validate_generated_answer
_load_visible_history = chat_routes._load_visible_history
_persist_chat_message = chat_routes._persist_chat_message
_prepare_chat_turn = chat_routes._prepare_chat_turn
_finalize_generation_output = chat_routes._finalize_generation_output
conversations = chat_routes.conversations
delete_conversation = chat_routes.delete_conversation
chat = chat_routes.chat
chat_stream = chat_routes.chat_stream


if __name__ == "__main__":
    from werkzeug.serving import make_server

    host = os.environ.get("ATLAS_HOST", "127.0.0.1")
    port = int(os.environ.get("ATLAS_PORT", "7864"))
    server = make_server(host, port, app, threaded=True)
    if RERANK_MODEL:
        from sentence_transformers import CrossEncoder

        ranker = CrossEncoder(RERANK_MODEL, local_files_only=True)
    from worker_lock import worker_lock

    with worker_lock(DB):
        init()
        threading.Thread(target=worker, name="folio-ingest", daemon=True).start()
        print(f"Folio is listening at http://{host}:{port}/", flush=True)
        server.serve_forever()
