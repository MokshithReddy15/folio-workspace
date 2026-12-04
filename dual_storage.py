"""Dual Markdown (YAML frontmatter + Obsidian wikilinks) and JSON structured storage."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

import yaml


def slugify_source_name(source_name):
    """Produce a filesystem-safe lowercase slug from a source name or relative subpath."""
    raw = str(source_name or "source").replace("\\", "/").strip()
    if "." in raw.rsplit("/", 1)[-1]:
        raw = raw.rsplit(".", 1)[0]
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
    return (slug[:80] or "source")


def workspace_dir(base_dir, workspace_id):
    """Return `<base_dir>/processed/w_<workspace_id>` Path."""
    return Path(base_dir) / "processed" / f"w_{int(workspace_id)}"


def _unit_wikilink(unit_number, unit_title=""):
    if unit_number is None:
        return ""
    title = str(unit_title or "").strip()
    if title:
        return f"[[Unit {int(unit_number)} - {title}]]"
    return f"[[Unit {int(unit_number)}]]"


def _render_yaml_frontmatter(meta):
    dumped = yaml.safe_dump(
        meta,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).strip()
    return f"---\n{dumped}\n---"


def _render_markdown(source_id, workspace_id, source_name, enriched_doc, parsed_doc):
    doc_type = str(enriched_doc.get("doc_type") or "general")
    course_name = str(enriched_doc.get("course_name") or "").strip()
    exam_year = enriched_doc.get("exam_year")
    unit_number = enriched_doc.get("unit_number")
    unit_title = str(enriched_doc.get("unit_title") or "").strip()
    topics = list(enriched_doc.get("topics") or [])
    summary_tag = str(enriched_doc.get("summary_tag") or "").strip()
    syllabus_units = list(enriched_doc.get("syllabus_units") or [])
    chunks = list(enriched_doc.get("chunks") or [])
    questions = list(enriched_doc.get("questions") or [])
    entities = list(enriched_doc.get("entities") or [])
    relationships = list(enriched_doc.get("relationships") or [])

    parser_used = str((parsed_doc or {}).get("parser_used") or enriched_doc.get("parser_used") or "unknown")
    tagger_mode = str(enriched_doc.get("tagger_mode") or "local-heuristic")
    tagger_model = enriched_doc.get("tagger_model")

    frontmatter = {
        "schema_version": 1,
        "workspace_id": int(workspace_id),
        "source_id": int(source_id),
        "source_name": str(source_name),
        "doc_type": doc_type,
        "course_name": course_name,
        "exam_year": exam_year,
        "unit_number": unit_number,
        "unit_title": unit_title,
        "topics": topics,
        "summary_tag": summary_tag,
        "parser_used": parser_used,
        "tagger_mode": tagger_mode,
        "tagger_model": tagger_model,
    }

    lines = [_render_yaml_frontmatter(frontmatter), "", f"# {source_name}", ""]

    # Collect unique unit wikilinks referenced anywhere in the document.
    unit_links = []
    seen_units = set()
    for unum, utitle in (
        [(unit_number, unit_title)]
        + [(su.get("unit_number"), su.get("unit_title")) for su in syllabus_units]
        + [(c.get("unit_number"), c.get("unit_title")) for c in chunks]
        + [(q.get("unit_number"), q.get("unit_title")) for q in questions]
    ):
        if unum is not None and unum not in seen_units:
            seen_units.add(unum)
            unit_links.append(_unit_wikilink(unum, utitle))

    meta_bullets = [f"- **Type:** `{doc_type}`"]
    if course_name:
        meta_bullets.append(f"- **Course:** [[{course_name}]]")
    if exam_year is not None:
        meta_bullets.append(f"- **Exam Year:** {exam_year}")
    if unit_links:
        meta_bullets.append("- **Linked Units:** " + ", ".join(unit_links))
    if topics:
        meta_bullets.append("- **Topics:** " + ", ".join(f"[[{t}]]" for t in topics))
    if summary_tag:
        meta_bullets.append(f"- **Summary:** {summary_tag}")
    lines.extend(meta_bullets)
    lines.append("")

    if syllabus_units:
        lines.append("## Syllabus Units")
        lines.append("")
        for su in syllabus_units:
            u_link = _unit_wikilink(su.get("unit_number"), su.get("unit_title"))
            lines.append(f"### {u_link}")
            if su.get("topics"):
                lines.append("Topics: " + ", ".join(f"[[{t}]]" for t in su["topics"]))
            if su.get("summary"):
                lines.append("")
                lines.append(str(su["summary"]).strip())
            lines.append("")

    content_items = chunks if chunks else [
        {"loc": u.get("loc", "Section"), "text": u.get("body", ""), "unit_number": unit_number, "unit_title": unit_title, "topics": []}
        for u in ((parsed_doc or {}).get("units") or [])
    ]
    if content_items:
        lines.append("## Content Sections")
        lines.append("")
        for item in content_items:
            loc = item.get("loc") or "Section"
            u_link = _unit_wikilink(item.get("unit_number"), item.get("unit_title"))
            header = f"### {loc}" + (f" · {u_link}" if u_link else "")
            lines.append(header)
            if item.get("topics"):
                lines.append("_Topics:_ " + ", ".join(f"[[{t}]]" for t in item["topics"]))
            lines.append("")
            lines.append(str(item.get("text") or "").strip())
            lines.append("")

    if questions:
        lines.append("## Segmented Questions")
        lines.append("")
        for q in questions:
            u_link = _unit_wikilink(q.get("unit_number"), q.get("unit_title"))
            q_head = f"### {q.get('question_number', 'Question')}"
            if u_link:
                q_head += f" · {u_link}"
            lines.append(q_head)
            q_meta = [f"type=`{q.get('question_type', 'short_answer')}`"]
            if q.get("marks") is not None:
                q_meta.append(f"marks=`{q['marks']}`")
            if q.get("exam_year") is not None:
                q_meta.append(f"year=`{q['exam_year']}`")
            if q.get("loc"):
                q_meta.append(f"loc=`{q['loc']}`")
            lines.append(" · ".join(q_meta))
            if q.get("topics"):
                lines.append("_Topics:_ " + ", ".join(f"[[{t}]]" for t in q["topics"]))
            lines.append("")
            lines.append(str(q.get("text") or "").strip())
            lines.append("")

    if relationships or entities:
        lines.append("## Knowledge Links")
        lines.append("")
        for rel in relationships:
            lines.append(f"- [[{rel.get('subject', '')}]] -> {rel.get('relation', '')} -> [[{rel.get('object', '')}]]")
        if entities and not relationships:
            lines.append("- Entities: " + ", ".join(f"[[{e.get('name', '')}]]" for e in entities if e.get("name")))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def save_dual_artifacts(base_dir, workspace_id, source_id, source_name, enriched_doc, parsed_doc=None):
    """Persist Obsidian Markdown (.md) and structured JSON (.json) artifacts for a source."""
    out_dir = workspace_dir(base_dir, workspace_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    sid = int(source_id)
    wid = int(workspace_id)
    slug = slugify_source_name(source_name)

    # Clean up any previous slug files for this source_id.
    for stale in out_dir.glob(f"{sid}_*"):
        if stale.suffix in {".md", ".json"}:
            try:
                stale.unlink()
            except OSError:
                pass

    md_path = out_dir / f"{sid}_{slug}.md"
    json_path = out_dir / f"{sid}_{slug}.json"

    enriched = dict(enriched_doc or {})
    parsed = dict(parsed_doc or {})

    md_content = _render_markdown(sid, wid, source_name, enriched, parsed)
    md_path.write_text(md_content, encoding="utf-8")

    raw_markdown = str(parsed.get("raw_markdown") or "")
    if not raw_markdown and enriched.get("chunks"):
        raw_markdown = "\n\n".join(str(c.get("text") or "") for c in enriched["chunks"] if c.get("text"))

    json_payload = {
        "schema_version": 1,
        "workspace_id": wid,
        "source_id": sid,
        "source_name": str(source_name),
        "doc_type": str(enriched.get("doc_type") or "general"),
        "category_input": str(enriched.get("category_input") or "auto"),
        "course_name": str(enriched.get("course_name") or ""),
        "exam_year": enriched.get("exam_year"),
        "unit_number": enriched.get("unit_number"),
        "unit_title": str(enriched.get("unit_title") or ""),
        "topics": list(enriched.get("topics") or []),
        "summary_tag": str(enriched.get("summary_tag") or ""),
        "parser_used": str(parsed.get("parser_used") or enriched.get("parser_used") or "unknown"),
        "coverage": dict(parsed.get("coverage") or {}),
        "tagger_mode": str(enriched.get("tagger_mode") or "local-heuristic"),
        "tagger_model": enriched.get("tagger_model"),
        "syllabus_units": list(enriched.get("syllabus_units") or []),
        "chunks": list(enriched.get("chunks") or []),
        "questions": list(enriched.get("questions") or []),
        "entities": list(enriched.get("entities") or []),
        "relationships": list(enriched.get("relationships") or []),
        "raw_markdown": raw_markdown,
        "md_path": str(md_path),
        "json_path": str(json_path),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    json_path.write_text(json.dumps(json_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"md_path": str(md_path), "json_path": str(json_path)}


def _resolve_artifact_path(base_dir_or_path, workspace_id, source_id, suffix):
    if workspace_id is None and source_id is None:
        if not base_dir_or_path:
            return None
        p = Path(base_dir_or_path)
        if p.suffix != suffix and p.with_suffix(suffix).exists():
            p = p.with_suffix(suffix)
        return p if p.is_file() else None
    if base_dir_or_path is None or workspace_id is None or source_id is None:
        return None
    wdir = workspace_dir(base_dir_or_path, workspace_id)
    if not wdir.is_dir():
        return None
    matches = sorted(wdir.glob(f"{int(source_id)}_*{suffix}"))
    return matches[0] if matches else None


def load_source_json(base_dir_or_path, workspace_id=None, source_id=None):
    """Load the structured JSON artifact for a source by path or (base_dir, workspace_id, source_id)."""
    path = _resolve_artifact_path(base_dir_or_path, workspace_id, source_id, ".json")
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load_source_markdown(base_dir_or_path, workspace_id=None, source_id=None):
    """Load the Obsidian Markdown artifact for a source by path or (base_dir, workspace_id, source_id)."""
    path = _resolve_artifact_path(base_dir_or_path, workspace_id, source_id, ".md")
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def load_workspace_artifacts(base_dir, workspace_id):
    """Load all structured JSON artifacts saved under `<base_dir>/processed/w_<workspace_id>`."""
    wdir = workspace_dir(base_dir, workspace_id)
    if not wdir.is_dir():
        return []
    artifacts = []
    for path in sorted(wdir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            payload.setdefault("json_path", str(path))
            artifacts.append(payload)
    artifacts.sort(key=lambda item: (int(item.get("source_id") or 0), str(item.get("source_name") or "")))
    return artifacts


def delete_source_artifacts(base_dir=None, workspace_id=None, source_id=None, md_path=None, json_path=None):
    """Delete dual `.md` and `.json` artifacts for a source and return removed file count."""
    targets = set()
    if base_dir is not None and workspace_id is not None and source_id is not None:
        wdir = workspace_dir(base_dir, workspace_id)
        if wdir.is_dir():
            sid = int(source_id)
            for ext in (".md", ".json"):
                for item in wdir.glob(f"{sid}_*{ext}"):
                    targets.add(item.resolve())
    for explicit in (md_path, json_path):
        if explicit:
            p = Path(explicit)
            if p.exists() and p.is_file():
                targets.add(p.resolve())
    removed = 0
    for target in sorted(targets):
        try:
            target.unlink()
            removed += 1
        except OSError:
            pass
    return removed
