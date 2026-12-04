# Architecture Overview (`v0.1.0-alpha`)

This document describes the **actual current architecture** of Folio Workspace (`v0.1.0-alpha`). For the long-term multi-tenant target architecture, see [Target Multi-Tenant Architecture (Future v1.0+)](#target-multi-tenant-architecture-future-v10) and [`Knowledge_Workspace_Architecture.md`](../Knowledge_Workspace_Architecture.md).

---

## 1. File-by-File Responsibility Map

### Backend (Python 3.11+ / Flask / SQLite)
| File | Responsibility |
| :--- | :--- |
| `app.py` | Flask application, SQLite schema/migrations, `SCOPE` visibility, background ingestion `worker()`, search planning, chat/SSE `/api/w/<w>/chat/stream`, Study Cards API `/api/w/<w>/study-cards`, `/api/health`, and `/api/ready`. |
| `ingest.py` | Format-specific parsing & chunking (`chunk_unit`, `extract`, `infer_source_metadata`) for `.pdf`, `.ppt`/`.pptx`, `.xlsx`/`.csv`, `.md`/`.txt`, `.zip`, and images via `LiteParse` (`OCRia-nano-1`), `pypdfium2` + `pdfplumber`, `ocr.ps1`, or Tesseract. |
| `rag_engine.py` | Hybrid retrieval (`hybrid_retrieve`), RRF fusion, streaming dense vector scan (`nlargest(24)`), `question_index` scoring, `corpus_affinity_score` dynamic retrieval gate, and 3-way intent classification (`CASUAL`, `GRAPH_QUERY`, `RAG_STUDY`). |
| `graph_engine.py` | Academic hierarchy + fallback graph builder (`rebuild_academic_graph`), pure-CPU semantic triple extractor (`extract_cpu_semantic_triples`), `link`-table & `kg_node`/`kg_edge` neighbor traversal (`get_graph_context_for_rag`), and graph query answering. |
| `ai_tagger.py` | Post-OCR structured JSON enrichment (`doc_type`, `unit_number`, `unit_title`, `topics`, `summary_tag`, segmented questions) via free OpenRouter, Ollama, or deterministic offline heuristics. |
| `dual_storage.py` | Synchronized `.md` (with YAML frontmatter) and `.json` artifact persistence under `data/processed/w_<id>/`. |
| `course_sections.py` | Ordered exam-paper section enumeration (`list_section`) so **Workspace sources** mode returns complete sections instead of truncating at top-6 search hits. |
| `math_display.py` | Conservative offline Unicode-to-LaTeX display formatter (`format_math`) for retrieved passages and transcripts while leaving raw OCR text untouched. |
| `chat_provider.py` | Unified LLM provider client (`off`, `ollama`, `openrouter`, `openai`) with `ContextVar`-scoped workspace credentials, free-model enforcement (`FOLIO_ALLOW_PAID_MODELS=0`), and `2 MiB` non-stream response cap. |
| `folio_backup.py` | WAL-safe SQLite snapshot and restore utility (`backup_database`, `restore_database`). |
| `launch_folio.py` | Windows/CLI launcher that probes `/`, `/api/workspaces`, `/api/health` (checking DB path and `BUILD`), starts `app.py` if needed, and opens the browser. |
| `worker_lock.py` | OS-backed non-blocking file lock (`msvcrt` on Windows, `fcntl` on POSIX) preventing two Folio processes from running startup recovery on the same database. |
| `ocr.ps1` | Windows built-in `Windows.Media.Ocr` helper script invoked by `ingest.py` when `LiteParse` weights are absent on Windows. |

### Frontend (Vanilla ES Modules / `<canvas>` / Zero Build Step)
| File | Responsibility |
| :--- | :--- |
| `templates/index.html` | Single-page workspace shell, sidebar, header controls (`#theme-toggle`, `#toggle-split-graph`), `#reader` dialog with `#raw-passage`. |
| `static/app.js` | State management, workspace/conversation switching, SSE streaming consumer (`AbortController`), drag-and-drop upload stepper, citation cards, Settings model switcher, and **Study Cards** deck (`mountStudyDeck`). |
| `static/graph.js` | 60fps `devicePixelRatio`-scaled `<canvas>` physics graph (`mountGraph`, `graphLayout`, `shortestConnection` tracer, hover spotlight, camera fly-to, inspector, and `dispose()` teardown). |
| `static/markdown_math.js` | Markdown, KaTeX/math span rendering (`renderRichAnswer`, `renderPassage`), and code-block copy buttons. |
| `static/source_reader.js` | Paginated passage browser (`browsePassages`) and dual-storage artifact inspector (`inspectSourceArtifacts`). |
| `static/icons.js` | Inline 1.75px-stroke SVG icon registry (`window.FolioIcons`). |
| `static/style.css` | `[data-theme="dark"]` and `[data-theme="light"]` CSS variables, layout, animations, and responsive rules. |

---

## 2. SQLite Schema & Why SQLite WAL Was Chosen

Folio stores all workspace state in a single SQLite database (`data/workspace.sqlite`) with **Write-Ahead Logging (`WAL`)** enabled so concurrent reads (chat, graph, reader) do not block background ingestion writes.

### Core Tables, Virtual Tables, Triggers & Indexes
- **`work`**: Workspaces (`id`, `name`, `instructions`, `rules`, `approved_only`, `chat_provider`, `chat_model`).
- **`source`**: Uploaded files and revisions (`id`, `w`, `name`, `hash`, `content`, `status`, `approved`, `warnings`, `created`, `role`, `year`, `coverage`, `stage`, `doc_type`, `course_name`, `unit_number`, `unit_title`, `summary_tag`, `topics_json`, `md_path`, `json_path`, `category_hint`, `unique(w, name, hash)`).
- **`span`**: Chunked passages (`id`, `s`, `loc`, `body`, `vec`, `model`, plus migrated metadata columns `doc_type`, `course_name`, `unit_number`, `unit_title`, `topics_json`, `summary_tag`, `page_num`, `display_math`).
- **`idx` (FTS5 Virtual Table)**: `fts5(title, body, tokenize='porter unicode61')` kept synchronized via `clear_idx` (`after delete on span`).
- **`link`**: Subject-relation-object triples (`id`, `p`, `a`, `rel`, `b`) extracted from structured rows, `A -> rel -> B` syntax, CPU semantic patterns, and optional graph models.
- **`question_index`**: Segmented practice/PYQ questions (`w`, `s`, `span_id`, `doc_type`, `unit_number`, `question_type`, `marks`, `exam_year`, `text`, `summary_tag`, `topics_json`).
- **`kg_node` & `kg_edge`**: Materialized hierarchical Knowledge Graph (`course_handout`, `unit`, `unit_ppt`, `practice_set`, `practice_question`, `pyq_paper`, `pyq_question`, `pending_cluster`, `entity`).
- **`conversation` & `message`**: Multi-turn chat threads, `intent`, `scope_json`, `refs`, `cited`, `mode`, `reason`, and `graph_rows`.
- **`pdf_refresh`**: Background OCR/re-indexing status per source.
- **Indexes**: `by_source`, `by_span`, `by_subject`, `by_object`, `by_workspace`, `by_conv_work`, `by_q_work`, `by_q_span`, `by_q_source`, `idx_kg_node_type`, `idx_kg_node_unit`, `idx_kg_node_source`, `idx_kg_edge_src`, `idx_kg_edge_dst`, `idx_kg_edge_rel`, `idx_kg_edge_source`.

---

## 3. Implementation Deep Dive

- **Chunking & Overlap:** `ingest.chunk_unit()` splits text on word/heading boundaries with overlapping windows and preserves page/slide/row location strings (`loc`).
- **`SCOPE` Revision Visibility:** Uploading an updated file with an existing `name` inserts a new `source` row; `SCOPE` filters to `s.id = (select max(new.id) ... where new.status='Ready')` and enforces `(?=0 or s.approved=1)` so superseded or unapproved sources never leak into search or graph results.
- **Dynamic Retrieval Gate & RRF:** `rag_engine.classify_intent()` combines deterministic greeting/chitchat checks, optional LLM routing, and `corpus_affinity_score()` (SQLite FTS5 match + `local_hash_embedding` cosine probe) before deciding between `CASUAL`, `GRAPH_QUERY`, and `RAG_STUDY`. On `RAG_STUDY`, `hybrid_retrieve()` merges FTS5, streaming dense vector similarity (`nlargest(24)`), `question_index` scoring, identifier/code bridging, and 1–2 hop graph neighbor paths via **Reciprocal Rank Fusion (RRF)**.
- **Citation Validation:** `_finalize_generation_output()` parses `[n]` markers from LLM responses and verifies that every cited index maps to an actual returned candidate passage.
- **Graph Layout Physics & Sticking Prevention:** `static/graph.js` computes radial-hierarchical anchors for academic graphs and connected-component hub-cluster anchors for general/business graphs. A `node-pending` pointer threshold (`>5px`) prevents clicks from nudging nodes, `anchorX`/`anchorY` track dragged positions, and `minDist = a.radius + b.radius + 54` prevents node/label overlap.
- **`ContextVar`-Scoped In-Memory Keys:** `app.py` binds per-workspace API keys, providers, and models into `chat_provider.workspace_key`, `workspace_provider`, and `workspace_model` on each request (`@app.before_request` and inside `chat_stream()`'s `@stream_with_context` generator) and resets them in `finally`/`teardown_request`.

---

## 4. Target Multi-Tenant Architecture (Future v1.0+)

The current `v0.1.0-alpha` server is intentionally single-user and loopback-bound (`127.0.0.1:7864`). A long-term multi-tenant deployment path (FastAPI + PostgreSQL + OpenSearch/pgvector + async worker queue + tenant RBAC) is documented separately in [`Knowledge_Workspace_Architecture.md`](../Knowledge_Workspace_Architecture.md) and is **not** implemented in `v0.1.0-alpha`.
