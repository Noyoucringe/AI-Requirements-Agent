# Requirements Studio

A local requirements engineering workspace for collecting mixed sources, grounding requirements in evidence and recording human review. React, TypeScript, Vite and Tailwind provide the interface. FastAPI, native MongoDB and local document and speech processors run on Windows.

## Start on Windows

Use Python 3.13, Node.js 22.18 or compatible, npm, a running native MongoDB service, FFmpeg and FFprobe, and a cached Faster Whisper Small model. The setup script creates the project virtual environment, installs the locked dependencies and creates the ignored root `.env` if needed.

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
notepad .env
```

Set `LLM_API_KEY` privately to an active Gemini key. Rotate any active key previously pasted into a brief. The supplied defaults select `gemini-3.5-flash`, native MongoDB at `mongodb://127.0.0.1:27017`, database `requirements_agent`, and CPU INT8 transcription. A server environment variable overrides the corresponding .env setting.

Start the backend and frontend in separate PowerShell terminals from the checkout.

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\backend.ps1
```

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\frontend.ps1
```

Create the sign-in account once, before opening the workspace. The command asks for the password twice without echoing it and stores only a scrypt hash in MongoDB:

```powershell
.\.venv\Scripts\python.exe -m backend.account --email you@company.com --name "Your Name"
```

Run the same command again to change the password; it also ends that account's existing sessions. Open the [local workspace](http://127.0.0.1:5173) and sign in, or open the [API documentation](http://127.0.0.1:8000/docs). Use **Settings → Test Connection** to send a small connectivity request and a synthetic structured-output request without changing the active provider, and **Save Configuration** to apply a provider to new analyses. Stop a foreground service with Ctrl+C. Restart the backend after changing server configuration. If the backend port changes, restart Vite as well.

## Generate and review

The workspace opens on the **Control Center**: project, requirement, pending and approved counts, quick actions, an action list derived from current data and a project provisioning table. **Projects** manages projects, features and releases. **Requirements Studio** contains Generate, Review, Approved and Analysis History.

1. In **Generate Requirements** (AI-Assisted Setup), select or create a project, feature and release. Generation stays disabled until all three are selected and at least one source is added.
2. Add sources in any combination: drag or browse Word, Excel, audio and video files (the kind is detected from the extension; ambiguous media such as WebM can be switched between audio and video), write text context and stakeholder notes, or select **Start talking** to record with the browser microphone. Upload limits come from the server. Recording continues while you visit other pages.
3. Select **Generate Requirements**. The processing panel follows the stages the server reports, with elapsed time, per-source status and any error. No percentage or time estimate is shown because none is measured. When the analysis completes, clarification questions appear on the right and **Review requirements** opens the result.
4. In **Review**, filter and sort the list, then inspect each requirement's description, criteria (explicit or suggested), quoted evidence, Context Alignment Score with its rubric components, assumptions, unsupported claims and questions. Approve, reject, rewrite or reevaluate. Rewriting opens a side panel comparing the original with an editable proposal; saving creates a new pending version without a score until it is reevaluated. Deletion asks for confirmation.
5. **Approved Requirements** lists frozen requirements in a table with a read-only detail panel. **Analysis History** lists every run with current requirement counts, evaluation coverage, provider, model, token usage (marked partial when the provider reported it only for some calls) and duration.

Organization Structure, Users & Roles, Enterprise Integrations, Governance & AI Policies and Security & Audit, plus the Documents, Project Briefs, Architecture and Release Plans project tabs and the connected-system imports, are labelled previews. They show no data and perform no action.

| Input | Supported content and references |
| --- | --- |
| Text | Paragraphs and offsets in text context |
| Voice and audio | Browser recordings, MP3, WAV, M4A, WebM, Ogg. Transcription retains language and timestamps |
| Word | DOCX paragraphs, headings, lists and tables in document order |
| Excel | XLSX, XLS, UTF-8 CSV. Sheet names, headings, row numbers and cell addresses |
| Video | MP4, MOV, MKV, WebM. Spoken audio and timestamps. A silent video produces an explicit error |

Documents and media are parsed locally. **Cloud inference sends extracted text and rewrite inputs to the configured provider. Use synthetic data until company authorization covers the content.** Original file uploads are temporary. MongoDB retains normalized segments, quotations and review records.

