# Folio reliability review

Build `2026.12.05-reliability.1` targets a single-user, loopback Windows workspace. The release combines the updated academic graph code with paper-section enumeration and database ownership protection from the port-7875 project.

## Failure modes and changes

| Failure mode | User-visible effect | Change in this build | Residual risk |
| --- | --- | --- | --- |
| Automatic routing silently skipped both corpus checks because three helper names did not exist | A question about text inside a document could be answered as general chat | Replaced both checks with working SQLite FTS and local-vector lookups. Added a regression covering approved-only scope. | The vector routing probe samples 400 passages. Manual Sources mode bypasses classification. |
| General prompts triggered graph construction or document routing | A simple conversation could stall or expose document context to the conversational prompt | Added explicit General, Sources and Graph modes alongside Automatic. General bypasses the classifier and retrieval, and includes only recent casual turns in the resolved thread. Automatic uses a compact unit query. | Model generation still depends on the selected provider. A new thread can be used to start a fresh conversation. |
| Requests without a conversation ID pooled multiple threads | An answer could use the wrong conversation history | History now follows the same conversation ID used to persist the reply. | Legacy clients that omit the ID still target the most recently updated thread. |
| Dense retrieval fetched every vector and passage into Python lists | Memory spikes grew with corpus size and simultaneous searches | Stream matching vectors from SQLite and retain the top 24. Filter by embedding model before decoding. | This remains an exact, linear scan. CPU and disk latency can grow with larger indexes. |
| Question search stopped after 200 indexed entries | Later exam questions could disappear from results | Score every eligible question and take the best score per passage, retaining the top 12. Added an index on workspace and passage. | Common terms and hash embeddings can still rank a weak match highly. |
| A selected paper could receive graph context from another source | The model could mix evidence across papers | Filter graph evidence by the effective source set and expose how each hybrid candidate was retrieved. | A statement with a valid citation can still misinterpret its passage. |
| An edge traversed backwards was printed in the wrong direction | The graph could reverse who or what a relationship described | Print stored source and destination in both graph context and the new connection tracer. The inspector finds a shortest chain across the loaded graph and opens passage evidence when available. | A truncated graph can omit a connection. Automatically inferred links still need review. |
| High-degree graph nodes were repeatedly expanded and whole slide decks sorted in memory | Graph-assisted answers slowed down or used excess memory | Limit seed expansion to 32, expand an intermediate node once and stream the best slides per source. | Building the base graph still materializes its nodes and edges. Very large graphs need additional profiling. |
| A top-six search was used to answer a request for every question | A plausible list could silently omit questions | Sources mode reads the selected paper in order, stops at the next section, handles overlapping chunks and cites the contributing passages. Ambiguous paper selections request clarification. | Scanned numbering, two-column OCR and printed footers can still affect text fidelity. |
| A connection closed before the final streaming event | The UI could present an incomplete reply as finished or resubmit a completed request | Require a final event, stop abandoned reads, abort on view changes and bound generated streaming output to 64,000 characters. Cap nonstream provider JSON at 2 MiB. | A disconnect after server commit can leave the reply in history. Retrying manually can create another turn. |
| Repeated graph mounts retained document listeners and observers | Repeated navigation could retain graph data and DOM references | Explicitly remove listeners, disconnect the observer, cancel the animation frame and clear the pending search timer on teardown. | Browser heap retention has not been measured in a long navigation session. |
| Two app instances opened one database and both ran startup recovery | One process could reset another process's ingestion work | Ported the OS-backed database worker lock and acquire it before startup recovery. The worker retries transient SQLite operational failures. | Older builds that do not honor the lock must use a separate database. Persistent disk errors still need operator action. |
| A process answered a health ping with missing index tables | The app appeared available until the first query failed | Added `GET /api/ready` with a database read and required-table checks. It returns 503 on a SQLite failure. | This probe checks storage and schema availability. Provider availability and OCR quality require separate checks. |

## Verification

- All 93 Python tests passed. The unit and integration suites cover ingestion failures, backups, revision and approval boundaries, academic graph rebuilding, source readers, streaming, routing and the new failure cases. Run `python -m unittest discover -v` in the extracted project. Run `node test_graph_paths.cjs` for shortest-path, reverse-edge, disconnected and same-node cases.
- In the 30-query synthetic evaluation, all required evidence appeared in the first five results for **25 of 25 retrieval-eligible queries**. Five queries asked for missing information. The answer provider was off. This run measures retrieval only.
- On an actual six-page May 2026 DSA paper, Sources mode returned Part B questions **21 through 25**, citing **pages 3 and 4**. OCR introduced spelling errors and some footer text. This is one paper, with no human-verified transcription score.
- On 5,000 SQLite passages of 4 KiB each with matching vectors, Python tracemalloc recorded **24.29 MiB before** and **0.13 MiB after** for a single dense query. Both returned 24 passages. This measures Python allocations in one operation, excluding database cache, model memory, browser memory and native allocations.
- Initialized the new schema on an isolated copy of the existing 7875 database. Before and after counts matched at **1 workspace, 11 sources, 299 passages and 14 messages**. SQLite quick_check returned **ok**. This check covers core record preservation, not every legacy attachment or derived graph edge.
- The live Ollama request could not be verified from the test environment. The browser smoke test could not start Chrome's crash service. JavaScript syntax and graph logic were checked separately. Provider integration tests use simulated responses.

## Running and rolling back

Extract the full ZIP into a new directory and open `Open_Folio.cmd`. The default is port 7864 and a database inside that copy. To evaluate an existing workspace, run `python folio_backup.py NEW_DATABASE --source EXISTING_DATABASE`, then set `ATLAS_DB` to the snapshot and `ATLAS_PORT` to an unused local port before starting the launcher. Preserve the original installation and its companion files for rollback. When a workspace uses external processed artifacts, copy those alongside the snapshot before testing those features.

## Remaining release risks

| Priority | Issue | Acceptance check |
| --- | --- | --- |
| High | Real provider latency, streaming and failure recovery depend on the installed model and machine | Run a general question, a follow-up, a cited query, and an interruption through the actual browser and selected model. |
| High | Concurrency and resource exhaustion under sustained load remain unmeasured | Run simultaneous imports and searches with the intended corpus size, record p95 latency, peak process memory and SQLite lock failures, and exercise low-disk recovery. |
| High for shared deployments | The built-in server assumes a single local user. Loopback and workspace filtering do not provide accounts, tenant authorization or per-user quotas. | Define a deployment model, implement identity and authorization, and verify isolation before any shared network rollout. |
| Medium | Filename ambiguity, OCR noise and inferred graph edges affect academic accuracy | Label representative exam questions with correct pages and expected evidence. Measure section completeness, recall, and answer fidelity across subjects. |
| Medium | Client retries can duplicate a committed turn | Add persisted request IDs and test simultaneous retries, disconnect-after-commit and replay. |
| Medium | Browser memory, canvas behavior and accessibility need interactive validation | Exercise repeated graph mounting, keyboard navigation, high-degree graphs, small windows and a long scrolling chat session. |
