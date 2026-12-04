# General-purpose knowledge workspace
## Architecture and delivery plan · Design v1

**Product goal.** A team can upload its material, ask a question in chat, open the exact evidence behind an answer, and explore how that evidence connects across sources. Each workspace controls its sources, vocabulary, instructions, rules, users and model-processing policy. Personal projects, education, company operations, code, research, financial reporting and audit are first-class use cases. Legal, healthcare and urban planning can use the same document research facilities. Clinical decisions, jurisdiction-specific legal conclusions and geospatial computation each require a separately validated application.

## 1. Product surfaces

| Surface | Main workflow |
|---|---|
| Chat | Select workspace and sources, ask a question, stream the answer, inspect claim-level citations, view evidence for each step, and ask follow-ups. Show source dates and report conflicting evidence. |
| Sources | Upload files, a folder, or a repository snapshot. Inspect page-level processing, OCR confidence, searchable status, graph coverage and failures. Replace a source or remove it. |
| Reader | Jump to a page region, slide, paragraph, sheet cell, or commit and line range. Show exact excerpts beside the original. |
| Graph | Explore the workspace or just the connections supporting an answer. Filter by type, source and date. Expand neighbors on demand. Click an edge to see support, contradictory evidence and review history. |
| Settings | Separate free-text answer preferences from enforceable rules. A rule editor exposes source allowlists, dates, model permissions and citation requirements. A free-text rule outside the supported policy language is visibly marked as guidance. |
| Administration | Manage members, roles, retention, processing budgets, ingestion jobs and evaluation reports. |

## 2. System boundaries

Deploy one web application and one Python API with separate background worker processes. Keep domain modules in one repository. Separate deployment of OCR, embedding and graph workers allows independent scaling without requiring a fleet of microservices. A model gateway selects an approved embedding, reranking, extraction or answer model. Record model and prompt versions. A workspace may require local-only processing.

```mermaid
flowchart TD
    UI["Chat, sources, graph and settings"] --> API["API and workspace authorization"]
    API --> Q["Query service"]
    API --> J["Ingestion jobs"]
    J --> E["Versioned sources and evidence"]
    E --> I["Keyword and vector index"]
    E --> G["Claims and graph"]
    Q --> I
    Q --> G
    Q --> E
    Q --> A["Answer with citations"]
```

| Component | Proposed starting technology and ownership |
|---|---|
| UI | React and TypeScript with Next.js, PDF.js reader, Cytoscape.js graph view. The UI receives only authorized nodes and source excerpts. |
| API and identity | Python and FastAPI, OIDC identity provider, PostgreSQL membership and access policy records. Every request derives its workspace scope from authenticated membership. |
| Original files | S3-compatible object storage with private objects and versioned keys. A reader endpoint authorizes short-lived access. |
| Evidence and graph | PostgreSQL owns sources, passages, citations, claims, entities, edges and their provenance. Indexed adjacency tables handle bounded traversals. Add a dedicated graph projection if measured traversal workloads justify it. |
| Retrieval | OpenSearch holds BM25 and vector indexes keyed by evidence ID. Fuse results in the query service and rerank through the model gateway. Rebuild the index from the evidence store. |
| Background processing | Durable jobs with PostgreSQL-backed dispatch and leases. Workers checkpoint by source revision, page and stage. Heavy OCR workers and interactive queries use separate capacity pools. |
| Operations | Trace IDs connect uploads and answers to worker runs, index versions and model calls. Measure queue age, latency, cost, citation failures and coverage. Keep raw customer content out of routine logs. |

## 3. Evidence model

A source has many immutable revisions. Each revision owns elements such as paragraphs, tables, figures and code symbols. Each element has a stable locator within that revision. Evidence spans point to the exact material used. Search chunks may combine spans but cannot lose the mapping back to them.

| Record | Essential fields |
|---|---|
| Workspace and policy revision | Owner, membership, processing region or local mode, allowed sources, model policy, answer instructions, effective date |
| Source revision | Workspace, logical source ID, content hash, revision ID, observed date, effective dates if known, superseded revision, access policy |
| Evidence span | Revision, element type, extracted text or structured value, page and bounding box / sheet and cell / commit and line range, extraction method and quality flags |
| Entity and mention | Workspace-scoped canonical identity, aliases, type, mentions and evidence anchors. Uncertain matches remain separate pending review. |
| Claim and support | Subject, relationship, object or value, units, author or speaker, time, assertion status, evidence spans, extraction version, review state |
| Answer and feedback | User, question, settings revision, evidence IDs used, retrieval route, answer claims, citations, correction and evaluation outcome |