## Sign-in and sessions

Sign-in is enforced on the server. Every API route except sign-in, federated sign-in, session status and health requires a valid session; the frontend login screen is not the protection. Local email-and-password accounts are the primary method; Google sign-in through Firebase is available once an operator configures it and links it to an account. There is no registration, role model or self-service password reset, and Microsoft is marked unavailable.

- Passwords are verified against scrypt hashes with constant-time comparison. Unknown accounts take the same path and return the same message as wrong passwords.
- A successful sign-in issues a random session token in an HttpOnly, SameSite=Strict cookie. MongoDB stores only its SHA-256 digest, with an expiry (`AUTH_SESSION_HOURS`, default 8) enforced on every request and by a TTL index. Sign-out deletes the session.
- State-changing requests must carry the session's CSRF token in the `X-CSRF-Token` header. The browser holds it in memory only. Origin checks and the loopback-only host restrictions still apply.
- Failed sign-ins are throttled per email and client (`AUTH_MAX_ATTEMPTS` within `AUTH_LOCKOUT_MINUTES`) in a bounded in-memory table, which resets when the backend restarts.
- The cookie is not marked Secure because the service runs on plain HTTP over loopback. Put it behind HTTPS before any network exposure.
- **Self-registration** is off unless `AUTH_GOOGLE_SELF_REGISTRATION_ENABLED=true`. When on, a verified Google identity nobody has linked creates an ordinary **member** account: no password, no administrative rights, and an empty workspace of its own. An optional `AUTH_REGISTRATION_ALLOWLIST` of addresses or domains narrows who may register. A Google address that already belongs to a workspace account never takes it over — the owner must link it with their password.
- **Projects are owned.** Every project records the account that created it, taken from the session. Members see and may touch only their own projects and everything under them; administrators keep the whole workspace, and shared provider configuration stays administrator-only. Ownership is enforced in the server queries, so changing a project, analysis or requirement identifier in a request reaches nothing.
- Google sign-in issues exactly the same session, and only for an account that has already linked that Firebase identity with its password. No account is ever created or matched by email address, the provider is read from the verified token rather than the request, and enabling a provider in Firebase does not authorize it here. The *Account & Security* screen, in the profile menu, shows every sign-in method and links or unlinks providers after a fresh password confirmation; unlinking ends the sessions that provider issued. Password sign-in keeps working when Firebase is unconfigured or unreachable. See [Firebase authentication](docs/FIREBASE_AUTHENTICATION.md).

## Interface

The interface follows the QCOE design handover: Poppins and Montserrat served locally through Fontsource, the Ocean Wave palette, light and dark themes, Lucide icons and a collapsible sidebar that becomes a drawer below 860 px. It is designed for 1366×768 and 1440 px and adapts down to about 390 px; wide tables scroll inside their panel rather than the page. Statuses always pair colour with text, focus is visible, and motion is reduced when the system asks for it.

The Thought Frameworks logo files are company brand assets and are not in the repository. Copy the authorized PNG files (`tf-logo-white-text-192h.png`, `tf-logo-black-text-192h.png`, `tf-mark-64h.png`) into `frontend/public/brand/`, which is ignored by git. Without them the interface shows a plain text wordmark.

## Architecture and repository

```text
frontend/src/            Generate, Review, approved records, Settings, recorder, API types
backend/app/main.py      Local REST API, multipart ingestion, limits and application lifecycle
backend/app/jobs.py      Bounded queue, reusable processor process, timeout and recovery
backend/app/processors.py  Word, spreadsheet, FFprobe, FFmpeg and cached Whisper extraction
backend/app/ai.py        Chunking, inference, schema validation, evidence checks, consolidation, usage metrics
backend/app/evaluation.py  Context alignment rubric, deterministic ceilings and batch evaluation
backend/app/prompts/     Extraction, consolidation, summary, rewrite and evaluation instructions
backend/app/db.py        Async PyMongo, sequential identifiers, review, revision and evaluation storage
backend/app/schema.py    Validators, indexes, workspace organization, legacy migration, schema version
backend/app/integrity.py Read-only orphan, context, validation and index report
backend/reset_workspace.py  Operator-only backup, restore and fresh-workspace utility (dry run by default)
backend/benchmark.py     Opt-in repeated-input consistency benchmark, never run automatically
backend/tests/           Parser, provider, MongoDB, concurrency and browser integration tests
frontend/tests/          Edge browser workflow driven by pytest
samples/                 Synthetic library brief and DOCX, XLSX, XLS and CSV fixtures
scripts/                 Windows setup, startup, media fixture generation and verification
docs/                    Implementation status, DATABASE_SCHEMA.md and DATABASE_OPERATIONS.md
```

