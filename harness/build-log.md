# Build and verification log

## Phase 00 planning and documentation

The original planning review checked the roadmap order, architecture decisions, and requirement traceability. Python 3.12.12 was verified through uv. The shell defaulted to 3.11, and Docker Engine access from this environment could not be verified.

## Local knowledge workspace

Shipped a FastAPI app that runs on this computer with SQLite. It supports local accounts, private workspaces, document ingestion and original versions, BM25 retrieval, quoted answers and citations, source comparison, and conversation history. See the [local runtime decision](../docs/adr/0007-local-runtime.md) for the implementation tradeoff.

| Check | Observed result |
| --- | --- |
| Clean dependency install | The pinned runtime and test dependencies installed into a fresh Python 3.12.12 virtual environment. `python -m pip check` reported no broken requirements. |
| API regressions | `python -m pytest -q` passed all five tests on Python 3.11 and 3.12. Coverage includes account isolation, versions, citations and revocation, comparison, abstention, malformed uploads, PDF, Word, PowerPoint, and HTML. |
| Browser smoke test | Chrome passed account creation, workspace creation, upload, search, citation expansion, exact original download, reload, narrow viewport overflow check, deletion, and sign-out. This used a temporary database. |
| Static checks | `ruff check nexus tests`, `node --check nexus/static/app.js`, and Python compilation passed. |
| Local startup | The installed app on port 8765 returned its homepage and a healthy API response. |

Docker engine access remained unavailable from the development session. Hosted deployment, shared workspace roles, semantic retrieval, model synthesis, and agent workflows remain in the [roadmap](../PLANS.md).

## Workspace UI and local access

