# Build Journey (`v0.1.0-alpha`)

Folio started as an AI-assisted prototype to test whether a single-process Python/Flask + SQLite application could deliver verifiable, citation-checked RAG and an interactive Knowledge Graph without Docker, external vector databases, or paid API dependencies.

## Major Milestones & Pivots

1. **v0 Core Local Workspace:** Built the Flask + SQLite WAL + FTS5 foundation, `ingest.py` multi-format parser, `SCOPE` revision visibility, and `folio_backup.py`.
2. **Academic Knowledge Graph & Dual Storage:** Added `graph_engine.py`, `ai_tagger.py`, and `dual_storage.py` to persist synchronized `.md` + `.json` artifacts and construct an Obsidian-style hierarchy (`Course Handout → Unit → PPT → Practice → PYQ`) with fallback edges and out-of-order re-linking.
3. **Free-Only Guard & Local Ollama Switcher:** Added `FOLIO_ALLOW_PAID_MODELS=0` enforcement for OpenRouter and a per-workspace runtime switcher supporting local Ollama (`qwen3.5:4b`), free OpenRouter, and offline `off` mode.
4. **Studio UI & 60fps `<canvas>` Physics Graph:** Replaced static SVG rendering with a high-DPI `<canvas>` physics engine (`static/graph.js`), added Obsidian Dark / Warm Light themes, SSE streaming status, drag-and-drop 5-stage upload stepper, and Study Cards (`GET /api/w/<w>/study-cards`).
5. **Dynamic Retrieval Gate & CPU Semantic Triples:** Replaced unconditional RAG fallback with `corpus_affinity_score()` so casual/meta questions (`"hey"`, `"i am feeling dull"`, `"what model are we using"`) skip retrieval without hardcoding phrase lists; added `extract_cpu_semantic_triples()` and `link`-table `neighbor_paths` for business/general documents.
6. **Math Display & Reliability Hardening (`2026.12.05-math.1`):** Integrated `math_display.py`, `course_sections.py` (ordered exam section listing), `worker_lock.py` (OS-backed DB lock), streaming dense vector scan (`24.29 MiB → 0.13 MiB` Python allocations on 5,000 passages), `shortestConnection` graph path tracer, and `GET /api/ready`.
7. **Clean `.venv` & Flask 3.1.3 Fixes:** Running the full suite in a fresh Python 3.11 `.venv` exposed `@stream_with_context` resetting `ContextVar` workspace overrides in `chat_stream()` and Werkzeug 3.1.9 unescaping backslashes in multipart headers — both diagnosed and fixed cleanly.

## Key Engineering Decisions & Trade-Offs

| Decision | What We Chose | What We Skipped | Why |
| :--- | :--- | :--- | :--- |
| **Storage & Search** | SQLite WAL + FTS5 + `numpy` vector blobs | Postgres + pgvector / Qdrant | Zero-install single-file portability (`Open_Folio.cmd`) |
| **Frontend Stack** | Vanilla ES modules + `<canvas>` | React / TypeScript / Vite | Zero build step; Flask serves everything directly |
| **OCR Pipeline** | `LiteParse` (`OCRia-nano-1`) + `pypdfium2` + `ocr.ps1` / Tesseract | Cloud OCR APIs | Local CPU privacy and zero API cost |
| **Graph Structuring** | Pure-CPU triple scorer + optional Ollama/OpenRouter JSON | Heavy transformer NER required at startup | Sub-10ms CPU execution with graceful offline fallback |
| **Embeddings Default** | Deterministic `local-hash-256` CPU vectors | Mandatory OpenAI/hosted embeddings | Works 100% offline with zero quota errors |