All input types produce source segments with backend identifiers. The provider returns candidate requirements with segment IDs and quotations. The service checks each quote against its segment and derives filenames and locations from local records. It flags unverifiable references, compares requirements across chunks and consolidates summaries.

One worker processes a session at a time and holds up to four waiting analyses or uploads. The UI remains responsive during transcription. If the service stops mid-job, startup marks the session failed and cleans partial requirement writes. Resubmit from the retained browser queue, or reselect the original files after a page reload.

Decisions, reevaluations and revision snapshots use atomic single-document updates. Version, event sequence and expected status protect against concurrent edits. Each requirement embeds its latest 50 events for recovery; the `requirement_revisions` collection holds the complete history and is repaired from the embedded events on read and on startup. Approved records are queried from the requirements collection. Sequential IDs can have gaps after interrupted jobs.

## Database

Startup creates the single workspace organization (`WORKSPACE_NAME`, default Thought Frameworks), applies additive legacy migrations, indexes and MongoDB `$jsonSchema` validators, and records the schema version. It never deletes data. Collections, relationships, indexes and the UI-to-collection mapping are documented in [DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md); backup, restore and fresh-workspace procedures in [DATABASE_OPERATIONS.md](docs/DATABASE_OPERATIONS.md).

```powershell
.\.venv\Scripts\python.exe -m backend.check_database
.\.venv\Scripts\python.exe -m backend.reset_workspace
```

The first reports orphaned references, invalid contexts and schema or index problems. The second is a dry run of a workspace reset; it changes nothing without `--apply` or `--new-database`, the typed database name and, for in-place clearing, a verified backup.

## Provider and speech configuration

Set `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL` and the credential together in the server configuration. Choose a model available to your account or local server. Settings can save the active model, beam size and silence filter in MongoDB. Browser clients cannot supply an endpoint or retrieve a credential.

| Provider setting | Canonical endpoint |
| --- | --- |
| groq | https://api.groq.com/openai/v1 |
| gemini | https://generativelanguage.googleapis.com/v1beta/openai/ |
| openai | https://api.openai.com/v1 |
| openrouter | https://openrouter.ai/api/v1 |
| lmstudio | http://127.0.0.1:1234/v1 for a loopback LM Studio server |
| ollama | http://127.0.0.1:11434/v1 for a loopback Ollama server |
| custom | Explicitly configured compatible HTTPS endpoint or loopback HTTP server |

Each provider can also hold its own `<PROVIDER>_API_KEY`, `<PROVIDER>_MODEL`, `<PROVIDER>_BASE_URL` and `<PROVIDER>_OUTPUT_MODE`. A provider's credential is never used for another provider. The legacy `LLM_*` variables continue to configure the provider they already select, including a `custom` entry that points at a canonical endpoint, so an existing Groq-through-custom configuration keeps working without regenerating credentials. Local inference needs no credential.

Settings lists every provider with its endpoint, whether it is cloud or local inference, and whether the server holds a credential for it. Model discovery uses the provider's own model listing and falls back to validated manual entry when a provider does not support it. The connection test reports basic connectivity and structured-output compatibility separately. Switching between already configured providers needs no `.env` change and no backend restart, and each provider remembers its own selected model. Remote endpoints must use HTTPS, local inference is restricted to loopback addresses, and browser clients can never supply an endpoint or retrieve a credential.

