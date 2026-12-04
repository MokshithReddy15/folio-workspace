# Folio · Independent engineering review

**Request to the reviewer.** Please challenge the original design as well as the implementation. Where did we first lose information needed to answer a user’s question? Which relationships deserve to exist in this graph? Find issues we have missed. For each major finding, return a minimal reproduction, the first failing stage, impact, proposed change, and a test that distinguishes a real improvement from a nicer-looking screen.

**Product goal.** A person uploads their own documents and asks a natural question. Folio should synthesize an answer from the right passages, let them inspect the source of each claim, explain gaps, and show meaningful links across documents. The shared engine should support a course, codebase, research collection or business workspace through domain-specific metadata and evaluation. A course is the first failure case here. A student should be able to follow a syllabus topic into the lecture that teaches it, the tutorial exercise that practices it and the dated exam question that tests it.

**Snapshot.** 3 December 2026. Runnable single-user Python/SQLite application with its current launchers, user interface, architecture proposal, tests and synthetic evidence. The production code is preserved for evaluation. Private databases, original uploads, chat transcripts, credentials, browser screenshots, caches and earlier distribution archives are excluded. Field observations below are summarized from the supplied screenshots and read-only checks on the local databases. The expert can reproduce the synthetic tests independently. Replaying the exact academic corpus requires separately authorized documents.

## Three failures from actual use

| Priority and symptom | Evidence and first likely failure | Expected behavior and reproduction |
|---|---|---|
| High · Tutorial files look like the center of the course | The updated database contains 11 Ready sources, 299 passages, zero stored vectors and 791 edges. Every edge is labeled `mentions`. The first 180 records contain 25 mentions from three tutorials, 134 from one lecture PDF and 21 from an assignment. The handout has 368 edges overall and zero in that slice. The lesson plan has 30 overall. The screenshot displays 40 of 56 loaded nodes. Selecting a tutorial separately narrows the view to that node and its neighbors. | Import a practice sheet full of uppercase headings before a handout, lecture, and exam. Inspect both the overview and a selected neighborhood. Reverse import order in a fresh workspace. Users should find the same meaningful topic-to-source paths in either order. Include sources with no extracted semantic edges in coverage diagnostics. |
| High · Chat gives snippets or UNKNOWN | Two observed answers, “2025 part b questions” and “the hardest question out of all,” have mode OpenRouter and text UNKNOWN. These are accepted model abstentions. The interface displays every retrieved candidate underneath. Independently, provider failure, disabled generation or invalid citations can return literal excerpts. These are different failure paths. No inspected source filename clearly identifies a 2025 exam. Presence of the actual paper or questions inside other files remains unverified. | Run with and without a dated exam containing a labeled Part B. With it, enumerate questions, preserve numbering and cite the pages. Without it, explain which paper is missing. For “hardest,” clarify the comparison set and difficulty criterion, or rank a defined set with a stated rubric. A six-passage sample cannot establish a corpus-wide superlative. |
| Medium · “hi” or “hey” gets an evidence error | Screenshot and stored “hi” record show Evidence search and a no-match response. In `app.py:543`, every turn goes through retrieval. At line 558 a model call requires at least one passage. An empty result therefore bypasses generation even if a provider works. | Send “hi” in both an empty and populated workspace. Expect a brief greeting and an invitation to ask about the documents. Then send “Hi, list the 2025 Part B questions” and verify the substantive question still reaches retrieval. |

## Findings that affect the design

1. **What a graph edge means is undefined across domains.** At `app.py:67`, uppercase tokens and identifiers create an empty-subject mention. At `static/graph.js:39`, the client substitutes the filename for that subject. Thus AND, BOUNDARY and a real course code can all look like equally important knowledge. The observed BOUNDAR/BOUNDARY pair illustrates duplicate surface forms. Its origin in OCR versus source text is unverified. Optional model extraction checks a supporting quote for endpoint names but does not verify the relationship itself. Preserve mentions as provenance. Add canonical concepts, explicit document roles and evidence-bearing typed links such as teaches, practices and assesses. Do not designate one handout as universally authoritative.
2. **Information can be lost before model selection matters.** PDF text/OCR becomes page text, DOCX becomes paragraphs and spreadsheets become rows. Long units then split by character count. A Part B heading and its questions can land in different passages. Mathematical notation, tables, numbering and reading order need ground truth. A Ready badge indicates some text was extracted. It does not measure coverage or legibility.
3. **Candidate ranking and task planning are coupled.** `app.py:367–410` combines OR keyword search, optional embeddings, graph expansion and an identifier bridge from a single top lexical hit. It returns six passages. No dedicated year/section/source-role constraint, completeness check or collection-wide ranking path is present. Broad questions and enumerations need different evidence budgets from single-fact lookups. OpenRouter enables chat generation only. It did not populate the 299 missing vectors.
4. **Answer verification stops at citation syntax.** At `app.py:568` any in-range citations or a standalone UNKNOWN can pass. A correct number can refer to an irrelevant passage. At `static/app.js:42` all retrieved references appear on every answer, including abstentions. Store retrieved, supplied-to-model and actually cited passage IDs separately. Evaluate support at claim level and show a specific reason for abstention or excerpt fallback.
5. **Conversation state is too shallow.** A handful of pronouns cause the previous question to be appended. The previous answer, selected paper, subject and section are not maintained as explicit state. “Out of all” does not trigger that follow-up rule. Distinguish an ambiguous follow-up from an unanswerable factual request.
6. **The baseline optimizes for a different workload.** Distinctive IDs and tiny two-document joins work well on synthetic fixtures. There is no scored course benchmark for date selection, multipart questions, noisy scans, long explanations, graph usefulness or greetings. Establish representative tasks before choosing another model, embedding store or graph database.
7. **Deployment and data identity are ambiguous.** The two launchers use different default ports/databases. The original database in this inspection had zero sources. The updated one had eleven. A healthy old instance can pass the basic readiness check. A second URL is not a migration. Show the active build and database identity and provide one predictable launcher with an explicit workspace selector.

