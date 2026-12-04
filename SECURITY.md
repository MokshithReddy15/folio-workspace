# Security Policy

## Local Loopback Security Model
Folio `v0.1.0-alpha` is designed as a **single-user local loopback application**:
- **Binding:** The built-in server binds exclusively to `127.0.0.1:7864` (never `0.0.0.0`).
- **Request Boundary:** State-changing and API endpoints enforce local `Origin` / `Host` / `X-Workspace-Request` checks.
- **Worker Lock:** `worker_lock.py` acquires an OS-backed file lock (`msvcrt` / `fcntl`) on the SQLite database to prevent concurrent process corruption.
- **In-Memory Workspace Keys:** Per-workspace API keys submitted in Settings are held in memory and scoped per request via `ContextVar` — never written to SQLite.

> **Warning:** Folio does **not** implement user accounts, authentication, or multi-tenant isolation. Do not expose it to a public network or untrusted LAN.

## Data-Flow Transparency
- **Stays 100% Local:** SQLite database (`data/workspace.sqlite`), uploaded documents, FTS5 indexes, `local-hash-256` embeddings, `LiteParse`/`OCRia-nano-1` / `ocr.ps1` / Tesseract OCR, dual `.md`/`.json` artifacts, and **Ollama** (`127.0.0.1:11434`) traffic.
- **Sent Externally (Only When Configured):** When `ATLAS_CHAT_PROVIDER` is set to `openrouter` or `openai` (and `mode != general` for RAG), the user's question, retrieved source excerpts, filenames, locations, and workspace rules are sent to the configured provider endpoint. In **`off`** mode, zero outbound network requests occur.

## Reporting a Vulnerability
Please **do not** open a public GitHub issue for security vulnerabilities. Instead, report privately via GitHub Security Advisories (`https://github.com/MokshithReddy15/folio-workspace/security/advisories/new`) with reproduction steps and affected file paths.
