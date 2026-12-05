"""RAG Engine: Embeddings, 3-Way Intent Router, Hybrid BM25+Dense+Metadata Retrieval, and Graph Augmentation."""
import hashlib
import json
import math
import os
import re
from itertools import groupby
from heapq import nlargest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

try:
    from rank_bm25 import BM25Okapi
except ImportError:  # pragma: no cover
    BM25Okapi = None


EMBED_DIM = 256
LOCAL_EMBED_MODEL = "local-hash-256"

STOP = set(
    "a an the that this of for with in on and who what where when why is has can me tell please did does "
    "was to from which how i it are do show about all out list every question questions hi hey hello hiya "
    "thanks thank there give find explain describe summarize compare between any some more most many much "
    "into onto upon over under above below or not no yes if as at by be been being am were will would could "
    "should may might must shall have had having get got make made need want know done doing their them they "
    "then than these those such only also just very so up down off here now other another each both few same "
    "own you your we our my us he she his her its".split()
)

DOC_TYPE_PATTERNS = (
    ("pyq", re.compile(r"\b(pyqs?|past\s+(?:year\s+)?papers?|previous\s+year|exam\s+questions?|midterm|final\s+exam)\b", re.I)),
    ("practice_question", re.compile(r"\b(practice\s+(?:questions?|problems?|sets?|sheets?)|tutorials?|worksheets?|exercises?)\b", re.I)),
    ("unit_ppt", re.compile(r"\b(ppts?|slides?|lecture\s+notes?|lectures?|notes?|decks?)\b", re.I)),
    ("course_handout", re.compile(r"\b(handouts?|syllabus|syllabi|course\s+outline|curriculum)\b", re.I)),
)

_PURE_GREETING_RE = re.compile(
    r"^(?:hi+|hello+|hey+|hiya|howdy|greetings|yo|good\s+(?:morning|afternoon|evening|night)|"
    r"(?:ok(?:ay)?\s+)?thanks?(?:\s+(?:you|so\s+much|a\s+lot))?|thx|ty|cheers|bye+|goodbye|"
    r"how\s+are\s+you|who\s+are\s+you|what\s+can\s+you\s+do|nice\s+to\s+meet\s+you|"
    r"(?:ok|okay|cool|great|awesome|got\s+it|sounds\s+good))(?:\s+(?:there|folio|assistant|bot))?[\s!.,?]*$",
    re.I,
)

_GREETING_PREFIX_RE = re.compile(
    r"^(?:hi+|hello+|hey+|hiya|howdy|greetings|good\s+(?:morning|afternoon|evening)|"
    r"thanks?(?:\s+you)?)(?:\s+(?:there|folio|assistant))?(?:[,!.:;]+\s*|\s+(?:[-–—]+\s*)?)(?=\S)",
    re.I,
)

_CHITCHAT_RE = re.compile(
    r"^(?:tell\s+me\s+a\s+(?:joke|story|fun\s+fact)|sing\s+a\s+song|how(?:'s|\s+is)\s+(?:it\s+going|your\s+day)|"
    r"what(?:'s|\s+is)\s+up|you\s+are\s+(?:great|helpful|awesome)|haha+|lol+)\b",
    re.I,
)

_GENERAL_CODING_RE = re.compile(
    r"\b(?:hello\s+world|fizzbuzz|bubble\s+sort|quick\s+sort|merge\s+sort|palindrome|"
    r"fibonacci|todo\s+app|web\s+scraper|calculator|snippet|boilerplate)\b|"
    r"\b(?:write|create|build|generate|make|give\s+me|show\s+me|print|code|implement)\s+"
    r"(?:a\s+|an\s+|the\s+)?(?:simple\s+|basic\s+|short\s+)?"
    r"(?:(?:python|java|c\+\+|cpp|c#|javascript|js|typescript|ts|go|golang|rust|ruby|php|bash|sql|html|css)\s+"
    r"(?:program|script|code|function|method|class|loop|example|app|snippet)|"
    r"(?:program|script|code|function|method|class|loop|hello\s+world|example|app)\s+"
    r"(?:in|using|with|for|to)\b.*\b(?:python|java|c\+\+|cpp|c#|javascript|js|typescript|ts|go|golang|rust|ruby|php|bash|html|css|sql))\b|"
    r"\bhow\s+(?:do\s+i|to)\s+(?:write|print|sort|loop|reverse|parse|install)\b.*\b(?:in\s+(?:python|java|c\+\+|javascript|js|rust|go))\b",
    re.I,
)

_GENERAL_KNOWLEDGE_RE = re.compile(
    r"^(?:what\s+is\s+the\s+(?:capital|population|currency|weather|temperature|time|tallest|largest)\b|"
    r"who\s+(?:won|is\s+the\s+(?:president|prime\s+minister|ceo))|"
    r"(?:recipe|cook|bake)\s+(?:for|a)\b|"
    r"translate\s+.+\s+(?:to|into)\s+\w+|"
    r"recommend\s+(?:a|some)\s+(?:movie|book|song|restaurant))\b",
    re.I,
)

_STUDY_ANCHOR_RE = re.compile(
    r"\b(?:unit\s*\d+|module\s*\d+|chapter\s*\d+|week\s*\d+|lecture|slides?|ppt|pptx|"
    r"notes?|handout|syllabus|curriculum|pyqs?|past\s+paper|previous\s+year|exam|midterm|final|"
    r"practice\s+(?:question|problem|set|sheet)|tutorial|assignment|homework|worksheets?|"
    r"part\s+[a-z0-9]+|section\s+[a-z0-9]+|question\s+[a-z]?\d+|q\d+|marks|rubric|"
    r"source|sources|document|documents|uploaded|workspace|passage|citation|cite|"
    r"my\s+notes|our\s+notes|these\s+notes|course\s+material|defined\s+in|derive|derivation)\b",
    re.I,
)

_GRAPH_GAP_COVERAGE_RE = re.compile(
    r"\b(?:which|what)\s+(?:all\s+)?(?:of\s+the\s+)?(?:syllabus\s+)?(?:units?|modules?|topics?|documents?|papers?|sources?|files?)\b"
    r".*\b(?:have|has|are|lack|need|missing|without|no\s+practice|pending|unassigned|fallback|covered|overlap|share)\b|"
    r"\b(?:show|list|find|identify|give)\b.*\b(?:syllabus|coverage|pending\s+syllabus|unassigned\s+documents?|"
    r"fallback\s+units?|cross[-\s]?links?|shares[_\s]topic|units?\s+(?:missing|without|lacking|that\s+have\s+no))\b|"
    r"\b(?:syllabus|unit|topic|graph|pyq|practice)\s+(?:coverage|gaps?|stats|statistics|structure|alignment|overview)\b|"
    r"\bcoverage\s+(?:per|across|by|for)\s+(?:units?|modules?|syllabus)\b|"
    r"\b(?:pending\s+syllabus|unassigned\s+documents?|fallback\s+units?|shares[_\s]topic)\b|"
    r"\bhow\s+many\s+(?:units?|modules?|pyqs?|practice\s+questions?|nodes?|edges?)\b",
    re.I,
)

