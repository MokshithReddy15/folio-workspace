# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.0-alpha] - 2026-12-05

### Added
- Local-first Flask + SQLite WAL + FTS5 RAG workspace (`app.py`, `rag_engine.py`).
- Multi-format ingestion (`ingest.py`) for `.pdf`, `.ppt`/`.pptx`, `.xlsx`/`.csv`, `.md`/`.txt`, `.zip`, and images via local CPU OCR (`LiteParse` / `OCRia-nano-1`, `ocr.ps1`, or Tesseract).
- Synchronized `.md` + `.json` dual storage (`dual_storage.py`) and AI/heuristic semantic tagging (`ai_tagger.py`).
- Interactive `<canvas>` Knowledge Graph (`static/graph.js`, `graph_engine.py`) with hierarchical + hub-cluster layouts, `shortestConnection` path tracing, and node-scoped chat.
- Pure-CPU semantic relation extractor (`extract_cpu_semantic_triples`) and `link`-table `neighbor_paths` for general/business documents.
- Dynamic retrieval gate (`corpus_affinity_score` + optional LLM intent router) separating `CASUAL`, `GRAPH_QUERY`, and `RAG_STUDY`.
- Interactive Study Cards / Quiz mode (`GET /api/w/<w>/study-cards`, `mountStudyDeck`).
- Offline Unicode-to-LaTeX math formatting (`math_display.py`, `static/markdown_math.js`) with expandable `#raw-passage` original text.
- Ordered exam paper section listing (`course_sections.py`), OS-backed DB lock (`worker_lock.py`), WAL-safe backup/restore (`folio_backup.py`), and `GET /api/ready`.
- Per-workspace model switcher (`off`, local Ollama `qwen3.5:4b`, free OpenRouter with `FOLIO_ALLOW_PAID_MODELS=0`, OpenAI).
- Open-source repository scaffolding (`LICENSE`, `CI`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue/PR templates, and `docs/`).

### Fixed
- Re-bound `ContextVar` workspace provider/key/model inside `chat_stream()`'s `@stream_with_context` generator for Flask `3.1.3` compatibility.
- Fixed Knowledge Graph node sticking on click/drag via `node-pending` threshold, persistent drag anchors, and degree-scaled repulsion.
- Fixed `corpus_affinity_score()` helper references to use `local_hash_embedding`, `decode_vector`, and FTS5 `idx`.