Every analysis stores an immutable, credential-free snapshot of the provider, model and non-secret inference settings chosen when it was submitted, so a queued analysis is never retargeted by a later settings change. Provider failures are classified into authentication, permission, model availability, endpoint availability, rate limiting, quota exhaustion, context length, truncated output, malformed output, timeout, connectivity, TLS verification and local-server categories. Transient categories retry with bounded exponential backoff and jitter, honour `Retry-After` and stop at the configured retry and time budgets. Non-retryable categories fail immediately, and switching providers always requires explicit user selection rather than automatic failover. Oversized requests are split within `LLM_SPLIT_DEPTH` while preserving segment identifiers and exact evidence references. TLS verification is always enabled and uses the Windows system trust store through Truststore, so authorized corporate HTTPS inspection works without trusting arbitrary certificates. Logs record only sanitized error categories, HTTP status, provider and model identifiers.

### Local inference with LM Studio or Ollama

Start an already installed LM Studio or Ollama server yourself and load a model; the application never installs either tool or downloads models. LM Studio listens on `http://127.0.0.1:1234/v1` and Ollama on `http://127.0.0.1:11434/v1` by default; override with `LMSTUDIO_BASE_URL` or `OLLAMA_BASE_URL` (loopback only). Open Settings, choose the local provider, and Settings reports whether the server is reachable and which models it lists. Pick a model, use Test Connection, then Save Configuration. If a model rejects `response_format`, set `LMSTUDIO_OUTPUT_MODE` or `OLLAMA_OUTPUT_MODE` to `json_schema` or `prompt`. Smaller local models often produce less reliable structured output and alignment scores than large cloud models; local inference is intended for repeated QA runs without cloud quota, not as an equivalent-quality substitute.