_GRAPH_UNIT_INVENTORY_RE = re.compile(
    r"^(?:list|show|give\s+me|what\s+are|find|display)\b.*\b(?:unit|module)\s*\d+\b"
    r".*\b(?:pyqs?|past\s+questions?|practice\s+questions?|questions?|topics?|papers?|notes?|ppts?|artifacts?)\b",
    re.I,
)

_GRAPH_UNIT_LIST_RE = re.compile(
    r"^(?:list|show|what\s+are)\s+(?:all\s+)?(?:the\s+)?(?:units?|modules?)\b(?:\s+in\s+(?:the\s+)?(?:syllabus|course|handout|workspace))?[\s?!.]*$",
    re.I,
)

_SOLVE_OR_EXPLAIN_RE = re.compile(
    r"\b(?:solve|explain|answer|derive|prove|calculate|evaluate|walk\s+through|teach|using\s+my\s+notes|from\s+(?:my|the)\s+notes)\b",
    re.I,
)

_FOLLOWUP_RE = re.compile(
    r"\b(?:it|that|those|these|this|its|their|they|them|one|ones|what\s+about|how\s+about|"
    r"more\s+detail|elaborate|explain\s+further|summarize\s+this|key\s+takeaways|part\s+[a-z0-9]+|"
    r"again|re-?explain|clarify|say\s+that\s+again)\b",
    re.I,
)

_EXPLICIT_DOC_OR_Q_RE = re.compile(
    r"\b(?:q\.?\s*\d+(?:\s*\([a-z0-9]+\))?|question\s*\d+|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?:19|20)\d{2}|"
    r"(?:19|20)\d{2}\s+(?:paper|exam|pyq|endsem|midsem|quiz|test)|"
    r"(?:from|in|on|using)\s+(?:my|the)\s+(?:[\w.-]+\s+){0,4}"
    r"(?:paper|notes|slides|handout|ppt|exam|syllabus|unit|document|source|pdf|file|book))\b",
    re.I,
)


def _matches_source_reference(q_cf, sources_manifest):
    if not sources_manifest or not q_cf:
        return False
    for src in sources_manifest:
        if not isinstance(src, dict):
            continue
        name = str(src.get("name") or "").strip().casefold()
        stem = re.sub(r"\.[a-z0-9]{1,5}$", "", name)
        if stem and len(stem) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(stem)}(?![a-z0-9])", q_cf):
            return True
        course = str(src.get("course_name") or "").strip().casefold()
        if course and len(course) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(course)}(?![a-z0-9])", q_cf):
            return True
    return False


def ensure_rag_schema(conn):
    """Ensure span metadata columns and question_index vector table exist."""
    existing = {row[1] for row in conn.execute("pragma table_info(span)")}
    for name, ddl in (
        ("doc_type", "text not null default ''"),
        ("course_name", "text not null default ''"),
        ("unit_number", "integer"),
        ("unit_title", "text not null default ''"),
        ("topics_json", "text not null default '[]'"),
        ("summary_tag", "text not null default ''"),
        ("page_num", "integer"),
    ):
        if name not in existing:
            conn.execute(f"alter table span add column {name} {ddl}")

    conn.executescript(
        """
        create table if not exists question_index(
            id integer primary key autoincrement,
            w integer references work(id) on delete cascade,
            s integer references source(id) on delete cascade,
            span_id integer references span(id) on delete set null,
            question_id text not null default '',
            question_number text not null default '',
            text text not null,
            loc text not null default '',
            doc_type text not null default '',
            course_name text not null default '',
            unit_number integer,
            unit_title text not null default '',
            topics_json text not null default '[]',
            question_type text not null default '',
            marks integer,
            exam_year integer,
            summary_tag text not null default '',
            vec text,
            model text not null default ''
        );
        create index if not exists by_q_work on question_index(w, unit_number, doc_type);
        create index if not exists by_q_span on question_index(w,span_id);
        create index if not exists by_q_source on question_index(s);
        """
    )


def _tokenize_features(text):
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").casefold())
    features = []
    for idx, tok in enumerate(tokens):
        features.append((f"u:{tok}", 1.0))
        if len(tok) >= 5:
            features.append((f"s:{tok[:5]}", 0.55))
        if idx + 1 < len(tokens):
            features.append((f"b:{tok}_{tokens[idx + 1]}", 0.8))
        compact = tok.replace("-", "")
        if len(compact) >= 3:
            for i in range(len(compact) - 2):
                features.append((f"c3:{compact[i:i + 3]}", 0.35))
        if len(compact) >= 4:
            for i in range(len(compact) - 3):
                features.append((f"c4:{compact[i:i + 4]}", 0.35))
    return features


def local_hash_embedding(text, dim=EMBED_DIM):
    """Deterministic normalized 256-dim CPU projection using signed blake2b hashing."""
    vec = np.zeros(dim, dtype=np.float32)
    features = _tokenize_features(text)
    if not features:
        return [0.0] * dim
    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        bucket = h % dim
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[bucket] += sign * weight
    norm = float(np.linalg.norm(vec))
    if math.isfinite(norm) and norm > 0.0:
        vec = vec / norm
    return [round(float(x), 6) for x in vec.tolist()]


def _post_json(url, payload, headers=None, timeout=15):
    req = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers or {"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def compute_embedding(text, api_key=None):
    """Compute vector embedding: Ollama ATLAS_EMBED_MODEL -> OpenRouter OPENROUTER_EMBED_MODEL -> local-hash-256."""
    content = (text or "").strip()
    if not content:
        return [0.0] * EMBED_DIM, LOCAL_EMBED_MODEL

    ollama_model = os.getenv("ATLAS_EMBED_MODEL", "").strip()
    if ollama_model:
        try:
            data = _post_json(
                "http://127.0.0.1:11434/api/embed",
                {"model": ollama_model, "input": content},
                timeout=15,
            )
            embs = data.get("embeddings") or []
            if embs and isinstance(embs[0], list) and embs[0]:
                arr = [float(x) for x in embs[0]]
                if all(math.isfinite(x) for x in arr):
                    return arr, ollama_model
        except Exception:
            pass

    or_embed_model = os.getenv("OPENROUTER_EMBED_MODEL", "").strip()
    or_key = (api_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    allow_paid = os.getenv("FOLIO_ALLOW_PAID_MODELS", "").strip().lower() in ("1", "true", "yes", "on")
    if or_embed_model and or_key and allow_paid:
        try:
            data = _post_json(
                "https://openrouter.ai/api/v1/embeddings",
                {"model": or_embed_model, "input": content},
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + or_key,
                },
                timeout=20,
            )
            items = data.get("data") or []
            if items and isinstance(items[0], dict) and isinstance(items[0].get("embedding"), list):
                arr = [float(x) for x in items[0]["embedding"]]
                if arr and all(math.isfinite(x) for x in arr):
                    return arr, or_embed_model
        except Exception:
            pass

    return local_hash_embedding(content, dim=EMBED_DIM), LOCAL_EMBED_MODEL


def decode_vector(raw):
    if not raw:
        return None
    try:
        arr = np.asarray(json.loads(raw), dtype=np.float32)
    except (ValueError, TypeError, OverflowError):
        return None
    if arr.ndim != 1 or arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    return arr


def _split_greeting(question):
    stripped = (question or "").strip()
    if _PURE_GREETING_RE.fullmatch(stripped):
        return True, ""
    without_prefix = _GREETING_PREFIX_RE.sub("", stripped, count=1).strip()
    if without_prefix and without_prefix != stripped and not _PURE_GREETING_RE.fullmatch(without_prefix):
        return False, without_prefix
    return False, stripped


def _collect_corpus_terms(sources_manifest, graph_stats):
    terms = set()
    for src in (sources_manifest or []):
        if not isinstance(src, dict):
            continue
        for key in ("name", "course_name", "unit_title", "summary_tag", "role", "doc_type"):
            val = str(src.get(key) or "").casefold()
            for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", val):
                if len(tok) >= 3 and tok not in STOP and tok not in {"pdf", "pptx", "ppt", "docx", "xlsx", "csv", "txt", "md"}:
                    terms.add(tok)
        for topic in (src.get("topics") or []):
            for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(topic).casefold()):
                if len(tok) >= 3 and tok not in STOP:
                    terms.add(tok)
    if isinstance(graph_stats, dict):
        for u in (graph_stats.get("units") or []):
            if isinstance(u, dict):
                for tok in re.findall(r"[a-z0-9]+", str(u.get("unit_title") or "").casefold()):
                    if len(tok) >= 3 and tok not in STOP:
                        terms.add(tok)
        for topic in (graph_stats.get("topics") or []):
            for tok in re.findall(r"[a-z0-9]+", str(topic).casefold()):
                if len(tok) >= 3 and tok not in STOP:
                    terms.add(tok)
    return terms


