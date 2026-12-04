# Contributing to Folio Workspace

Thanks for helping harden Folio! Pull requests — including **AI-assisted PRs** — are welcome, as long as you personally run the app, verify the behavior, and include unit tests.

## 1. Local `.venv` Setup & Test Commands

```bash
git clone https://github.com/MokshithReddy15/folio-workspace.git
cd folio-workspace
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Run verification
python -m unittest -v
python benchmark_retrieval.py
node --check static/app.js && node --check static/graph.js && node --check static/source_reader.js
```

## 2. 4-File Architecture Map
1. **`app.py`** — Flask server, SQLite WAL/FTS5 schema, ingestion worker, search planning, and SSE chat routes.
2. **`ingest.py`** — Format parsing (`.pdf`, `.pptx`, `.xlsx`, `.csv`, `.md`, `.zip`, images/OCR) and chunking.
3. **`chat_provider.py`** — Model provider abstraction (`off`, `ollama`, `openrouter`, `openai`) and `ContextVar` key scoping.
4. **`static/app.js` + `static/graph.js`** — Single-page workspace UI, SSE client, Study Cards, and `<canvas>` Knowledge Graph.

## 3. Coding & PR Expectations
- **Tests required:** Every bug fix or feature PR must include a unit/integration test (`test_*.py` or `*.cjs`) and pass `python -m unittest -v` + `python benchmark_retrieval.py`.
- **Keep it local-first:** Avoid adding mandatory Docker services, external databases, or frontend build steps.
- **No secrets or DB files:** Never commit `.env`, API keys, `data/`, or `*.sqlite` files.