Set `LLM_OUTPUT_MODE` to `json_object`, `json_schema` or `prompt` according to model support. All modes use the same Pydantic validation. `LLM_RETRIES` bounds malformed-output retries. Timeout, output token budget, temperature and input chunk size are configurable. The default endpoint follows [Google's OpenAI compatibility documentation](https://ai.google.dev/gemini-api/docs/openai).

Use `WHISPER_MODEL` for a cached model name or local directory. Configure `FFMPEG_PATH` and `FFPROBE_PATH` with absolute executable paths if the commands are unavailable. Defaults and upload limits are in [.env.example](.env.example). The Windows lock pins Faster Whisper 1.2.1 and PyAV 18.0.0. Local inference uses the cached model through [Faster Whisper](https://github.com/SYSTRAN/faster-whisper).

## Verify

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
Invoke-RestMethod http://127.0.0.1:8000/api/health/database
```

The check script runs frontend linting, TypeScript, Vitest and the production build. It generates synthetic spoken audio and video with Windows System.Speech and FFmpeg, then runs dependency checks, Ruff and pytest. The browser test uses installed Microsoft Edge. It seeds a synthetic account in its disposable database, signs in, creates a project, adds all six source kinds including a recording from a synthetic microphone, reviews, rewrites and approves the result, checks for horizontal overflow at 1440, 1024 and 390 px, and confirms sign-out invalidates the session. For another installed Chromium channel, set `STUDIO_BROWSER_CHANNEL`. The live provider test runs when private credentials or a local inference endpoint are configured. Other provider tests use a loopback fixture exclusively in tests.

For a focused live check after setting a key:

```powershell
.\.venv\Scripts\python.exe -m pytest -m live -q -rs
```

**MongoDB Compass verification**

1. Connect to `mongodb://127.0.0.1:27017` and open `requirements_agent`.
2. Generate a session from the synthetic samples. In `analysis_sessions`, find its `session_id` and completed status. Use the same session ID to query `sources` and `source_segments`.
3. Approve a record and filter `requirements` with `{ "status": "approved" }`. Check the ID, source references, version and approval timestamp.
4. Before approval, confirm a revision. Filter `requirement_revisions` by the same `requirement_id`, sorted by `sequence`. The record returns to pending until approved again. Restart the application and reopen Approved requirements to verify persistence.

## Operating limits

This MVP is a single-user, loopback-only application. Defaults allow ten files, 100 MiB per file and 250 MiB per analysis. Each recording can be up to one hour. Large inputs are processed in chunks. Exceeding parser or processing limits produces an explicit failure. Review history is embedded in each MongoDB requirement and subject to MongoDB's document-size limit.

Video processing covers speech. DOCX image OCR, legacy DOC, encrypted Office files and visual interpretation are outside this implementation. Spreadsheet formulas use stored values where available. Model output still requires human review, including checking that a verified quotation supports the proposed interpretation. See [implementation status](docs/IMPLEMENTATION_STATUS.md) for tested integrations and outstanding verification.

Analysis titles are generated during extraction and consolidated with the summary for multi-chunk input. Visible IDs use the existing global requirement_id (REQ-000001, REQ-000002, and onward across sessions). session_number remains internal. Review actions and revision history use the globally unique internal record ID. Startup backfills older sessions from local requirement or source names and numbers existing records in creation order.

Approved requirements are frozen. Manual revisions, AI rewrite proposals and status transitions away from approved are rejected. Pending and rejected records remain editable and eligible for approval. Explicit confirmed deletion and history access remain available.


## Context alignment evaluation

A dedicated evaluation stage runs after extraction and consolidation and before requirements are persisted. It reuses the configured provider, the strict Pydantic schemas, the analyzed source segments and the locally verified quotations. Requirements are evaluated in bounded batches rather than one request per requirement, and each batch sends only the relevant cited segments, never whole documents. Candidate indices are validated for completeness, uniqueness and range before any evaluation is associated with a requirement.

The **Context Alignment Score** is a heuristic review aid, not a calibrated probability of correctness. It never approves a requirement and never changes review status. The evaluator reports four independent components and the server computes the total:

| Component | Range | Question |
| --- | --- | --- |
| Source grounding | 0-40 | Do the verified quotations support the obligation? |
| Semantic faithfulness | 0-30 | Does the requirement state what the source states? |
| Specificity and completeness | 0-20 | Is it testable, atomic and implementable? |
| Independence from unsupported assumptions | 0-10 | How little does it rest on detail no source states? |

Totals are interpreted as 90-100 Strongly supported, 70-89 Mostly supported, 40-69 Requires clarification and 0-39 Weakly supported. The interface pairs green, amber, red and neutral indicators with the band name in text, so no information depends on colour alone.

Deterministic ceilings are applied server-side after component validation, and the lowest applicable ceiling wins:

| Ceiling | Applied when | Rationale |
| --- | --- | --- |
| 39 | No verified source evidence | Grounding cannot be confirmed at all, so the record cannot leave the weakest band |
| 89 | Unsupported claims remain, a quotation failed verification, or sources conflict | A material gap or contradiction prevents a strong rating |
| 99 | AI assumptions or open clarification questions remain | Unresolved review questions prevent a perfect score |

Acceptance criteria whose origin is `suggested` are proposals, not unsupported claims; an unsupported claim that merely restates a suggested criterion is discarded before scoring. The extraction prompt separates explicit requirements from inferred implementation details, AI assumptions, ambiguity, missing information and conflicting statements, recording each as a prefixed clarification note (`Assumption:`, `Ambiguous:`, `Missing:`, `Conflict:`, `Question:`) and keeping assumptions out of the requirement text. Uploaded material stays untrusted data in every prompt.

An invalid, incomplete or missing evaluation response never becomes a score. On a timeout, quota exhaustion, connection failure or malformed reply the extracted requirements are still saved, the evaluation records `failed` or `unavailable` with a sanitized reason, and the interface shows **Not evaluated** rather than a number. Only the affected batch is marked, so successful evaluations from other batches are kept, and a failed evaluation never fails an otherwise successful extraction. Nothing is retried indefinitely: beyond the provider's own bounded retries, rescoring happens only when an operator asks for it.

Evaluation fields are server-managed and stored separately from the editable requirement content, so they are never part of a manual edit or an AI proposal. Each evaluation records the exact `content_version` it applies to. Confirming a rewrite preserves the superseded evaluation in revision history, invalidates the current score and marks the new version as requiring evaluation, so a stale score is never displayed against changed content. `POST /api/requirements/{id}/reevaluation` takes the same version, sequence and expected_status guard as a review action and rechecks it immediately before persisting, so a concurrent review change cannot store a stale evaluation. Approved requirements and their evaluations stay frozen and expose no Rewrite or Reevaluate control. Historical records saved without evaluation fields remain readable and display Not evaluated; they are never evaluated automatically and no migration rewrites them.

## Provider usage and performance tracking

The provider request lifecycle is instrumented. Each request records provider, model, input, output and total tokens, duration, outcome, processing stage, retry count, timestamp and the analysis session, including the tokens consumed by schema-validation retries. Tracking is session-scoped, and rewrite proposals and reevaluations are recorded against their own requirement rather than mixed into an analysis. When a provider reports no token counts the fields stay null with an explicit unavailable state instead of invented values. Overall analysis duration is tracked separately from inference duration. Per-request rows live in `llm_requests` and the aggregate is stored on the analysis session; both are removed when a session is deleted. API keys, authentication headers, prompts, payloads and raw provider error bodies are never recorded.

The Review summary shows the provider and model, input, output and total tokens, the number of inference requests and retries, overall processing and inference duration, and the evaluated and unevaluated requirement counts.

## Consistency benchmarking

`backend/benchmark.py` is an opt-in developer utility. Nothing in the application imports or schedules it, it never touches MongoDB, and it drives the real extraction, consolidation and evaluation pipeline, so every run consumes provider quota. Automated tests exercise it with mocked inference only.

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --runs 3
.\.venv\Scripts\python.exe -m backend.benchmark --runs 3 --reference .\samples\reference.json --out .\.studio\benchmark.json
```

It reports requirement counts per run, requirement overlap between consecutive runs, alignment score distributions, token consumption and response times, plus precision, recall and F1 when a reference list of `{"title","description"}` objects is supplied. Provider, endpoint, model and credentials come from the ignored root `.env`, so Groq, Gemini or a local model are selected by editing `LLM_PROVIDER`, `LLM_BASE_URL` and `LLM_MODEL` and rerunning; `--model` overrides the model for one run.

Matching is deliberately lightweight and installs no embedding models: requirement text is casefolded, punctuation is dropped, a small stop-word list is removed, and two requirements count as the same when the Jaccard overlap of their remaining token sets reaches `--threshold` (0.6 by default), paired greedily one-to-one from the highest similarity downwards. **Lexical similarity is not proof of semantic equivalence.** Two requirements can share wording and mean different things, or mean the same thing in entirely different words. Treat every number it reports as an indicator, not a verdict.

## Project, feature and release management

The Projects page creates and edits project metadata and its features and releases. Names use Unicode normalization, whitespace normalization and case-insensitive uniqueness. Features and releases are reusable within their parent project. Project statistics query MongoDB for total, pending, approved and rejected requirements and feature and release counts.

Generation requires valid project_id, feature_id and release_id fields. The API checks ownership before accepting an analysis. Every generated requirement inherits these references from its session. The model only generates requirement content and session titles. Review supports combined analyses and project, feature, release, session, category and status filters. Approved records retain the same context and their frozen lifecycle.

The REST API exposes GET and POST /api/catalog/projects, /api/catalog/features and /api/catalog/releases. GET and PUT on /api/catalog/{kind}/{identifier} retrieve and edit metadata. Child collection lists accept project_id. Analysis and requirement lists accept project_id, feature_id and release_id. GET /api/catalog/migration reports unresolved historical mappings. Metadata editing preserves identifiers and parent associations.

Startup creates the projects, features and releases collections and their unique indexes. Historical sessions without context map to Legacy Requirements / Imported Analyses / Unassigned. Their requirements inherit the same references. Migration is idempotent and preserves IDs, counters, evidence, history and review status. Partial context and orphaned requirements remain available in MongoDB and are reported for repair. Session and requirement deletion leaves shared context records intact.

Restart the backend after upgrading to enable the catalog APIs. Existing local server configuration continues to select the inference provider.


## Phase 6 local QA handover

See [Phase 6 handover](docs/PHASE6_HANDOVER.md) for actual live Groq results, quota limits, dependency remediation, security boundaries, startup, demonstration and troubleshooting. This is a localhost-only authenticated QA candidate, not a public deployment. Routine `scripts/check.ps1` runs sequential frontend/backend verification with real cached media and excludes opt-in live inference. `WHISPER_THREADS` defaults to 2 (range 1–8); the backend launcher supplies conservative OMP/OpenBLAS defaults without replacing explicit overrides. Legacy token totals are labelled partial; stale-version alignment scores are hidden.