def _strip_json_fences(raw_text):
    text = (raw_text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else text


def _parse_intent_response(content, method, question):
    parsed = json.loads(_strip_json_fences(content))
    intent = str(parsed.get("intent") or "").strip().upper()
    if intent in ("CASUAL", "GRAPH_QUERY", "RAG_STUDY"):
        return {
            "intent": intent,
            "confidence": 0.92,
            "reason": str(parsed.get("reason") or "llm_router"),
            "method": method,
            "is_pure_greeting": False,
            "substantive_query": question,
        }
    return None


def _llm_classify_intent(question, sources_manifest, graph_stats, history, api_key, provider=None, model=None):
    prov = (provider or "").strip().lower()
    if prov == "off":
        return None
    or_key = (api_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    if not prov:
        env_prov = os.getenv("ATLAS_CHAT_PROVIDER", "").strip().lower()
        if or_key and env_prov != "ollama":
            prov = "openrouter"
        elif env_prov == "ollama":
            prov = "ollama"
        elif env_prov == "off":
            return None

    manifest_brief = [
        {
            "name": s.get("name"),
            "doc_type": s.get("doc_type") or s.get("role"),
            "course_name": s.get("course_name"),
            "unit_number": s.get("unit_number"),
            "topics": (s.get("topics") or [])[:6],
        }
        for s in (sources_manifest or [])[:20]
        if isinstance(s, dict)
    ]
    recent = [
        {"q": m.get("q"), "intent": m.get("intent")}
        for m in (history or [])[-2:]
        if isinstance(m, dict)
    ]
    system = (
        "You are a dynamic Retrieval Gate. Classify the user's message into exactly one intent: CASUAL, GRAPH_QUERY, or RAG_STUDY. "
        "Return strict JSON: {\"intent\": \"CASUAL|GRAPH_QUERY|RAG_STUDY\", \"reason\": \"short reason\"}.\n"
        "- CASUAL: greetings, thanks, personal/emotional remarks, general chitchat, meta-questions about the AI assistant or active model/workspace, or general coding/trivia that do not need uploaded documents.\n"
        "- GRAPH_QUERY: questions about syllabus/unit/entity coverage, missing practice questions, pending alignment, graph links, or listing PYQs/topics/entities by unit or relation.\n"
        "- RAG_STUDY: questions that require looking up facts, definitions, formulas, business/financial data, schedules, entities, or problems from the uploaded workspace documents."
    )
    user_obj = {
        "question": question,
        "sources_manifest": manifest_brief,
        "graph_stats": graph_stats or {},
        "recent_history": recent,
    }
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(user_obj)},
    ]

    if prov == "ollama":
        ollama_model = (model or "").strip() or os.getenv("ATLAS_CHAT_MODEL", "").strip() or "qwen3.5:4b"
        base_body = {
            "model": ollama_model,
            "stream": False,
            "format": "json",
            "think": False,
            "options": {"num_ctx": 8192},
            "messages": messages,
        }
        for include_think in (True, False):
            body = dict(base_body) if include_think else {k: v for k, v in base_body.items() if k != "think"}
            try:
                data = _post_json("http://127.0.0.1:11434/api/chat", body, timeout=15)
                content = (data.get("message") or {}).get("content", "")
                return _parse_intent_response(content, "ollama", question)
            except HTTPError as exc:
                err_body = ""
                if getattr(exc, "fp", None) is not None:
                    try:
                        err_body = (exc.read(2048) or b"").decode("utf-8", "replace")
                    except Exception:
                        err_body = ""
                if include_think and exc.code == 400 and "think" in err_body.lower():
                    continue
                return None
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                return None
        return None

    if not or_key or prov not in ("", "openrouter"):
        return None

    chosen_model = (
        (model or "").strip()
        or os.getenv("OPENROUTER_ROUTER_MODEL", "").strip()
        or os.getenv("OPENROUTER_CHAT_MODEL", "").strip()
        or "openrouter/free"
    )
    if chosen_model != "openrouter/free" and not chosen_model.endswith(":free"):
        allow_paid = os.getenv("FOLIO_ALLOW_PAID_MODELS", "").strip().lower() in ("1", "true", "yes", "on")
        if not allow_paid:
            chosen_model = "openrouter/free"

    base_body = {
        "model": chosen_model,
        "messages": messages,
        "temperature": 0,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + or_key,
    }
    for use_rf in (True, False):
        body = {**base_body, "response_format": {"type": "json_object"}} if use_rf else dict(base_body)
        try:
            data = _post_json(
                "https://openrouter.ai/api/v1/chat/completions",
                body,
                headers=headers,
                timeout=15,
            )
            content = data["choices"][0]["message"]["content"]
            return _parse_intent_response(content, "openrouter", question)
        except HTTPError as exc:
            err_body = ""
            if getattr(exc, "fp", None) is not None:
                try:
                    err_body = (exc.read(2048) or b"").decode("utf-8", "replace")
                except Exception:
                    err_body = ""
            if use_rf and exc.code == 400 and "response_format" in err_body.lower():
                continue
            return None
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            return None
    return None


def _is_ollama_reachable(timeout=0.08):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=timeout):
            return True
    except OSError:
        return False