Treat a recommendation, decision, observation and inference as distinct claims. Preserve disagreements and historical versions. An edge may have several independent supports. Removing one support requires recalculating whether the edge remains visible and supported. Corrections supersede a claim with a recorded reason.

## 4. Ingestion and OCR

1. Authorize the upload and store its original with a hash. Validate the file type, unpack archives with resource limits, and inventory every page or source unit. Treat uploaded programs as data.
2. Use format-specific parsers. PDFs preserve reading order, headings, coordinates and tables. DOCX and slides retain sections and slide numbers. Financial sheets preserve headers, periods, currencies, formulas and displayed values. Code retains repository, commit, path, symbol and line ranges. Chats retain speaker and timestamp.
3. Use native extraction where reliable. Detect image-only and mixed pages and run OCR on the regions that need it. Store confidence and crop coordinates. Check table column alignment and numerical units. Mark unreadable regions, support retries, and expose a coverage report.
4. Chunk along section and element boundaries. Index small passages with title and section path. Retain larger parent sections and referenced tables for context expansion.
5. Publish searchable evidence, then enqueue entity and claim extraction across all processed units. Resolve aliases conservatively and create source-backed edges. Publish graph progress independently.
6. Stage new revisions before switching the active pointer. An outbox records derived-index updates. Repeated jobs use the same revision and stage key. Search validates live revision and access status in the authoritative store, including while indexes catch up.

**OCR capacity.** Support collections through resumable batches with no fixed lifetime page count in the data model. Throughput is bounded by worker capacity, storage and the workspace budget. Display page count, estimated processing cost, queue position and failed-page count before promising a commercial unlimited tier.

## 5. Answer algorithm

1. Resolve the question using visible conversation context. Retain the original question and any explicit dates, identifiers, source filters and comparison periods.
2. Apply user, workspace, source and time scope to each retrieval route. Run BM25 for exact strings and dense search for paraphrases. Initially retrieve 20 candidates per route.
3. Fuse results by reciprocal rank fusion, deduplicate evidence, and cross-encode the best 20 question–passage pairs. Select up to five diverse pieces of evidence as an initial budget. Tune these values on held-out questions.
4. Choose any additional retrieval needed. Fetch parent sections for missing context. Follow bounded graph paths for relationship questions. Perform a targeted second search when the first record reveals a new identifier. For numerical questions retrieve typed cells and run deterministic calculations recording operands, period, currency and formula. Source-code questions can use symbol references as well as text search.
5. Verify the evidence behind every hop and the user's access to it. Enforce hop, token, time and cost budgets. If coverage is incomplete, answer the documented portion and name the missing link.
6. Generate from approved evidence with workspace instructions. Validate citation existence and access programmatically. Check whether evidence supports each material claim, retaining uncertainty where semantic verification is inconclusive. Open each citation in the original reader. Store the evidence snapshot for reproducibility subject to deletion and retention policy.

**Worked example.** A pump incident identifies bearing B-17. A purchase order identifies a supplier for B-17. If several suppliers sold that part, the answer needs the lot number from the maintenance record to identify the supplier for this incident. Display all supported hops and say which fact is missing if the lot cannot be traced.

## 6. Domain extensions

| Area | Specialized evidence and retrieval | Acceptance question |
|---|---|---|
| Education | Course units, exam occurrences, dated study notes | Which repeated topics have I explicitly marked complete? |
| Code | Commits, symbols, references, change notes | Which callers use the changed function at this revision? |
| Research | Papers, study populations, methods, findings, limitations | Which studies report different outcomes under comparable conditions? |
| Finance and audit | Filing periods, tables, units, restatements, ledger references | Which cells support the reported change and does the calculation reconcile? |
| Company and personal memory | Discussions, speakers, proposed and approved decisions, dates | Who approved a change and what reason was recorded? |
| Engineering | Equipment, serial numbers, incidents and work orders | Which repair was performed on this exact unit? |
| Legal, healthcare and planning research | Jurisdiction and effective date, guideline version, or location and planning period | Which applicable source was in effect for this place and date? |

