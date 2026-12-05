"""Retrieval planning, section streaming, and span enrichment extracted from app.py."""
import json
import re
from pathlib import Path

from db_schema import FIELDS, JOIN, SCOPE
import rag_engine


def _infer_page_num(loc):
    if not loc:
        return None
    m = re.match(r"^(?:Page|Slide)\s+(\d+)\b", str(loc), re.I)
    return int(m.group(1)) if m else None


def enrich_span_row(row):
    item = dict(row)
    raw_topics = item.pop("topics_json", None) or item.get("topics") or []
    if isinstance(raw_topics, str):
        try:
            raw_topics = json.loads(raw_topics)
        except ValueError:
            raw_topics = []
    item["topics"] = raw_topics if isinstance(raw_topics, list) else []
    item.setdefault("doc_type", "")
    item.setdefault("course_name", "")
    item.setdefault("unit_number", None)
    item.setdefault("unit_title", "")
    item.setdefault("summary_tag", "")
    if item.get("page_num") is None:
        item["page_num"] = _infer_page_num(item.get("loc"))
    return item


def searchable_sources(c, w, policy):
    rows = c.execute(
        "select s.id,s.name,coalesce(s.role,'') role,s.year,coalesce(s.coverage,'{}') coverage,s.warnings,"
        "coalesce(s.doc_type,'') doc_type,coalesce(s.course_name,'') course_name,"
        "s.unit_number,coalesce(s.unit_title,'') unit_title,coalesce(s.summary_tag,'') summary_tag,"
        "coalesce(s.topics_json,'[]') topics_json "
        "from source s where " + SCOPE + " order by s.name",
        (w, policy),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            cov = json.loads(item["coverage"] or "{}")
            item["coverage"] = cov if isinstance(cov, dict) else {}
        except ValueError:
            item["coverage"] = {}
        try:
            warn = json.loads(item["warnings"] or "[]")
            item["warnings"] = warn if isinstance(warn, list) else []
        except ValueError:
            item["warnings"] = []
        try:
            tlist = json.loads(item.pop("topics_json", "[]") or "[]")
            item["topics"] = tlist if isinstance(tlist, list) else []
        except ValueError:
            item["topics"] = []
        result.append(item)
    return result


def extract_query_targets(q, sources, role_keywords, active_sources=None):
    years = sorted({int(y) for y in re.findall(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", q)})
    section_markers = [
        " ".join(m.lower().split())
        for m in re.findall(r"\b(?:part|section|appendix)\s+[a-z0-9]+\b", q, re.I)
    ]
    unit_markers = [
        " ".join(m.lower().split())
        for m in re.findall(r"\b(?:lecture|tutorial|week|unit|module|chapter|assignment|lab)\s+\d+\b", q, re.I)
    ]
    q_cf = q.casefold()
    role_hints = [
        role
        for role, kws in role_keywords
        if any(re.search(r"\b" + re.escape(kw) + r"\b", q_cf) for kw in kws)
    ]
    enumeration_intent = bool(section_markers) or bool(
        re.search(
            r"\b(list|enumerate|all\s+the|every|what\s+are\s+the|questions\s+(?:in|on|from)|outline|contents|topics\s+in)\b",
            q_cf,
        )
    )
    ambiguous_superlative = bool(
        re.search(r"\b(hardest|easiest|toughest|most\s+difficult|most\s+important|best|worst|simplest|trickiest)\b", q_cf)
    )
    doc_target_intent = bool(
        role_hints
        or section_markers
        or unit_markers
        or re.search(r"\b(paper|exam|test|midterm|final|question|questions|part|section|document|file|notes|slides)\b", q_cf)
    )

    year_sources = [s for s in sources if s["year"] in years or any(str(y) in s["name"] for y in years)] if years else []
    role_sources = [
        s for s in sources
        if s["role"] in role_hints or any(r in s["name"].casefold() for r in role_hints)
    ] if role_hints else []

    name_sources = []
    for s in sources:
        stem = Path(s["name"]).stem.casefold()
        stem_tokens = [t for t in re.findall(r"[a-z0-9]+", stem) if len(t) >= 3 and t not in rag_engine.STOP]
        if stem and len(stem) >= 4 and stem in q_cf:
            name_sources.append(s)
        elif unit_markers:
            for um in unit_markers:
                parts = um.split()
                if len(parts) == 2 and parts[0] in stem_tokens and re.search(rf"(?<!\d)0*{re.escape(parts[1])}(?!\d)", stem):
                    name_sources.append(s)
                    break

    return {
        "years": years,
        "section_markers": section_markers,
        "unit_markers": unit_markers,
        "role_hints": role_hints,
        "enumeration_intent": enumeration_intent,
        "ambiguous_superlative": ambiguous_superlative,
        "doc_target_intent": doc_target_intent,
        "year_sources": year_sources,
        "role_sources": role_sources,
        "name_sources": name_sources,
        "active_sources": active_sources or [],
    }


def _sibling_boundary_regex(marker):
    parts = marker.split()
    if len(parts) != 2:
        return None
    kind, label = parts
    if kind == "part" and len(label) == 1 and label.isalpha():
        sibling_pattern = rf"(?!{re.escape(label)}\b)[a-z]"
    else:
        sibling_pattern = rf"(?!{re.escape(label)}\b)[a-z0-9]+"
    return re.compile(
        rf"(?im)^\s*(?:#{{1,6}}\s*)?(?:[-*•]\s*)?{re.escape(kind)}\s+{sibling_pattern}(?:\s*[:.\-–—(\[]|\s*$)"
    )


def _marker_heading_regex(marker):
    words = marker.split()
    pattern = r"\s+".join(re.escape(w) for w in words)
    return re.compile(rf"(?im)^\s*(?:#{{1,6}}\s*)?(?:[-*•]\s*)?{pattern}(?:\s*[:.\-–—(\[]|\s*$)")


def stream_marker_spans_for_source(c, sid, marker, remaining_limit):
    heading_re = _marker_heading_regex(marker)
    phrase_re = re.compile(r"\b" + r"\s+".join(re.escape(w) for w in marker.split()) + r"\b", re.I)
    sibling_re = _sibling_boundary_regex(marker)
    matched = []
    fallback_row_id = None
    fallback_offset = 0

    cur = c.execute(f"select {FIELDS}{JOIN}where p.s=? order by p.id", (sid,))
    in_section = False
    try:
        for row in cur:
            span = enrich_span_row(row)
            if not in_section:
                start_offset = None
                if phrase_re.search(span["loc"]):
                    start_offset = 0
                else:
                    m_head = heading_re.search(span["body"])
                    if m_head:
                        start_offset = m_head.end()
                if start_offset is not None:
                    in_section = True
                    matched.append(span)
                    if len(matched) >= remaining_limit:
                        break
                    tail = span["body"][start_offset:]
                    if sibling_re and sibling_re.search(tail):
                        break
                elif fallback_row_id is None:
                    m_phrase = phrase_re.search(span["body"])
                    if m_phrase:
                        fallback_row_id = span["id"]
                        fallback_offset = m_phrase.end()
            else:
                if phrase_re.search(span["loc"]):
                    matched.append(span)
                    if len(matched) >= remaining_limit:
                        break
                    continue
                if sibling_re:
                    sib = sibling_re.search(span["body"])
                    if sib:
                        prefix_lines = [
                            ln for ln in span["body"][: sib.start()].splitlines()
                            if ln.strip() and not re.match(r"^\s*(?:page\s+\d+|confidential|\d+)\s*$", ln, re.I)
                        ]
                        if prefix_lines:
                            matched.append(span)
                        break
                matched.append(span)
                if len(matched) >= remaining_limit:
                    break
    finally:
        cur.close()

    if not in_section and fallback_row_id is not None and remaining_limit > 0:
        cur2 = c.execute(
            f"select {FIELDS}{JOIN}where p.s=? and p.id>=? order by p.id",
            (sid, fallback_row_id),
        )
        first = True
        try:
            for row in cur2:
                span = enrich_span_row(row)
                if first:
                    first = False
                    matched.append(span)
                    if len(matched) >= remaining_limit:
                        break
                    tail = span["body"][fallback_offset:]
                    if sibling_re and sibling_re.search(tail):
                        break
                else:
                    if phrase_re.search(span["loc"]):
                        matched.append(span)
                        if len(matched) >= remaining_limit:
                            break
                        continue
                    if sibling_re:
                        sib = sibling_re.search(span["body"])
                        if sib:
                            prefix_lines = [
                                ln for ln in span["body"][: sib.start()].splitlines()
                                if ln.strip() and not re.match(r"^\s*(?:page\s+\d+|confidential|\d+)\s*$", ln, re.I)
                            ]
                            if prefix_lines:
                                matched.append(span)
                            break
                    matched.append(span)
                    if len(matched) >= remaining_limit:
                        break
        finally:
            cur2.close()
    return matched


def extract_section_spans(c, source_ids, section_markers, limit=18):
    if not source_ids or limit <= 0:
        return []
    marks = ",".join("?" for _ in source_ids)
    ordered_sids = [
        r[0]
        for r in c.execute(
            f"select id from source where id in ({marks}) order by name, id",
            source_ids,
        ).fetchall()
    ]
    if not section_markers:
        cur = c.execute(
            f"select {FIELDS}{JOIN}where p.s in ({marks}) order by s.name, p.id limit ?",
            (*source_ids, limit),
        )
        try:
            return [enrich_span_row(r) for r in cur]
        finally:
            cur.close()

    selected = []
    seen_ids = set()
    for sid in ordered_sids:
        matched_for_source = []
        for marker in section_markers:
            if len(matched_for_source) >= limit:
                break
            chunk = stream_marker_spans_for_source(c, sid, marker, limit - len(matched_for_source))
            matched_for_source.extend(chunk)
        for r in matched_for_source:
            if r["id"] not in seen_ids:
                selected.append(r)
                seen_ids.add(r["id"])
                if len(selected) >= limit:
                    return selected[:limit]
    return selected[:limit]


def query_has_span_text(c, w, policy, needle):
    return (
        c.execute(
            "select 1" + JOIN + "where " + SCOPE + " and instr(lower(p.body),?)>0 limit 1",
            (w, policy, needle.casefold()),
        ).fetchone()
        is not None
    )


def plan_search(
    c,
    w,
    policy,
    q,
    role_keywords,
    active_sources=None,
    scope=None,
    prior_cited_ids=None,
    embed_fn=None,
    embed_model="",
    ranker=None,
):
    sources = searchable_sources(c, w, policy)
    targets = extract_query_targets(q, sources, role_keywords, active_sources=active_sources)
    years = targets["years"]

    if years and not targets["year_sources"] and not scope:
        any_year_in_text = any(query_has_span_text(c, w, policy, str(y)) for y in years)
        if targets["doc_target_intent"] or not any_year_in_text:
            return {
                "refs": [],
                "reason": f"missing_source_{years[0]}",
                "missing_years": years,
                "sources": sources,
                "ambiguous_superlative": targets["ambiguous_superlative"],
                "enumeration": False,
                "graph_context": [],
                "graph_status": "empty",
                "graph_error": "",
            }

    allowed_sources = None
    if targets["year_sources"]:
        candidates = targets["year_sources"]
        if targets["role_sources"]:
            inter = [s for s in candidates if s in targets["role_sources"]]
            if inter:
                candidates = inter
        if targets["name_sources"]:
            inter = [s for s in candidates if s in targets["name_sources"]]
            if inter:
                candidates = inter
        allowed_sources = [s["id"] for s in candidates]

    if targets["enumeration_intent"] and targets["section_markers"] and not scope:
        enum_sources = allowed_sources
        if enum_sources is None and targets["name_sources"]:
            enum_sources = [s["id"] for s in targets["name_sources"]]
        if enum_sources is None and targets["role_sources"]:
            enum_sources = [s["id"] for s in targets["role_sources"]]
        if enum_sources is None and targets["active_sources"]:
            active_matches = [s for s in sources if s["name"] in targets["active_sources"]]
            if active_matches:
                enum_sources = [s["id"] for s in active_matches]
        if enum_sources is None:
            exam_sources = [s["id"] for s in sources if s["role"] == "exam"]
            enum_sources = exam_sources or [s["id"] for s in sources]
        if enum_sources:
            section_spans = extract_section_spans(c, enum_sources, targets["section_markers"], limit=18)
            if section_spans:
                return {
                    "refs": section_spans,
                    "reason": "",
                    "missing_years": [],
                    "sources": sources,
                    "ambiguous_superlative": targets["ambiguous_superlative"],
                    "enumeration": True,
                    "graph_context": [],
                    "graph_status": "empty",
                    "graph_error": "",
                }
            if targets["year_sources"]:
                has_year_exam = any(
                    s["role"] == "exam" or any(str(y) in s["name"] for y in years)
                    for s in targets["year_sources"]
                )
                return {
                    "refs": [],
                    "reason": "missing_section" if has_year_exam else f"missing_source_{years[0]}",
                    "missing_years": [] if has_year_exam else years,
                    "missing_sections": targets["section_markers"],
                    "sources": sources,
                    "ambiguous_superlative": targets["ambiguous_superlative"],
                    "enumeration": True,
                    "graph_context": [],
                    "graph_status": "empty",
                    "graph_error": "",
                }

    res = rag_engine.hybrid_retrieve(
        c,
        w,
        q,
        approved_only=policy,
        allowed_sources=allowed_sources,
        scope=scope,
        limit=6,
        embed_fn=embed_fn,
        embed_model=embed_model,
        ranker=ranker,
        active_sources=active_sources,
    )
    refs = list(res.get("refs") or [])
    if prior_cited_ids:
        seen_ref_ids = {r["id"] for r in refs if "id" in r}
        missing_cited = [int(pid) for pid in prior_cited_ids if int(pid) not in seen_ref_ids]
        if missing_cited:
            marks = ",".join("?" for _ in missing_cited)
            cited_rows = [
                enrich_span_row(r)
                for r in c.execute(
                    f"select {FIELDS}{JOIN}where p.id in ({marks}) and {SCOPE}",
                    (*missing_cited, w, policy),
                ).fetchall()
            ]
            by_pid = {r["id"]: r for r in cited_rows}
            prioritized = [by_pid[pid] for pid in missing_cited if pid in by_pid]
            refs = (prioritized + refs)[:6]
    return {
        "refs": refs,
        "reason": "",
        "missing_years": [],
        "sources": sources,
        "ambiguous_superlative": targets["ambiguous_superlative"],
        "enumeration": False,
        "graph_context": res.get("graph_context") or [],
        "graph_status": res.get("graph_status") or "empty",
        "graph_error": res.get("graph_error") or "",
    }