def corpus_affinity_score(conn, workspace_id, question, approved_only=0):
    """Dynamic CPU gate measuring whether a query has semantic or lexical affinity to the workspace corpus."""
    q = (question or "").strip()
    if not conn or not workspace_id or not q:
        return {"max_cos": 0.0, "fts_hits": 0}
    scope = ("s.w=? and s.status='Ready' and (?=0 or s.approved=1) and "
             "s.id=(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready')")
    params = (workspace_id, int(bool(approved_only)))
    terms = list(dict.fromkeys(t for t in re.findall(r"\w+", q.casefold()) if t not in STOP and len(t)>2))[:12]
    if not terms:
        return {"max_cos": 0.0, "fts_hits": 0}
    match = " AND ".join('"' + term + '"' for term in terms)
    row = conn.execute("select 1 from idx join span p on p.id=idx.rowid join source s on s.id=p.s "
                       "where idx match ? and " + scope + " limit 1", (match, *params)).fetchone()
    if row:
        return {"max_cos": 0.0, "fts_hits": 1}
    q_vec = np.asarray(local_hash_embedding(q), dtype=np.float32)
    max_cos = 0.0
    for row in conn.execute("select p.vec from span p join source s on s.id=p.s where " + scope +
                            " and p.model=? and p.vec is not null order by p.id limit 400", (*params, LOCAL_EMBED_MODEL)):
        vector = decode_vector(row["vec"])
        if vector is not None and vector.shape == q_vec.shape:
            norm = float(np.linalg.norm(vector))
            if norm:
                max_cos = max(max_cos, float(np.dot(q_vec, vector) / norm))
    fts_hits = 0
    return {"max_cos": round(max_cos, 4), "fts_hits": fts_hits}