A domain extension declares parsers, metadata, entity and relation types, allowed query tools, interface fields and evaluation cases. Several extensions may coexist in one workspace. Free-text and file evidence remain searchable before an extension exists.

## 7. Access, deletion and operating requirements

- Enforce access before retrieval and before emitting citations, graph labels, previews, suggested queries, summaries or cached answers. A derived relationship is visible only when the full path has authorized supporting evidence. Scope caches by principal or equivalent access set, policy version and source revisions.
- Workspace rules cannot expand a user's permissions. User documents are untrusted inputs and cannot grant tool privileges. Run extraction in isolated workers. Make external model processing an explicit workspace setting.
- Source deletion first revokes visibility, then purges objects, passages, embeddings, graph support and cached answer excerpts under the retention policy. Test permission changes during active conversations. Document backup expiration and rehearse restore with a deletion log.
- Maintain backups of authoritative records and originals. Rebuild disposable indexes. Monitor OCR cost per page, model cost per answer, index lag and graph extraction cost. Apply per-workspace queues and budget ceilings. Surface partial processing when a limit is reached.

## 8. Build sequence and release gates

These are dependency-ordered milestones. Schedule and staffing are open until representative file sizes, corpus growth, concurrent users, local-model needs and model costs are measured.

| Milestone | Deliverable | Gate for the next stage |
|---|---|---|
| 0 · Contracts and evaluation | Evidence schema, source locator specification, permission model, initial multi-domain evaluation set and reader wireframes | At least one annotated example per starting domain, including a contradiction, missing answer and restricted source across the suite |
| 1 · Working product slice | Workspace, login, chat, settings, PDF/text upload, reader, hybrid retrieval and citations | A real upload produces a cited answer. Every citation opens the correct revision and passage. Two workspaces stay isolated. |
| 2 · Ingestion breadth | OCR, tables, spreadsheets, slides, research PDFs, code ingestion and background processing | Re-upload and interrupted-job tests pass. Every page has a terminal state or a visible pending job. Table and code locators resolve correctly. |
| 3 · Evidence graph | Claim extraction, entity resolution, contradictions, temporal history, graph explorer and source review | A user can trace a cross-file answer and correct a mistaken link. Source removal hides unsupported edges. |
| 4 · Advanced retrieval | Query routing, graph expansion, follow-up search, deterministic calculations and answer verification | Compare against the hybrid baseline per domain. Enable each route by default only where quality gains justify latency and cost. |
| 5 · Multi-domain pilot | Domain settings, shared workspaces, evaluation dashboards, cost reporting and import operations | Real users complete representative workflows in multiple domains. Investigate failures separately by source format and question type. |
| 6 · Production readiness | Load testing, recovery, deletion, model-provider failure handling, operational playbooks | Exercise outages, permission revocation, deletion, backup restore and index rebuild. Agree service and cost targets using measured pilot traffic. |

## 9. Evaluation and architecture decisions

Build a held-out set with answerable and unanswerable questions, exact identifiers, paraphrases, conflicting revisions, cross-file joins, calculations and access restrictions. Label expected evidence and acceptable answers. Run keyword-only, vector-only, hybrid, hybrid plus reranking and graph-assisted variants on the same snapshots. Record retrieval Recall@5, complete evidence-chain recovery, answer accuracy, supported-citation rate, abstention accuracy, OCR/table accuracy, p95 latency and cost. Report each domain and question class separately. Treat any cross-tenant disclosure as a release blocker.

**Decisions proposed now.** Use a modular backend with independent workers, preserve original evidence, use hybrid retrieval as the measurable baseline, and build the graph asynchronously. Test STAIR-style section selection only if manuals routinely land on the wrong subsection. Benchmark graph storage before adding another authoritative database.

**First implementation ticket.** Fix the evidence and access contracts with a digital PDF, scanned page, spreadsheet and code file. Specify locators and expected answers by hand. Implement one upload-to-citation flow and test source replacement, deletion and cross-workspace access before widening ingestion. This ticket builds the shared foundation for every domain.
