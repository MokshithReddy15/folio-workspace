# Folio Workspace

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT">
  <a href="https://github.com/MokshithReddy15/folio-workspace/actions/workflows/ci.yml">
    <img src="https://github.com/MokshithReddy15/folio-workspace/actions/workflows/ci.yml/badge.svg" alt="CI Status">
  </a>
  <img src="https://img.shields.io/badge/status-Early%20Alpha-orange" alt="Status: Early Alpha">
</p>

<p align="center">
  <strong>Local-first, cited RAG and interactive Knowledge Graph workspace — backed by SQLite FTS5, local CPU OCR, and zero Docker overhead.</strong>
</p>

![Folio Demo](docs/assets/demo.gif)

> *Demo clip note (20 seconds):* Upload a mixed PDF + CSV/Markdown bundle, watch the 5-stage ingestion stepper finish, ask a question with inline `[n]` passage citations, click a citation to open `#reader` (showing formatted math + raw OCR toggle), and drag/trace a connection in the `<canvas>` Knowledge Graph.

---

> ### Project Status: Early Alpha
> Folio began as an **AI-assisted prototype** to prove a concrete idea: a single-folder, zero-Docker workspace where every retrieved claim is tied to an inspectable source passage and an interactive evidence graph.
>
> **It works today for core local workflows**, with `95` passing unit/integration tests and `12/12` passing retrieval benchmark cases. However, it still has rough edges, a large monolithic `app.py`, and many undiscovered edge cases across messy real-world PDFs, non-Windows OCR setups, and large corpora. We are actively looking for builders to try breaking it, file reproducible issues, and help harden it toward v1.0.

---

## Why Folio Exists

Most open-source RAG stacks require Docker Compose, a separate vector database, a message broker, and external API keys before you can query a single PDF. **Folio** is built for students, researchers, engineers, and solo operators who want **verifiable answers from local files** on a laptop with one Python process.

| Dimension | Folio Workspace (`v0.1.0-alpha`) | Typical Multi-Container RAG Stack |
| :--- | :--- | :--- |
| **Runtime** | Single Python 3.11+ process (`python app.py`) | Docker Compose + API + Worker + Vector DB + Queue |
| **Storage** | Single-file SQLite WAL + FTS5 (`data/workspace.sqlite`) | Postgres + Qdrant/Milvus + Redis |
| **Citations** | Verifiable `[n]` passage links + `#reader` raw/math view | Chunk previews without source-level verification |
| **Models** | Local Ollama (`qwen3.5:4b`), free OpenRouter, OpenAI, or `off` | Usually assumes hosted API keys by default |
| **Graph** | Built-in `<canvas>` physics graph + path tracer | Separate Neo4j container or none |

---

## How It Works

```mermaid
flowchart LR
    U[Upload .pdf / .pptx / .xlsx / .csv / .md / .zip / Images] --> P[ingest.py: Native Parse + Local CPU OCR]
    P --> S[(SQLite WAL: span + FTS5 idx + link + kg_node/kg_edge)]
    P --> D[dual_storage.py: Synced .md + .json Artifacts]
    Q[User Query] --> G{Dynamic Retrieval Gate}
    G -->|CASUAL / General| M1[Direct Reply · 0 Retrieval]
    G -->|GRAPH_QUERY| M2[Knowledge Graph & Structured Index]
    G -->|RAG_STUDY / Sources| R[Hybrid Retrieval: FTS5 + Graph Neighbors + Identifier Bridging + Vectors + RRF]
    R --> V[Citation Check & Answer Generation]
    V --> UI[Streamed Answer + Clickable Citations + #reader + Canvas Graph]
```

---

## Quickstart (Under 60 Seconds)

### Windows
Double-click **`Open_Folio.cmd`** (or **`Open_Folio_Settings.cmd`** to open directly on Settings). It checks Python 3.11+, verifies `requirements.txt`, starts `launch_folio.py`, and opens `http://127.0.0.1:7864/`.

### macOS / Linux (or Manual `.venv`)
Run **`./open_folio.sh`** on Linux/macOS (or double-click **`Open_Folio.command`** on macOS), or use `launch_folio.py` directly (`python launch_folio.py --port 7864 --no-browser` or `python launch_folio.py --diagnostics` for OCR engine status):