def classify_intent(
    question,
    sources_manifest=None,
    graph_stats=None,
    history=None,
    api_key=None,
    scope=None,
    enable_llm=None,
    provider=None,
    model=None,
    conn=None,
    workspace_id=None,
    approved_only=0,
):
    """3-way dynamic retrieval gate: CASUAL vs GRAPH_QUERY vs RAG_STUDY (re-evaluated on every turn)."""
    raw = (question or "").strip()
    is_pure, substantive = _split_greeting(raw)
    if is_pure:
        return {
            "intent": "CASUAL",
            "confidence": 0.99,
            "reason": "greeting",
            "method": "deterministic",
            "is_pure_greeting": True,
            "substantive_query": "",
        }

    q = substantive or raw
    q_cf = q.casefold()

    corpus_terms = _collect_corpus_terms(sources_manifest, graph_stats)
    q_tokens = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", q_cf))
    has_study_anchor = bool(_STUDY_ANCHOR_RE.search(q_cf))
    has_corpus_overlap = bool(q_tokens & corpus_terms)
    has_scope = bool(scope and any(scope.get(k) for k in ("node_id", "unit_number", "source_id", "span_id")))
    has_doc_or_q_ref = bool(_EXPLICIT_DOC_OR_Q_RE.search(q_cf) or _matches_source_reference(q_cf, sources_manifest))
    substantive_history = [m for m in (history or []) if m.get("intent") != "CASUAL" and m.get("mode") != "Greeting"]
    is_followup_study = bool(substantive_history and _FOLLOWUP_RE.search(q_cf))

    llm_env = os.getenv("FOLIO_USE_LLM_ROUTER", "auto").strip().lower()
    if enable_llm is not None:
        llm_enabled = bool(enable_llm)
        force_llm = llm_enabled
    elif llm_env in ("1", "true", "yes", "on"):
        llm_enabled = True
        force_llm = True
    elif llm_env in ("0", "false", "no", "off"):
        llm_enabled = False
        force_llm = False
    else:
        prov_norm = (provider or "").strip().lower()
        has_or_key = bool((api_key or "").strip() or os.getenv("OPENROUTER_API_KEY", "").strip())
        llm_enabled = (prov_norm == "ollama" and _is_ollama_reachable()) or (
            prov_norm in ("", "openrouter") and has_or_key
        )
        force_llm = False

    # Deterministic scope, explicit paper/question, and cited follow-up checks always
    # run BEFORE casual regexes (e.g. "lol, explain Q23 from my May 2026 paper") and LLM routing.
    if has_scope:
        return {
            "intent": "RAG_STUDY",
            "confidence": 0.96,
            "reason": "explicit_scope",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if has_doc_or_q_ref:
        return {
            "intent": "RAG_STUDY",
            "confidence": 0.95,
            "reason": "explicit_doc_or_question_ref",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if is_followup_study:
        return {
            "intent": "RAG_STUDY",
            "confidence": 0.85,
            "reason": "study_followup",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if force_llm:
        llm_res = _llm_classify_intent(
            q, sources_manifest, graph_stats, history, api_key, provider=provider, model=model
        )
        if llm_res is not None:
            return llm_res

    if _GRAPH_GAP_COVERAGE_RE.search(q_cf) or _GRAPH_UNIT_LIST_RE.search(q_cf):
        return {
            "intent": "GRAPH_QUERY",
            "confidence": 0.95,
            "reason": "graph_coverage_or_structure",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if _GRAPH_UNIT_INVENTORY_RE.search(q_cf) and not _SOLVE_OR_EXPLAIN_RE.search(q_cf):
        return {
            "intent": "GRAPH_QUERY",
            "confidence": 0.9,
            "reason": "graph_unit_inventory",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if has_study_anchor:
        return {
            "intent": "RAG_STUDY",
            "confidence": 0.92,
            "reason": "academic_study_or_corpus",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if _GENERAL_CODING_RE.search(q_cf):
        # Even if a workspace contains unrelated code files, a generic "hello world in python" stays CASUAL
        # unless the specific requested coding topic/symbol is actually present in the corpus.
        non_generic_tokens = {
            t for t in q_tokens
            if t not in {"write", "create", "build", "generate", "make", "give", "show", "print",
                         "code", "implement", "program", "script", "function", "class", "simple",
                         "basic", "short", "example", "in", "using", "with", "python", "java",
                         "javascript", "typescript", "rust", "golang", "bash", "html", "css", "sql",
                         "a", "an", "the", "me", "for", "to"}
        }
        if not (non_generic_tokens & corpus_terms):
            return {
                "intent": "CASUAL",
                "confidence": 0.92,
                "reason": "general_coding",
                "method": "deterministic",
                "is_pure_greeting": False,
                "substantive_query": q,
            }

    if _GENERAL_KNOWLEDGE_RE.search(q_cf) and not has_corpus_overlap:
        return {
            "intent": "CASUAL",
            "confidence": 0.9,
            "reason": "general_knowledge",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if has_corpus_overlap:
        return {
            "intent": "RAG_STUDY",
            "confidence": 0.9,
            "reason": "academic_study_or_corpus",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if _CHITCHAT_RE.search(q_cf):
        return {
            "intent": "CASUAL",
            "confidence": 0.95,
            "reason": "chitchat",
            "method": "deterministic",
            "is_pure_greeting": False,
            "substantive_query": q,
        }

    if llm_enabled:
        llm_res = _llm_classify_intent(
            q, sources_manifest, graph_stats, history, api_key, provider=provider, model=model
        )
        if llm_res is not None:
            return llm_res

    if conn is not None and workspace_id is not None:
        aff = corpus_affinity_score(conn, workspace_id, q, approved_only=approved_only)
        if aff["fts_hits"] > 0 or aff["max_cos"] >= 0.24:
            return {
                "intent": "RAG_STUDY",
                "confidence": min(0.95, max(0.75, aff["max_cos"] + 0.35)),
                "reason": "dynamic_gate_corpus_affinity",
                "method": "deterministic",
                "is_pure_greeting": False,
                "substantive_query": q,
            }

    return {
        "intent": "CASUAL",
        "confidence": 0.84,
        "reason": "dynamic_gate_no_corpus_affinity",
        "method": "deterministic",
        "is_pure_greeting": False,
        "substantive_query": q,
    }


def extract_query_filters(question, scope=None, explicit_filters=None):
    """Extract unit_number, doc_types, exam_year, and source constraints from query + scope."""
    q = question or ""
    out = {
        "unit_number": None,
        "doc_types": [],
        "exam_year": None,
        "source_id": None,
        "node_id": None,
        "topics": [],
    }
    if isinstance(explicit_filters, dict):
        if explicit_filters.get("unit_number") is not None:
            out["unit_number"] = int(explicit_filters["unit_number"])
        if explicit_filters.get("doc_type"):
            out["doc_types"].append(str(explicit_filters["doc_type"]))
        if explicit_filters.get("exam_year") is not None:
            out["exam_year"] = int(explicit_filters["exam_year"])
        if explicit_filters.get("source_id") is not None:
            out["source_id"] = int(explicit_filters["source_id"])
        if explicit_filters.get("topics"):
            out["topics"] = [str(t) for t in explicit_filters["topics"] if t]

    if isinstance(scope, dict):
        if scope.get("unit_number") is not None:
            try:
                out["unit_number"] = int(scope["unit_number"])
            except (TypeError, ValueError):
                pass
        if scope.get("source_id") is not None:
            try:
                out["source_id"] = int(scope["source_id"])
            except (TypeError, ValueError):
                pass
        if scope.get("node_id"):
            out["node_id"] = str(scope["node_id"])

    if out["unit_number"] is None:
        m = re.search(r"\b(?:unit|module)\s*[-:#]?\s*(\d+)\b", q, re.I)
        if m:
            out["unit_number"] = int(m.group(1))

    for dtype, pattern in DOC_TYPE_PATTERNS:
        if pattern.search(q) and dtype not in out["doc_types"]:
            out["doc_types"].append(dtype)

    if out["exam_year"] is None:
        ym = re.search(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", q)
        if ym:
            out["exam_year"] = int(ym.group(1))

    return out


def _parse_topics(raw):
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(t).strip() for t in parsed if str(t).strip()]
        except ValueError:
            pass
    return []


def _enrich_row(row):
    item = dict(row)
    item["topics"] = _parse_topics(item.pop("topics_json", None) or item.get("topics"))
    item.setdefault("doc_type", "")
    item.setdefault("course_name", "")
    item.setdefault("unit_number", None)
    item.setdefault("unit_title", "")
    item.setdefault("summary_tag", "")
    item.setdefault("page_num", None)
    if item["page_num"] is None and item.get("loc"):
        m = re.match(r"^(?:Page|Slide)\s+(\d+)\b", str(item["loc"]), re.I)
        if m:
            item["page_num"] = int(m.group(1))
    return item


def _identifier_neighbors(conn, scope_sql, scope_params, question, seeds):
    if not seeds:
        return []
    query_tokens = set(re.findall(r"[\w-]+", question.casefold()))
    neighbors = {}
    matched_seeds = []
    seen_identifiers = set()
    checked = 0
    fields = (
        "p.id, p.s, s.name, p.loc, p.body, "
        "coalesce(nullif(p.doc_type,''), coalesce(s.doc_type,'')) as doc_type, "
        "coalesce(nullif(p.course_name,''), coalesce(s.course_name,'')) as course_name, "
        "coalesce(p.unit_number, s.unit_number) as unit_number, "
        "coalesce(nullif(p.unit_title,''), coalesce(s.unit_title,'')) as unit_title, "
        "coalesce(p.topics_json, '[]') as topics_json, "
        "coalesce(nullif(p.summary_tag,''), coalesce(s.summary_tag,'')) as summary_tag, "
        "p.page_num"
    )
    for seed in seeds[:3]:
        mentions = conn.execute(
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
            matches = conn.execute(
                f"select distinct {fields} from span p join source s on s.id=p.s join link l on l.p=p.id "
                f"where {scope_sql} and p.s<>? and lower(l.b)=? and l.rel='mentions' order by p.id limit 9",
                (*scope_params, seed["s"], identifier.lower()),
            ).fetchall()
            if 0 < len(matches) <= 8:
                seed_hit = True
                for r in matches:
                    neighbors.setdefault(r["id"], _enrich_row(r))
            if checked >= 8:
                break
        if seed_hit:
            matched_seeds.append(seed)
        if checked >= 8:
            break
    if not neighbors:
        return []
    combined = {r["id"]: r for r in matched_seeds}
    combined.update(neighbors)
    return list(combined.values())


def _resolve_scope(conn, workspace_id, scope):
    resolved = {
        "unit_number": None,
        "source_id": None,
        "span_id": None,
        "node_id": None,
        "course_key": "",
        "topics": [],
    }
    if not isinstance(scope, dict):
        return resolved
    if scope.get("unit_number") is not None:
        try:
            resolved["unit_number"] = int(scope["unit_number"])
        except (TypeError, ValueError):
            pass
    if scope.get("source_id") is not None:
        try:
            resolved["source_id"] = int(scope["source_id"])
        except (TypeError, ValueError):
            pass
    if scope.get("span_id") is not None:
        try:
            resolved["span_id"] = int(scope["span_id"])
        except (TypeError, ValueError):
            pass

    node_id = scope.get("node_id")
    if node_id:
        resolved["node_id"] = str(node_id)
        has_kg = conn.execute(
            "select 1 from sqlite_master where type='table' and name='kg_node'"
        ).fetchone()
        if has_kg:
            kg_cols = {r[1] for r in conn.execute("pragma table_info(kg_node)")}
            sel = "unit_number, source_id, span_id, topics_json, node_type"
            if "course_key" in kg_cols:
                sel += ", course_key"
            node = conn.execute(
                f"select {sel} from kg_node where w=? and node_id=?",
                (workspace_id, str(node_id)),
            ).fetchone()
            if node:
                if resolved["unit_number"] is None and node["unit_number"] is not None:
                    resolved["unit_number"] = node["unit_number"]
                if resolved["source_id"] is None and node["source_id"] is not None:
                    resolved["source_id"] = node["source_id"]
                if resolved["span_id"] is None and node["span_id"] is not None:
                    resolved["span_id"] = node["span_id"]
                if "course_key" in kg_cols and node["course_key"]:
                    resolved["course_key"] = node["course_key"]
                resolved["topics"] = _parse_topics(node["topics_json"])
    return resolved


_SYNONYM_GROUPS = (
    ("big-o", "asymptotic", "worst-case", "upper bound", "o(n"),
    ("runtime", "time complexity", "execution time", "running time"),
    ("mutual exclusion", "mutex", "semaphore", "critical section"),
    ("deadlock", "circular wait", "coffman", "resource allocation"),
    ("thrashing", "page fault", "working set", "paging"),
    ("dynamic programming", "dp", "memoization", "optimal substructure", "tabulation"),
    ("binary search tree", "bst", "balanced tree", "avl"),
    ("breadth first", "bfs", "level order"),
    ("depth first", "dfs", "backtracking"),
    ("pyq", "past paper", "previous year", "question paper"),
    ("page replacement", "lru", "fifo", "belady"),
)


def _expand_query_synonyms(question, terms):
    """Return bounded synonym terms not already present in the raw query terms."""
    q_cf = (question or "").casefold()
    base = set(terms)
    expanded = []
    for group in _SYNONYM_GROUPS:
        if any(phrase in q_cf or phrase in base for phrase in group):
            for candidate in group:
                for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", candidate):
                    if tok not in STOP and tok not in base and tok not in expanded and len(tok) > 1:
                        expanded.append(tok)
                        if len(expanded) >= 12:
                            return expanded
    return expanded


def hybrid_retrieve(
    conn,
    workspace_id,
    question,
    approved_only=0,
    allowed_sources=None,
    filters=None,
    scope=None,
    limit=6,
    embed_fn=None,
    embed_model="",
    ranker=None,
    active_sources=None,
):
    """Hybrid Dense + BM25/FTS5 + Link + Metadata + Academic Graph-Augmented Retrieval with RRF."""
    base_scope = (
        "s.w=? and s.status='Ready' and "
        "s.id=(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready') "
        "and (?=0 or s.approved=1)"
    )
    resolved_scope = _resolve_scope(conn, workspace_id, scope)
    q_filters = extract_query_filters(question, scope=resolved_scope, explicit_filters=filters)

    effective_sources = list(allowed_sources) if allowed_sources is not None else None
    if resolved_scope["source_id"] is not None:
        sid = resolved_scope["source_id"]
        if effective_sources is None:
            effective_sources = [sid]
        else:
            effective_sources = [s for s in effective_sources if s == sid]

    scope_sql = base_scope
    scope_params = [workspace_id, int(bool(approved_only))]
    if effective_sources is not None:
        if not effective_sources:
            return {
                "refs": [],
                "graph_context": [],
                "graph_status": "empty",
                "graph_error": "",
                "applied_filters": q_filters,
                "signals": {},
            }
        marks = ",".join("?" for _ in effective_sources)
        scope_sql += f" and p.s in ({marks})"
        scope_params.extend(effective_sources)

    # Apply hard unit filter ONLY when user explicitly scoped chat to a unit_number
    hard_unit = resolved_scope["unit_number"]
    unit_sql = scope_sql
    unit_params = list(scope_params)
    if hard_unit is not None:
        unit_sql += " and coalesce(p.unit_number, s.unit_number)=?"
        unit_params.append(hard_unit)

    span_fields = (
        "p.id, p.s, s.name, p.loc, p.body, "
        "coalesce(nullif(p.doc_type,''), coalesce(s.doc_type,'')) as doc_type, "
        "coalesce(nullif(p.course_name,''), coalesce(s.course_name,'')) as course_name, "
        "coalesce(p.unit_number, s.unit_number) as unit_number, "
        "coalesce(nullif(p.unit_title,''), coalesce(s.unit_title,'')) as unit_title, "
        "coalesce(p.topics_json, '[]') as topics_json, "
        "coalesce(nullif(p.summary_tag,''), coalesce(s.summary_tag,'')) as summary_tag, "
        "p.page_num"
    )
    join_sql = " from span p join source s on s.id=p.s "

    terms = [x for x in re.findall(r"\w+(?:-\w+)*", (question or "").lower()) if x not in STOP][:40]
    lists = []

    def fts_query(words, op, where_sql, params):
        if not words:
            return []
        match = f" {op} ".join('"' + x.replace('"', "") + '"' for x in words)
        rows = conn.execute(
            f"select {span_fields}{join_sql}join idx on idx.rowid=p.id where idx match ? and {where_sql} "
            "order by bm25(idx,3,1) limit 24",
            (match, *params),
        ).fetchall()
        return [_enrich_row(r) for r in rows]

    if terms:
        if len(terms) >= 2:
            and_hits = fts_query(terms, "AND", unit_sql, unit_params)
            if and_hits:
                lists.append(("fts_and", and_hits))
        or_terms = [t for t in terms if len(t) > 1 or "-" in t] or terms
        or_hits = fts_query(or_terms, "OR", unit_sql, unit_params)
        if lists:
            seen_and = {r["id"] for r in lists[0][1]}
            merged = [*lists[0][1], *(r for r in or_hits if r["id"] not in seen_and)]
            lists.append(("fts_merged", merged[:24]))
        elif or_hits:
            lists.append(("fts_or", or_hits))
        syn_terms = _expand_query_synonyms(question, or_terms)
        if syn_terms:
            syn_hits = fts_query(syn_terms, "OR", unit_sql, unit_params)
            if syn_hits:
                lists.append(("fts_synonym", syn_hits))

    # Optional BM25Okapi over unit/source-filtered pool when scoped or unit-filtered
    if BM25Okapi is not None and (hard_unit is not None or resolved_scope["source_id"] is not None or q_filters["unit_number"] is not None):
        pool_sql = unit_sql
        pool_params = list(unit_params)
        if hard_unit is None and q_filters["unit_number"] is not None:
            pool_sql += " and coalesce(p.unit_number, s.unit_number)=?"
            pool_params.append(q_filters["unit_number"])
        pool_rows = [
            _enrich_row(r)
            for r in conn.execute(f"select {span_fields}{join_sql}where {pool_sql} limit 160", pool_params).fetchall()
        ]
        if pool_rows:
            if terms:
                corpus_toks = [
                    re.findall(r"\w+(?:-\w+)*", (r["name"] + " " + r["loc"] + " " + r["body"]).lower())
                    for r in pool_rows
                ]
                bm25 = BM25Okapi(corpus_toks)
                bm25_scores = bm25.get_scores(terms)
                ranked_bm25 = [
                    row
                    for score, row in sorted(zip(bm25_scores, pool_rows), key=lambda p: p[0], reverse=True)
                    if score > 0
                ][:18]
                if ranked_bm25:
                    lists.append(("bm25_pool", ranked_bm25))
            if not lists and (hard_unit is not None or resolved_scope["source_id"] is not None):
                lists.append(("scoped_pool", pool_rows[:12]))

    # If a specific span_id is scoped (e.g., clicking a specific question or PPT slide node), include it!
    if resolved_scope["span_id"] is not None:
        srow = conn.execute(
            f"select {span_fields}{join_sql}where p.id=? and {scope_sql}",
            (resolved_scope["span_id"], *scope_params),
        ).fetchone()
        if srow:
            lists.append(("scoped_span", [_enrich_row(srow)]))

    # Existing link-graph expansion + identifier neighbors (preserves 100% legacy retrieval tests)
    words = re.findall(r"[\w-]+", (question or "").lower())[:40]
    endpoint_terms = sorted({
        " ".join(words[start:end])
        for start in range(len(words))
        for end in range(start + 1, min(start + 6, len(words)) + 1)
        if words[end - 1] not in STOP and (end - start > 1 or len(words[start]) > 1)
    })
    if endpoint_terms:
        marks = ",".join("?" for _ in endpoint_terms)
        match = f"(lower(l.a) in ({marks}) or lower(l.b) in ({marks}))"
        pairs = conn.execute(
            f"select distinct l.a,l.b{join_sql}join link l on l.p=p.id where {unit_sql} "
            f"and l.rel<>'mentions' and {match} limit 20",
            (*unit_params, *endpoint_terms, *endpoint_terms),
        ).fetchall()
        use_mentions_bridge = False
        if not pairs:
            code_terms = [t for t in endpoint_terms if re.search(r"\d", t) or "-" in t]
            if code_terms:
                c_marks = ",".join("?" for _ in code_terms)
                pairs = conn.execute(
                    f"select distinct l.a,l.b{join_sql}join link l on l.p=p.id where {unit_sql} "
                    f"and l.rel='mentions' and lower(l.b) in ({c_marks}) limit 10",
                    (*unit_params, *code_terms),
                ).fetchall()
                use_mentions_bridge = bool(pairs)
        neighbors = sorted({v.casefold() for pair in pairs for v in pair if v})
        if neighbors:
            n_marks = ",".join("?" for _ in neighbors)
            n_match = f"(lower(l.a) in ({n_marks}) or lower(l.b) in ({n_marks}))"
            rel_filter = "l.rel='mentions'" if use_mentions_bridge else "l.rel<>'mentions'"
            expanded = conn.execute(
                f"select {span_fields}, count(*) as link_hits, "
                "min(case when l.rel like 'Reviewed:%' then 0 when l.rel='mentions' then 3 "
                "when l.rel like 'Suggested:%' then 2 else 1 end) as tier "
                f"{join_sql}join link l on l.p=p.id where {unit_sql} "
                f"and {rel_filter} and {n_match} group by p.id "
                "order by tier asc, link_hits desc, p.id asc limit 24",
                (*unit_params, *neighbors, *neighbors),
            ).fetchall()
            term_set = set(terms)
            ranked_expanded = sorted(
                [_enrich_row(r) for r in expanded],
                key=lambda r: (
                    r["tier"],
                    -r["link_hits"],
                    -sum(1 for t in term_set if t in (r["body"] or "").casefold() or t in (r["name"] or "").casefold()),
                    r["name"].casefold(),
                    r["id"],
                ),
            )
            if ranked_expanded:
                lists.append(("link_graph", ranked_expanded))

    lexical_top = lists[0][1] if lists else []
    if lexical_top:
        id_neighbors = _identifier_neighbors(conn, unit_sql, unit_params, question or "", lexical_top[:3])
        if id_neighbors:
            lists.append(("identifier_bridge", id_neighbors))

    # Dense vector retrieval (explicit embed_model/embed_fn OR stored local-hash-256 / OpenRouter / Ollama)
    dense_hits = _dense_candidates(
        conn,
        unit_sql,
        unit_params,
        span_fields,
        join_sql,
        question,
        embed_fn=embed_fn,
        embed_model=embed_model,
    )
    if dense_hits:
        lists.append(("dense", dense_hits))

    # Question-index retrieval (maps segmented PYQs / Practice Questions back to spans)
    q_hits = _question_index_candidates(
        conn,
        workspace_id,
        int(bool(approved_only)),
        effective_sources,
        hard_unit if hard_unit is not None else q_filters["unit_number"],
        q_filters["doc_types"],
        q_filters["exam_year"],
        question,
        span_fields,
        join_sql,
        scope_sql,
        scope_params,
    )
    if q_hits:
        lists.append(("question_index", q_hits))

    # Academic Graph Context Augmentation (e.g., PYQ -> connected Unit PPT & Practice Questions)
    graph_context = []
    seed_unit = hard_unit if hard_unit is not None else q_filters["unit_number"]
    seed_source_ids = []
    seed_topics = list(resolved_scope["topics"])
    has_academic_seed = seed_unit is not None or bool(q_filters["doc_types"])
    for _, batch in lists[:3]:
        for row in batch[:4]:
            if row.get("doc_type") in ("course_handout", "unit_ppt", "practice_question", "pyq"):
                has_academic_seed = True
            if row["s"] not in seed_source_ids:
                seed_source_ids.append(row["s"])
            if seed_unit is None and row.get("unit_number") is not None:
                seed_unit = row["unit_number"]
            for t in (row.get("topics") or []):
                if t not in seed_topics:
                    seed_topics.append(t)

    graph_status = "empty"
    graph_error = ""
    if seed_unit is not None or seed_topics or seed_source_ids or resolved_scope.get("node_id") or (question or "").strip():
        try:
            import graph_engine

            raw_graph_ctx = graph_engine.get_graph_context_for_rag(
                conn,
                workspace_id,
                unit_number=seed_unit,
                topics=seed_topics[:8] or None,
                source_ids=seed_source_ids[:4] or None,
                approved_only=int(bool(approved_only)),
                limit=6,
                query_text=question,
                course_key=resolved_scope.get("course_key") or None,
                target_node_id=resolved_scope.get("node_id"),
            ) or []
            graph_context = [
                item
                for item in raw_graph_ctx
                if isinstance(item, dict)
                and (effective_sources is None or item.get("s") in effective_sources)
                and item.get("relation") not in ("mentions", "pending_syllabus")
            ]
            graph_status = "ok" if graph_context else "empty"
        except Exception as exc:
            graph_context = []
            graph_status = "fallback_error"
            graph_error = f"{type(exc).__name__}: {exc}"

    has_typed_path = any(bool(item.get("path_steps")) for item in graph_context)
    if graph_context and (has_academic_seed or resolved_scope.get("node_id") or has_typed_path):
        g_span_ids = []
        for item in graph_context:
            if not isinstance(item, dict):
                continue
            sid = item.get("span_id") if item.get("span_id") is not None else item.get("id")
            if sid is not None:
                try:
                    g_span_ids.append(int(sid))
                except (TypeError, ValueError):
                    pass
        if g_span_ids:
            marks = ",".join("?" for _ in g_span_ids)
            g_rows = conn.execute(
                f"select {span_fields}{join_sql}where p.id in ({marks}) and {scope_sql}",
                (*g_span_ids, *scope_params),
            ).fetchall()
            g_by_id = {r["id"]: _enrich_row(r) for r in g_rows}
            ordered_g = [g_by_id[sid] for sid in g_span_ids if sid in g_by_id]
            if ordered_g:
                lists.append(("academic_graph", ordered_g))

    # Reciprocal Rank Fusion + Metadata & Active-Source Boosts
    scores, rows = {}, {}
    signals_by_id = {}
    graph_meta_by_id = {}
    for item in graph_context:
        gid = item.get("span_id") if item.get("span_id") is not None else item.get("id")
        if gid is not None:
            graph_meta_by_id[gid] = item
    active_set = set(active_sources or [])
    target_unit = hard_unit if hard_unit is not None else q_filters["unit_number"]
    target_dtypes = set(q_filters["doc_types"])

    for signal_name, batch in lists:
        weight = 1.0
        if signal_name == "scoped_span":
            weight = 1.4
        elif signal_name == "academic_graph":
            weight = 0.85
        elif signal_name == "fts_synonym":
            weight = 0.72
        for rank, row in enumerate(batch):
            rid = row["id"]
            signals_by_id.setdefault(rid, []).append(signal_name)
            rows[rid] = row
            scores[rid] = scores.get(rid, 0.0) + weight / (61.0 + rank)

    for rid, row in rows.items():
        if target_unit is not None and row.get("unit_number") == target_unit:
            scores[rid] += 0.015
        if target_dtypes and row.get("doc_type") in target_dtypes:
            scores[rid] += 0.01
        if active_set and row.get("name") in active_set:
            scores[rid] += 0.006

    for rid, row in rows.items():
        row["retrieved_by"] = signals_by_id[rid]
        gmeta = graph_meta_by_id.get(rid) or {}
        row["graph_reason"] = gmeta.get("graph_reason", "")
        if gmeta.get("path_steps"):
            row["path_steps"] = list(gmeta["path_steps"])
        row["is_inferred"] = bool(gmeta.get("is_inferred"))

    ordered = [rows[i] for i in sorted(scores, key=lambda idx: (-scores[idx], idx))[:20]]
    if ranker is not None and ordered:
        try:
            values = [float(score) for score in ranker.predict([(question, r["body"]) for r in ordered])]
            if len(values) == len(ordered) and all(math.isfinite(s) for s in values):
                ordered = [r for _, r in sorted(zip(values, ordered), key=lambda pair: pair[0], reverse=True)]
        except Exception:
            pass

    # Cap per-source dominance (max 2 per source in pass 1), unless single-source scope is set
    per_source_cap = limit if resolved_scope["source_id"] is not None else 2
    picked, per_source, overflow = [], {}, []
    for item in ordered:
        sid = item["s"]
        if per_source.get(sid, 0) < per_source_cap:
            picked.append(item)
            per_source[sid] = per_source.get(sid, 0) + 1
            if len(picked) >= limit:
                break
        else:
            overflow.append(item)
    if len(picked) < limit:
        for item in overflow:
            picked.append(item)
            if len(picked) >= limit:
                break

    return {
        "refs": picked[:limit],
        "graph_context": graph_context,
        "graph_status": graph_status,
        "graph_error": graph_error,
        "applied_filters": q_filters,
        "signals": {name: len(batch) for name, batch in lists},
    }


def _dense_candidates(conn, where_sql, params, span_fields, join_sql, question, embed_fn=None, embed_model=""):
    if embed_model and embed_fn is not None:
        try:
            q_raw = np.asarray(embed_fn(question), dtype=np.float32)
            q_norm = float(np.linalg.norm(q_raw))
            if q_raw.ndim != 1 or not math.isfinite(q_norm) or q_norm == 0.0:
                return []
            q_vec = q_raw / q_norm
        except Exception:
            return []
        target_model = embed_model
        min_score = 0.0
    else:
        q_list, target_model = compute_embedding(question)
        q_raw = np.asarray(q_list, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_raw))
        if q_raw.ndim != 1 or not math.isfinite(q_norm) or q_norm == 0.0:
            return []
        q_vec = q_raw / q_norm
        min_score = 0.34 if target_model == LOCAL_EMBED_MODEL else 0.25

    vector_sql = f"{join_sql}where {where_sql} and p.vec is not null and p.model=?"
    if target_model != LOCAL_EMBED_MODEL and not conn.execute(
        "select 1" + vector_sql + " limit 1", (*params, target_model)
    ).fetchone():
        target_model = LOCAL_EMBED_MODEL
        q_vec = np.asarray(local_hash_embedding(question), dtype=np.float32)
        min_score = 0.34

    q_compact = set(re.findall(r"[a-z0-9]{3,}", (question or "").casefold()))

    def scored_rows():
        cursor = conn.execute(f"select {span_fields}, p.vec" + vector_sql + " order by p.id", (*params, target_model))
        for row in cursor:
            vec = decode_vector(row["vec"])
            if vec is None or vec.shape != q_vec.shape:
                continue
            norm = float(np.linalg.norm(vec))
            if not math.isfinite(norm) or norm == 0.0:
                continue
            score = float((vec / norm) @ q_vec)
            if score <= min_score:
                continue
            if min_score >= 0.34 and q_compact:
                body_cf = (row["name"] + " " + row["body"]).casefold()
                if not any(tok[:4] in body_cf for tok in q_compact):
                    continue
            yield score, _enrich_row(row)

    return [row for _, row in nlargest(24, scored_rows(), key=lambda item: item[0])]


def _question_index_candidates(
    conn,
    workspace_id,
    approved_only,
    allowed_sources,
    unit_number,
    doc_types,
    exam_year,
    question,
    span_fields,
    join_sql,
    scope_sql,
    scope_params,
):
    has_q_table = conn.execute(
        "select 1 from sqlite_master where type='table' and name='question_index'"
    ).fetchone()
    if not has_q_table:
        return []

    sql = (
        "select q.span_id, q.s, q.text, q.unit_number, q.doc_type, q.exam_year, q.topics_json, q.vec, q.model "
        "from question_index q join source s on s.id=q.s "
        "where q.w=? and s.status='Ready' and "
        "s.id=(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready') "
        "and (?=0 or s.approved=1) and q.span_id is not null"
    )
    params = [workspace_id, approved_only]
    if allowed_sources is not None:
        if not allowed_sources:
            return []
        marks = ",".join("?" for _ in allowed_sources)
        sql += f" and q.s in ({marks})"
        params.extend(allowed_sources)
    if unit_number is not None:
        sql += " and q.unit_number=?"
        params.append(unit_number)
    if exam_year is not None:
        sql += " and q.exam_year=?"
        params.append(exam_year)

    q_rows = conn.execute(sql + " order by q.span_id", params)

    q_terms = [t for t in re.findall(r"[a-z0-9]+", (question or "").casefold()) if t not in STOP]
    q_vec = np.asarray(local_hash_embedding(question), dtype=np.float32)
    dtype_set = set(doc_types or [])
    def score_question(qr):
        text_cf = (qr["text"] or "").casefold()
        lex_hits = sum(1 for t in q_terms if t in text_cf)
        sim = 0.0
        if qr["vec"] and qr["model"] == LOCAL_EMBED_MODEL:
            vec = decode_vector(qr["vec"])
            if vec is not None and vec.shape == q_vec.shape:
                norm = float(np.linalg.norm(vec))
                if norm > 0:
                    sim = float((vec / norm) @ q_vec)
        meta_match = (unit_number is not None and qr["unit_number"] == unit_number) or (
            dtype_set and qr["doc_type"] in dtype_set
        )
        if lex_hits == 0 and sim < 0.34 and not meta_match:
            return None
        score = lex_hits * 0.4 + max(sim, 0.0)
        if qr["doc_type"] in dtype_set:
            score += 0.35
        if unit_number is not None and qr["unit_number"] == unit_number:
            score += 0.25
        return score

    def ranked_spans():
        for sid, questions in groupby(q_rows, key=lambda row: row["span_id"]):
            best = max((s for qr in questions if (s := score_question(qr)) is not None), default=None)
            if best is not None:
                yield best, sid

    top_span_ids = [sid for _, sid in nlargest(12, ranked_spans(), key=lambda item: item[0])]
    if not top_span_ids:
        return []

    marks = ",".join("?" for _ in top_span_ids)
    span_rows = conn.execute(
        f"select {span_fields}{join_sql}where p.id in ({marks}) and {scope_sql}",
        (*top_span_ids, *scope_params),
    ).fetchall()
    by_id = {r["id"]: _enrich_row(r) for r in span_rows}
    return [by_id[sid] for sid in top_span_ids if sid in by_id]
