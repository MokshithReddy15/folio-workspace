# Roadmap

## Core Vision & End Goal
Make **Folio Workspace** the simplest, most trustworthy **local-first cited RAG and evidence-graph workspace**: zero-Docker setup, verifiable passage-level citations, transparent offline/local model support, and clean modular Python internals.

---

## Phased Roadmap

### Phase 1 — Hardening Local Alpha (Current Focus)
- Split `app.py` into `db.py`, `retrieval.py`, and `routes/` without breaking existing tests.
- Add `run.sh` and `Makefile` for macOS/Linux contributors.
- Add startup/health diagnostics when `tesseract` or `liteparse` is missing on non-Windows hosts.
- Add client `client_request_id` deduplication on `/api/w/<w>/chat/stream`.

### Phase 2 — Better Retrieval & UX
- Highlight matched query terms inside `#reader` without disturbing KaTeX/math spans.
- Add `prefers-color-scheme` auto-detection and a high-contrast theme preset.
- Improve table/two-column PDF layout extraction and add timed mock-exam mode to **Study Cards**.
- Add one-click Obsidian Vault (`.md` + `[[wikilinks]]`) and Anki CSV export.

### Phase 3 — Scale & Extensibility
- Plugin parser registry for additional formats (e.g., `.docx`, `.epub`, `.html`).
- Optional approximate nearest-neighbor index or SQLite vector extension for >50k passages.
- Live LLM evaluation harness (`evaluate_corpus.py` + `check_answers.py`) tracked across releases.

### Phase 4 — Long-Term Multi-Tenant Architecture (Optional Future)
- Clean separation into FastAPI + PostgreSQL + OpenSearch/pgvector + async worker queue + tenant auth as outlined in [`Knowledge_Workspace_Architecture.md`](../Knowledge_Workspace_Architecture.md).

---

## The "Finish Line" (`v1.0` Definition of Done)
Folio graduates from Early Alpha to `v1.0` when all of the following are met:
1. `app.py` is modularized (`db.py`, `retrieval.py`, `routes/`) with `100%` of tests passing on Windows, macOS, and Ubuntu CI.
2. Cross-platform launchers (`Open_Folio.cmd`, `run.sh`, `Makefile`) and non-Windows OCR diagnostics are verified.
3. Streaming chat is idempotent (`client_request_id` deduplication) and passes reconnect/abort tests.
4. `evaluate_corpus.py` achieves `>= 90%` answer + citation verification against a documented local Ollama model (`qwen3.5:4b`).
5. Accessibility (keyboard navigation + high-contrast theme) and 10,000-passage latency benchmarks are documented.

---

## Explicit Non-Goals (For Now)
- **Not a SaaS / multi-tenant cloud platform** in v0.x (local loopback single-user focus keeps the architecture simple and auditable).
- **Not a general agentic code editor or workflow automation platform.**
- **No mandatory Docker, Kubernetes, or heavy JS bundler** in the core local distribution.