```bash
git clone https://github.com/MokshithReddy15/folio-workspace.git
cd folio-workspace
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
./open_folio.sh                   # or: python launch_folio.py
```
Open **`http://127.0.0.1:7864/`** in your browser.

To run Folio in opt-in multi-user/shared-hosting mode with accounts, password-hashed sessions, and strict per-user workspace isolation, set `FOLIO_AUTH_ENABLED=1` (and optionally `FOLIO_ALLOWED_HOSTS` / `ATLAS_HOST`).

### Try Two Sample Records (3-Step Walkthrough)
1. Open the **Sources** tab and click **Try two sample records** (`Purchasing ledger.csv` and `Maintenance log.md`).
2. Wait ~2 seconds for the 5-stage pipeline (`Uploaded → OCR/Parsing → AI Tagging → Indexed → Graph Updated`) to finish.
3. Switch to **Chat** and ask: `Which supplier provided the bearing in pump P7?` — click the `[1]` / `[2]` citation cards to inspect the exact passages, then open **Knowledge Graph** to drag nodes or run **Trace a connection**.

---

## Current Capabilities & Technical Details

- **Supported Formats:** `.pdf` (text + scanned OCR), `.ppt`/`.pptx` (slides + notes), `.xlsx`/`.csv` (multi-row header-safe extraction), `.md`/`.txt`, `.zip` archives, and `.jpg`/`.jpeg`/`.png`/`.webp`/`.tif`/`.bmp` images.
- **Revisions & Rollback:** Uploading a file with the same name creates a new revision; `SCOPE` queries only the latest `Ready` revision (and respects `approved_only` when enabled).
- **Math Display:** `math_display.py` + `static/markdown_math.js` render recognized Unicode equations in LaTeX while keeping the raw OCR text searchable and inspectable under `#raw-passage`.
- **Model Modes (`off` / `ollama` / `openrouter` / `openai`):**
  - Runs completely offline in **`off`** (excerpt search) mode by default if no provider is configured.
  - Supports local **Ollama** (tested with `qwen3.5:4b` via `GET /api/ollama/models` and per-workspace switching).
  - Supports **OpenRouter** with `FOLIO_ALLOW_PAID_MODELS=0` free-model guard by default, using `ContextVar`-scoped in-memory keys per workspace.
- **Local Loopback Security:** Binds to `127.0.0.1:7864` with `Origin` / `X-Workspace-Request` checks and an OS-backed `worker_lock.py` file lock to prevent concurrent DB corruption.

---

## Snapshot of Results & Known Limitations

| Check | Result | Notes |
| :--- | :--- | :--- |
| `python -m unittest -v` | **95 / 95 passed** (`33.4s`) | Covers ingestion, backups, routing, graph, streaming, safety |
| `python benchmark_retrieval.py` | **12 / 12 passed** | Multi-domain retrieval + course exam isolation |
| `python evaluate_corpus.py` | **25 / 25** retrieval-eligible top-5 hits | `0 / 30` model answers scored in offline (`off`) mode |
| `node --check` & `.cjs` suites | **exit 0** | Covers `app.js`, `graph.js`, `source_reader.js`, math & graph paths |

> **Honest Limitations:** Live LLM answer accuracy/entailment is not scored in offline CI runs; `app.py` is still ~3,100 lines; non-Windows hosts need `tesseract` or `liteparse` (`OCRia-nano-1`) for scanned PDFs. See [`docs/EVALUATION.md`](docs/EVALUATION.md) and [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md).

---

## Documentation Hub

| Document | Purpose |
| :--- | :--- |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | File map, SQLite schema, RRF/bridging/graph mechanics, and v1.0 target split |
| [`docs/JOURNEY.md`](docs/JOURNEY.md) | Build history, bugs uncovered, and engineering trade-offs |
| [`docs/EVALUATION.md`](docs/EVALUATION.md) | Offline tests, retrieval benchmarks, and corpus evaluation commands |
| [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) | Known issues by severity and invitation to break things |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | Phased roadmap, v1.0 finish line, and explicit non-goals |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Local `.venv` setup, 4-file map, and PR guidelines |
| [`SECURITY.md`](SECURITY.md) | Loopback security model, data flow, and vulnerability reporting |
| [`CHANGELOG.md`](CHANGELOG.md) | Release history starting at `[0.1.0-alpha]` |