The app now opens directly to a local workspace. The interface separates sources from the conversation, shows citations inline, and collapses the source panel behind a button on small screens. The reference patterns were source browsing and citations in [Gemini Notebook](https://support.google.com/gemininotebook/answer/16179559?hl=en) and compact navigation in [Notion](https://www.notion.com/product) and [Linear](https://linear.app/).

Removed the sign-in routes and credential helper, the obsolete phase plan and prompt files, generated caches, and the temporary dependency verification environment. Kept regression coverage for uploads, source versions, citations, workspace boundaries, and legacy data migration.

Seven regressions passed on Python 3.12. Chrome passed direct workspace entry, workspace creation, upload, source citations, exact version download, reload, and mobile source controls and deletion. After starting the updated app with the existing database, the live API returned the original workspace, one uploaded source, and four conversation entries without sign-in.

## Evaluation Lab baseline

Added a local lab with 18 labeled questions and 16 synthetic passages. It runs the app's BM25 retriever and displays aggregate metrics, per-question rankings, expected passages, and misses. JSON export records the dataset and retriever fingerprints. The run uses no workspace data.

On this development fixture, BM25 found labeled evidence for eight of 14 answerable questions and correctly returned nothing on two of four questions without evidence. Recall@3 was 57.1%, Precision@3 was 23.8%, and MRR@3 and nDCG@3 were both 0.571. All six paraphrases missed their labeled passages. These results describe this fixture.

Eight regression tests passed. Chrome verified navigation, running the benchmark, filtering, expanding evidence, JSON export, and mobile layout.

## Local semantic and hybrid retrieval

Added optional CPU inference with the pinned English BGE model, exact cosine search over local passage vectors, and reciprocal rank fusion of the keyword and semantic rankings. The app opens full supporting passages for semantic and hybrid results and records the selected method with the conversation. The Evaluation Lab compares all three methods on the original development fixture.

| Method | Recall@3 | Paraphrases with expected evidence | Correct abstentions | Median search on the live benchmark |
| --- | ---: | ---: | ---: | ---: |
| Keyword (BM25) | 57.1% | 0/6 | 2/4 | 0.17 ms |
| Semantic | 71.4% | 2/6 | 4/4 | 8.37 ms |
| Hybrid | 71.4% | 2/6 | 2/4 | 7.25 ms |

All three methods found the expected evidence for the six literal-match questions. The benchmark is a small development set and the timing excludes initial model loading and passage indexing. Keyword remains the default while broader validation is pending.

Ten integration tests passed. Chrome verified semantic search on uploaded text, comparison, method inspection, export, history, and mobile layout. The restarted service returned all three retrieval methods and the existing conversation history.

## Reranking and separate validation

Added a local cross-encoder reranker and a second synthetic retrieval fixture with 16 questions on a different corpus. Reranked hybrid raised recall from 71.4% to 78.6% relative to hybrid on the 18-question development set. On the separate validation set, the restarted local service measured:

| Method | Recall@3 | Correct abstentions | Median search |
| --- | ---: | ---: | ---: |
| Keyword | 66.7% | 2/4 | 0.17 ms |
| Semantic | 75.0% | 4/4 | 9.47 ms |
| Hybrid | 83.3% | 2/4 | 9.66 ms |
| Reranked hybrid | 75.0% | 3/4 | 36.72 ms |

The result supports leaving reranked hybrid selectable while broader validation is pending. The measurements exclude model loading and passage indexing.

Ten regressions passed with model downloads disabled. Chrome verified the new workspace strategy, both benchmark datasets, per-method inspection, and JSON export. The live service returned all four methods and the existing conversation history. Consolidated duplicate goals and the obsolete setup assessment into the remaining docs, removed duplicate page assertions, and verified the remaining local documentation links.

## Evidence context and budgets

Added ranked whole-passage packing with three evidence sizes and stable reference labels. The packer measures the complete serialized evidence packet and records which candidates fit. The inspector reloads the references and current passage availability from the same workspace. Existing exchanges remain readable.

Eleven regressions passed. Chrome verified the local WordPiece token count against the serialized payload, the compact limit and omission display, reload, mobile layout, and source deletion. The byte fallback and cross-workspace restrictions were verified separately in integration tests. The restarted service served the evidence controls and loaded the existing conversation history.

## Grounded answer generation

Added a local Qwen2.5 adapter and **Grounded answer** in the conversation. The adapter counts the exact prompt tokens using the generation runtime, reserves output space, and validates each draft's reference and supporting quote before displaying it. The app keeps quoted evidence available for abstentions and failed validation. Generated statements are tied to their cited chunks and are hidden if a cited source is deleted.

Twelve regression tests passed, including rejection of a fabricated numeric value and claim revocation. Chrome verified a real model answer, clickable evidence, an unsupported question, reload, source deletion, and mobile layout. Four additional synthetic probes produced one direct answer, a two-source comparison, no generated claim for an unsupported phone number, and the correct value from a passage containing instruction-like text. These probes do not measure general answer accuracy. The live app reported the model ready and loaded the existing conversations.

## Separate conversations and follow-ups

Added named conversations and thread-scoped history. The migration attached all six existing messages to their main conversations. The resolver uses earlier questions from the active thread to resolve short follow-ups and skips context whose leading source was removed or superseded. Answers still cite selected passages.

Thirteen regression tests passed. Chrome verified a real generated follow-up, a clarification in a separate conversation, rename, reload, mobile layout, and thread deletion while preserving sources and main history.

## Saved evidence, conversation recaps, and runtime cleanup

Removed 28 unused console and benchmark components from the bundled inference runtime, recovering 16.1 MiB. Fresh setup now performs the same cleanup. A fresh process loaded the existing model and generated a cited answer with the remaining server components.

Added workspace-wide saved passages with editable notes and exact source versions. Conversation recaps show recent questions and currently available cited excerpts. The app marks saved passages from older versions and removes saved entries when their source is deleted.

Fourteen regression tests passed. Chrome verified saving and editing a note, reload, access from another conversation in the same workspace, recap navigation, older source versions, deletion, and mobile layout. The restarted service read the six existing messages and reported local generation available.

## Local milestone audit

Reran 14 regressions, static checks, both live retrieval benchmarks, and a Chrome workflow using a temporary workspace. The live app and model were available. SQLite's quick check returned ok and its foreign-key check found no violations. The existing workspace returned one source and six previous questions.

Five of six synthetic generation probes behaved as expected. Direct, follow-up, and two-source answers included the expected facts, and neither unsupported question produced a generated claim. The semantic paraphrase retrieved the right source and produced a valid draft, but the relevance reranker rejected the short supporting quote. The app showed the retrieved evidence. This is a specific false rejection to cover in answer evaluation before changing the verifier.

## Context for short supporting quotes

The verifier now checks the full cited passage when an exact quote falls below the relevance cutoff. The passage must reach a minimum score, and removing the quote must lower the score by a minimum margin while leaving the remaining text below the relevance cutoff. Exact quotes and numeric values still pass their existing checks.

Fifteen regression tests and static checks passed. In a temporary workspace, the local models answered the original paraphrase and the direct question with the exact 14-day citation. The unsupported telephone question produced no claim. The installed reranker also rejected a deliberately unrelated quote from a passage containing the correct fact. After restart, the live app served the workspace page, loaded the existing workspace, and reported the local model ready.

## Responsive workspace redesign

Added a conversation list and a bottom question composer with attachments and search settings. The right panel opens citations directly and holds saved passages and the conversation recap. At narrow widths it opens as a drawer. The workspace and Evaluation Lab share their navigation and visual styles.

Fifteen regression tests and static checks passed. Edge verified document upload, creating and renaming a conversation, keyboard submission, a real local answer, citation inspection, evidence limits, saving a note and reloading it, keyboard tab navigation, and a four-method Evaluation Lab run. Mobile browser checks covered both drawers, Escape and focus restoration, and layout widths from 320 to 1,440 pixels. The running app served both redesigned pages and reported the local model available.

## Workspace navigation

Added the nine-section sidebar from the design reference, with a charcoal background and teal active state. Knowledge Base now has its own source manager, Overview reports workspace counts, and Settings links to chat search controls. The four planned workspaces show their status, and Evaluation Lab shares the sidebar.

All 15 regression tests and static checks passed. Edge verified all nine links, navigation history, document upload, a local cited answer, the four-method benchmark, and mobile drawer behavior from 320 to 1,360 pixels. The live app served the new sidebar.

## Bounded adaptive retrieval

Added an optional adaptive retriever that uses resolved conversation context and runs at most one retry. The retry uses a compact rewrite to find additional candidates and checks them against the original question. The Evidence panel records the reason for the retry, the rewrite, and the number of additional passages checked. The Evaluation Lab reports and exports retry counts.

On the 18-question development set, adaptive and reranked hybrid both had 78.6% recall at three and 3/4 correct abstentions. Adaptive retried 9 questions and had a median of 43.03 ms versus 35.23 ms. On the 16-question validation set both had 75.0% recall and 3/4 correct abstentions. Adaptive retried 7 questions and had a median of 45.62 ms versus 38.74 ms. Three additional synthetic comparisons put 26 similar passages in one source and the answer in another. Adaptive recovered the omitted source in all three using the local models. Those constructed comparisons supplement the fixed fixtures. Keyword remains the default.

Sixteen regression tests and static checks passed. Edge verified a direct answer and a follow-up using the local model, no generated claim for an unsupported question, the retry trace after reload, and the five-method comparison and JSON export. The restarted app loaded the existing workspace IDs and completed the live validation run.

## Knowledge Graph Explorer

Added a workspace graph of documents, named mentions, and directional links from supported English relationship patterns. Each link retains a chunk and character range. The explorer provides search, filters, a clickable map, a paginated connection list and supporting passages, exact source-version downloads, and a handoff to an AI Chat draft.

Eighteen regression tests and static checks passed. The tests cover exact Unicode offsets, active and passive relationship forms, unsupported statements, workspace boundaries, existing-source backfill, source replacement, and deletion. Edge verified the graph on desktop and mobile, including browsing, citation expansion, downloading the cited version, and chat handoff. The live app indexed all nine existing workspace documents and reported the local model available.

## Local workspaces, hosted model, and durable jobs

The local Qwen model remains the default. OpenAI GPT-6.2 Sol is the only hosted choice, including for opt-in visual extraction. Model calls use structured output and a durable spending ledger. Two real Sol probes used synthetic inputs and passed exact-citation and visual-ingestion checks. Their combined app-accounted estimate was USD 0.0028. No workspace content was used for those probes.

AI Chat now streams progress and verified claims. Deep Research persists a bounded specialist workflow, citations, potential disagreements, and exportable reports. Agent Monitor shows the run trace and token and latency metrics. Data Analysis profiles datasets, visualizes distributions, and previews source code. Evaluation Lab runs a six-case grounded-answer benchmark. The optional MCP server passed an actual stdio handshake, source search, and a cross-workspace denial check.

Knowledge Base now queues uploads durably and shows processing, cancellation, and eligible retries. Twenty-two regression tests and static checks passed. Edge verified uploads, streamed chat, reports and trace inspection, dataset profiling, code inspection, and the answer benchmark. The local Docker engine did not respond to verification, so isolated Python execution still needs an engine-backed acceptance run. Shared identity, production infrastructure, and remote CI verification remain open.

## Explanatory excerpts for topic questions

An overview about scalable computing exposed a fallback that displayed only a matching slide title. Keyword excerpts now include nearby explanatory text when the best match is a heading. The answer verifier drops unsupported statements individually and filters title-only findings on overview requests. Full semantic passages remain available.

Twenty-three regression tests and static checks passed. A local replay of the reported question still yielded no verified generated claim. The new fallback returned a verbatim excerpt that included the explanation of system availability. The check used the existing saved evidence with the local model and did not write a new exchange.

## Sidebar conversation deletion

Added a trash button beside each named conversation using the existing confirmation and delete endpoint. Edge verified cancellation and deletion on desktop and mobile, keeping the active thread when another is deleted and selecting the main thread when the active one is deleted. All 23 regression tests passed. The live app serves the updated sidebar.

## README and local setup

Updated the README with Windows setup, model choices and privacy, workspace guides, configuration, troubleshooting, and remaining work. The semantic requirements now resolve with the shared Pillow pin. Cached embeddings are keyed by the installed FastEmbed version so vectors from different versions stay separate.

All 23 regression tests, Ruff checks, and README file-link checks passed. A dependency dry run resolved the development, MCP, and semantic requirements together on Windows with Python 3.11. A temporary FastEmbed 0.9.1 install passed local embedding, hybrid retrieval, reranking, and adaptive retrieval smoke checks with the existing model assets.

## Workspace UI refresh

Refined the shared sidebar, chat composer, citation drawer, workspace pages, and Evaluation Lab with consistent typography, colors, controls, and spacing. Overview now links directly to all seven workspaces. Changes to navigation code are limited to rendering icons.

All 23 regression tests, Ruff, and JavaScript syntax checks passed. Edge tested synthetic uploads and original downloads, chat and citation access, keyboard tab navigation, conversation deletion, CSV analysis, and the validation benchmark and export in a temporary workspace. All routes fit at 320, 390, 768, 1024, and 1180 pixels wide, and desktop and mobile captures received visual review. The benchmark used local tools. A full accessibility audit and other browser engines remain unverified.

## General conversation in AI Chat

The existing composer handles greetings, general model replies, and questions about workspace sources. Recent general chat turns stay scoped to the active conversation. Source requests retain citations and abstain when evidence is missing. Existing API callers retain their source-first behavior unless they opt into automatic routing.

All 24 regression tests, Ruff, and the JavaScript syntax check passed. Edge with the local Qwen model answered a general question and recalled a name after reload in a temporary workspace. The same composer showed cited evidence for a document question and abstained on an unsupported one. Hosted chat was verified with a mock. The first restart attempt failed to resolve a unique Python command. The corrected restart loaded the chat schema and verified the existing workspaces, local model availability, and hosted budget settings.

## Research run deletion

Deep Research now gives each finished run a Delete button with confirmation. Deleting the run removes its saved report, citations, and execution trace. Queued and running jobs remain protected.

All 25 regression tests, Ruff, and the JavaScript syntax check passed. Edge verified dismissing the confirmation, deleting selected and unselected finished runs, updating Agent Monitor, and restoring keyboard focus on mobile. The live server loaded the new route with the same workspaces and model settings. All deletion tests used temporary workspaces.

## Local capacity and evaluation baseline

The repeatable capacity script used a disposable database and 100 synthetic TXT files with 3,000 passages. Background ingestion took 6.95 seconds. At capacity, keyword search took 385 ms median and 467 ms p95. The first hybrid request took 176.2 seconds to build embeddings. Cached hybrid search took 160 ms median and 188 ms p95. The boundary checks covered the per-upload byte and text limits, workspace source and passage limits, and 64 MiB of retained originals.

All five retrieval methods ran against the 16-question validation set. Hybrid had the highest recall@3 at 83.3%, and semantic search correctly abstained on all four unsupported cases. Qwen passed four of six fixed-evidence answer cases and failed the comparison and false-premise cases. The evaluation used local models and fictional data. Concurrent load, large real documents, and OpenAI inference were outside this run.

A keyword-only repeat passed the same boundary checks. At 100 files, ingestion took 4.74 seconds and keyword search took 137 ms median and 156 ms p95. All 25 regression tests and Ruff checks passed.

## Workspace overview dashboard

Overview shows source, passage, conversation, and saved passage counts for the selected workspace. It links to the latest versions of the four most recently indexed files and describes the seven workspace tools. The dashboard uses the app's existing workspace data and download routes.

Edge verified empty and populated workspaces, current counts after upload, latest-version downloads, navigation, and workspace switching in a temporary database. The layout fit at 320, 390, 720, 1024, and 1440 pixels. All 25 regression tests and the JavaScript syntax check passed.

## Source-scoped analysis chat and settings

Data Analysis places the selected source and its profile above the conversation. The assistant computes dataset summaries, missing values, grouped statistics, monthly trends, correlations, and IQR outliers. Follow-ups reuse the preceding calculation within the same dataset version. Custom Python drafts use schema metadata, stay in the selected source's conversation, and enter isolated execution only through the editor's Run Python action.

Settings now reports model availability, the hosted budget, retrieval methods, sandbox configuration, and workspace limits from the running server. All 26 regression tests, Ruff, and JavaScript syntax checks passed. Edge verified source-first layout, real calculations, follow-ups, source switching, and a Python draft generated by local Qwen. A regression test verified the execution handoff with a stubbed sandbox. The live server loaded the update with the same workspaces and model settings. The Docker engine did not respond and the live app has no sandbox image configured, so real container execution remains unverified.

## Optional MCP gateway and retrieval tools

Added hybrid search and batch passage retrieval to the local workspace MCP server. Added a separate stdio client for operator-configured, allowlisted read-only tools. It records connector, tool, outcome, and duration on stderr. The integration guide records the proposed catalog, candidate providers, and future specialist routing.

All 28 regression tests and Ruff checks passed. Real stdio checks covered hybrid retrieval, passage retrieval, cross-workspace denial, allowlist and annotation enforcement, and a connector timeout. A CLI smoke test covered PowerShell-style UTF-8 configuration, JSON stdin, discovery, successful tool execution, and metadata-only audit output. The Windows MCP process initializes native numerics before opening stdio. All MCP calls used temporary synthetic workspaces. External provider execution and automatic agent routing remain pending.

## End-to-end local project audit

All 28 regression tests, Ruff, JavaScript syntax checks, and 44 relative documentation links passed. The running server reported healthy, the local model and five retrieval methods were ready, and the live SQLite database passed integrity and foreign-key checks. GitHub Actions passed for the latest pushed commit, `5facca0`. The working tree was checked locally.

Edge verified all seven workspace flows using a temporary database. Checks covered queued uploads and exact downloads, conversational follow-ups and saved citations, a local research run and its trace, report export and deletion, graph connections and supporting passages, computed analysis and Qwen Python drafts, and both Evaluation Lab exports. Settings and mobile routes passed. The local answer benchmark passed four of six cases. A fresh stdio probe called all seven MCP tools and confirmed workspace isolation. A separate capacity run again accepted 100 synthetic files and 3,000 passages and passed the documented file and storage boundary checks.

Poppler rendered a synthetic PDF and image encoding passed. OpenAI configuration was detected, and this audit used local models and mocked hosted requests. Docker did not respond, and the app had no configured Python sandbox image. Live hosted inference, Docker execution, external MCP providers, and production load were outside the verified baseline.

The README review matched its MCP tool table against all seven server registrations and checked its 12 local file links. Both MCP integration tests passed again. GitHub Actions passed for the latest pushed audit commit, `a2f7497`.
