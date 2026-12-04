# Evaluation & Benchmarks

Folio ships with an offline unit/integration suite, a multi-domain retrieval benchmark, a Node.js math/graph test harness, and a synthetic corpus evaluator.

## 1. Test & Benchmark Inventory

| Suite | Command | What It Verifies |
| :--- | :--- | :--- |
| **Python Unit & Integration Suite** | `python -m unittest -v` | `95` tests across ingestion, OCR fallbacks, SQLite WAL backups, revision/approval `SCOPE`, academic & business graphs, dynamic gating, SSE streaming, `worker_lock`, and API endpoints. |
| **Retrieval Benchmark** | `python benchmark_retrieval.py` | `12` curated cases covering education, code ownership, financial periods, code symbols, engineering ledgers, absent topics, greeting isolation, dated exam isolation, and import-order invariance. |
| **Corpus Evaluator** | `python evaluate_corpus.py --output /tmp/folio_eval` | `30`-query synthetic evaluation (`25` retrieval-eligible across `calculation`, `identifier`, `join`, `period`, `target` + `5` missing-evidence cases). |
| **Frontend Syntax & Logic** | `node --check static/app.js` (and `graph.js`, `source_reader.js`, `icons.js`, `markdown_math.js`), `node test_math_render.cjs`, `node test_graph_paths.cjs` | JS delimiter/syntax validity, KaTeX/math span rendering, and BFS `shortestConnection` graph path tracing. |

## 2. Observed Results (Verified in `.venv`, Python 3.11.9)

- **`python -m unittest -v`:** **95 / 95 passed** (`33.404s`, `OK`).
- **`python benchmark_retrieval.py`:** **12 / 12 cases passed** (`Recall@5` / exact source & section isolation).
- **`python evaluate_corpus.py`:** **25 / 25** retrieval-eligible queries placed all required evidence in the top 5 (`5/5` each for `calculation`, `identifier`, `join`, `period`, `target`; `5/5` missing-evidence cases).
  - **Important Transparency Note:** `model_answers_returned: 0 / 30` in offline CI runs (`provider: off`). Live LLM answer generation accuracy, hallucination rate, and entailment (`check_answers.py`) are **not** scored unless you run `evaluate_corpus.py` against a live Ollama or OpenRouter/OpenAI endpoint.
- **`node --check` & `.cjs` suites:** **exit 0** across all 5 JS modules, `test_math_render.cjs`, and `test_graph_paths.cjs`.

## 3. Reproducing Locally

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python -m unittest -v
python benchmark_retrieval.py
python evaluate_corpus.py --output ./_eval_out
node test_math_render.cjs
node test_graph_paths.cjs
```