## File-by-file review

The table covers every shipped application, script, test, document and fixture. Entries identify a concrete concern or the boundary of what that file verifies. Synthetic output files are data, not independent evidence of live answer accuracy.

| File | Review finding or verification gap |
|---|---|
| app.py | Ingestion, search, storage policy and answer orchestration share one module. See findings 1–5. Semantic search scans and decodes stored vectors per question. History checks multiple references per message. Measure latency as passage and history counts grow. |
| ingest.py | Page, paragraph, slide and row locators support inspection. PDF layout and math structure are flattened. PPTX slide filenames are sorted as strings, so slide10 can precede slide2. XLSX assumes the first iterated row provides headings. Test merged cells and multi-row handout headers. |
| chat_provider.py | Workspace key selects the free router. The requested router name does not record which underlying model answered. The connection check accepts nonempty content. Model availability and grounded synthesis need separate checks. |
| launch_folio.py | Readiness checks a title and workspace list without confirming the settings route or build. Browser launch return value is ignored. Verify from a fresh extraction and a separate browser process. |
| Open_Folio.cmd | Import checks can pass with an incompatible installed package version. Dependency installation on first launch also depends on network availability. Exercise clean and preconfigured Windows machines. |
| Open_Folio_Settings.cmd | Explicitly switches to port 7875 and a different SQLite filename. A new install can open an empty workspace even when the original database has content. |
| ocr.ps1 | Uses Windows user-profile OCR languages and emits lines of text. No explicit diagnostic for a missing language engine, word confidence or equation structure. |
| folio_backup.py | Validates SQLite integrity and publishes with a hard link. A previous run in this workspace failed at link creation with Windows access denied. Test a supported fallback that preserves exclusive destination creation. |
| static/app.js | Mode and references render, but candidate chips look like cited evidence. Navigation changes the internal tab without updating the URL. The screenshots show Chat or Graph under a settings URL. |
| static/graph.js | Ranks visible nodes by degree in the loaded slice; repeated evidence contributes to degree. Focus filters that slice locally. Test a neighborhood with edges beyond the first page. |
| static/source_reader.js | Search and incremental loading inspect indexed passages. Its previews alone cannot establish whether an entire source or exam section was extracted correctly. |
| static/style.css | Graph labels truncate/overlap in a dense neighborhood. High-degree labels compete in the same area. Test at narrow widths and with long, similar filenames. |
| templates/index.html | Local workspace badge describes storage but appears even with hosted chat. Surface the active generation mode near the composer. |
| requirements.txt | Several dependencies have version ranges. There is no fully pinned deployment environment. Optional reranker and external OCR/model prerequisites need separate validation. |
| README.md | Useful run and evaluation commands. Bring the two launcher/database defaults and session-scoped key lifecycle together in one startup walkthrough. |
| Knowledge_Workspace_Architecture.md | Target design includes claim verification, users/roles and independent workers. Review those as proposed capabilities and require evidence before marking them shipped. |
| benchmark_retrieval.py | Seven deterministic cases cover useful routes and an absent topic. No dated multi-section documents or import-order permutations. |
| evaluate_corpus.py | Five domains reuse a brief/register pattern. Complete retrieval compares filenames; many distinct passages from a long PDF can share one name. Exact short-answer scoring does not grade explanations. |
| check_answers.py | Two-case supplier/lot check uses a disposable workspace and can call a real provider. It is a smoke test with a narrow wording heuristic. |
| test_workspace.py | Exercises scope, revisions, OCR and formats. Direct assignment to the module database path without restoration can leave later tests pointing at a removed temporary folder. |
| test_backend_safety.py | Covers import rollback, retry and approval behavior. Simulated TIFF OCR checks frame handling, not recognition quality. |
| test_backup.py | Tests restoration, integrity and destination protection. Add a hard-link-denied regression using the supported fallback once designed. |
| test_evaluate_corpus.py | Protects exact-value and citation-index grading; a well-supported explanatory answer can still fail the short-answer contract. |
| test_graph_search.py | Checks search beyond edge 180 and approval scope. No assertion about overview representativeness or semantic usefulness. |
| test_import_structure.py | Verifies Markdown headings and notebook cell sources. Add equivalent section-boundary cases for exam PDFs and workbooks. |
| test_provider.py | Simulated HTTP covers request composition and provider errors. A passing synthetic completion does not establish live model quality. |
| test_retrieval.py | Useful identifier joins, visibility and ranking fallbacks. Add common academic terms, plausible distractors and wrong-year candidates. |
| test_source_reader.py | Checks pagination/filtering and visibility. Still needs browser tests comparing source excerpts to original page layout. |
| test_workspace_keys.py | Tests replace/remove/isolate with a mocked free-provider response. Add concurrent requests across workspaces and a visible restart/reset test. |
| Folio_Test_Run/accounts-brief.md, accounts-register.csv | One identifier and one numeric row. No restatement, units or conflicting reporting dates. |
| Folio_Test_Run/education-brief.md, education-register.csv | Project and team lookup. No syllabus, lecture content or exam sections. |
| Folio_Test_Run/maintenance-brief.md, maintenance-register.csv | Unique identifier makes joining straightforward. No competing work orders or versions. |
| Folio_Test_Run/research-brief.md, research-register.csv | Does not exercise methods, competing findings or long papers. |
| Folio_Test_Run/software-brief.md, software-register.csv | Validates the Silver Compiler ID join. No repository symbols or implementations. |
| Folio_Test_Run/results.json | Per-question evidence-mode output for 30 questions. Candidate filenames cannot establish claim support. |
| Folio_Test_Run/summary.json | Records 25/25 eligible questions with complete expected sources in the first five and zero generated answers. Model accuracy is unmeasured. |

