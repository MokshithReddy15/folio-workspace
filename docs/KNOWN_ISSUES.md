# Known Issues & Limitations

## Undiscovered Issues & Continuous Refinement

Folio `v0.1.0-alpha` began as an AI-assisted prototype. While `95` automated tests and `12/12` retrieval benchmarks pass, **many real-world file formats, messy multi-column scanned PDFs, large corpora (>10,000 passages), and cross-platform edge cases have not been exhaustively tested yet.**

If something breaks when you throw your own messy PDFs, spreadsheets, or local models at it, that is expected in alpha — please open a [Bug Report](../.github/ISSUE_TEMPLATE/bug_report.yml) with reproducible steps so we can turn every failure into a regression test.

---

## Known Issues by Severity

### Critical / Reliability
- **Single-user loopback only:** No user accounts, tenant isolation, or rate limiting; do not expose `127.0.0.1:7864` to an untrusted network.
- **No client request-ID deduplication on `/api/w/<w>/chat/stream`:** If a client disconnects after server persistence and retries, the same prompt can create a duplicate turn.
- **Monolithic `app.py`:** At ~3,100 lines, `app.py` mixes DB setup, worker loops, search planning, and Flask routes, increasing merge-conflict risk.

### Ingestion & OCR
- **Non-Windows scanned PDF ergonomics:** `ocr.ps1` uses `Windows.Media.Ocr`; Linux/macOS hosts require `tesseract` or `liteparse` (`OCRia-nano-1`) on `PATH` for scanned PDFs.
- **Werkzeug `3.1.9` multipart backslash unescaping:** Multipart headers containing Windows `\` path separators (e.g. `2025\Exam.pdf`) are unescaped by Werkzeug before reaching `safe_upload_name()`; folder uploads should use `/`.
- **Two-column OCR & math layout noise:** Scanned two-column exams and 2D equations (matrices, multi-line integrals) can still introduce column-bleed or missing symbols in `math_display.py`.

### Retrieval & Ranking
- **Linear vector scan:** Streaming dense search reduces Python memory spikes (`nlargest(24)`), but remains an exact linear scan over SQLite `span` rows — latency will grow on very large corpora.
- **Offline `local-hash-256` embeddings:** Deterministic hash embeddings are zero-cost and fast, but have weaker synonym recall than dedicated dense embedding models unless paired with FTS5 and graph bridging.

### UI / UX & Scaling
- **No cross-platform `run.sh` / `Makefile` yet:** Only Windows has `Open_Folio.cmd`.
- **No query-term highlighting in `#reader`:** Opening a citation displays the passage without highlighting matched terms.
- **Browser memory on long sessions:** Repeated graph mounts now call `dispose()`, but long-running canvas heap retention and keyboard-only graph accessibility need interactive validation.