## Reproduce and evaluate

Extract the entire ZIP to a new directory. From that directory run the following with Python 3.11+ and an OCR engine available for the scanned-document tests.

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -v
python benchmark_retrieval.py
python evaluate_corpus.py --output expert-eval
```

Review-day replay: 37 unit/integration tests passed, the separate retrieval checks passed 7/7, and the 30-question offline evaluation again found all required filenames for 25/25 eligible cases. It returned zero generated answers. The OpenAI output printed during the unit suite comes from a mock. The two recorded OpenRouter abstentions on the user's course workspace are field evidence, separate from that benchmark.

Start with `Open_Folio.cmd` in a fresh directory for a clean database. To compare live generation locally, configure Ollama and run `python evaluate_corpus.py --local --output expert-local`. The optional `--live-free` route prompts for the reviewer’s own key and uses synthetic documents. Record provider, model if available, timing, candidate passages and answer. Repeat across provider failures and fresh workspaces.

## Next plan and requested expert decisions

| Order | Work and decision | Proposed acceptance test |
|---|---|---|
| 1 | Instrument the pipeline and label a small, shareable replica of the real course workload. Include a handout, lecture, tutorial and both 2024 and 2025 papers; label expected document, page, question number and answer before testing. | For every miss identify import, parsing, metadata, retrieval, generation, citation or presentation as the first failing stage. Include a missing-paper control. |
| 2 | Recover document roles, dates, unit headings, section boundaries, question numbers and neighboring pages. Preserve uncertain metadata and allow correction. | All annotated Part B questions come from the correct paper, in order, with no Part A items. Repeat with a scanned and a text PDF. |
| 3 | Route greetings, factual lookups, enumerations, comparisons and ambiguous follow-ups separately. Distinguish unavailable provider, insufficient evidence and model abstention in the UI. | Greeting sends no document text externally. Mixed greeting/query works. “Hardest” states scope and rubric or asks a focused question. Every cited claim opens supporting text. |
| 4 | Evaluate typed evidence-backed graph edges, alias resolution, role-balanced overview and on-demand full neighborhoods. Review a random sample of edges with a human. | Compare against lexical and hybrid retrieval without graph expansion on identical documents. Report coverage by source role, edge precision, passage recall, latency and regressions after shuffling imports. |
| 5 | Establish operating limits and recovery behavior before expanding to shared deployments. Decide which local-only assumptions need a new access model. | Demonstrate one persistent workspace across restart, restoration to a fresh directory, restricted-source visibility, provider outage behavior and repeatable install. Measure elapsed time and peak memory with a realistic library. |

**Please return:** ranked issues with evidence; fixes possible within the current architecture; any decisions that require redesign; missing tests; and the smallest next release you would trust a student to use for actual exam preparation. Call out any conclusion here that the evidence contradicts.
