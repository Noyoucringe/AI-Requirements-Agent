# Phase 6 engineering handover — 7–8 December 2026

This is an authenticated **localhost-only internal QA candidate**, not an enterprise production deployment. Verification started from `3d365c1`. Phase 6 changes were isolated in a worktree after concurrent database/organization changes appeared in the original checkout. The final branch incorporates the subsequently published schema and project-isolation commits `eac98e4` and `1f591b6`; combined regression results are recorded in IMPLEMENTATION_STATUS.md.

## Architecture and operation

React 19, TypeScript 5.9, Vite 7 and Tailwind 4 provide the client. FastAPI/Pydantic validate requests and OpenAI-compatible structured responses. Native MongoDB persists context, sessions, evidence and human review. DOCX uses python-docx; spreadsheets use openpyxl/xlrd; FFprobe/FFmpeg normalize media; Faster Whisper 1.2.1 Small CPU INT8 transcribes locally. PyAV remains pinned at 18.0.0.

A multipart analysis carries ordered files, source kinds and optional text. The server assigns temporary filenames. One bounded worker processes analyses, with four waiting slots. A reusable child process runs local parsers and caches one Whisper model; transcription uses one worker and defaults to two CPU threads. Extraction, consolidation and batched evaluation use the analysis's provider snapshot. Quotations are checked against local segments. Missing evaluation never invents a score or discards successfully extracted requirements. Human confirmation controls revisions and approval; approved requirements are frozen.

Collections: `organizations` owns the single workspace and accounts/projects; `schema_metadata` records the schema version. `projects` parent `features` and `releases`; `analysis_sessions` links that context; `sources` and `source_segments` link to sessions/sources; `requirements` links session/context and contains evidence plus authoritative embedded history; `requirement_revisions` mirrors history idempotently; `counters` allocates global IDs; `preferences` stores provider/model and speech choices; `llm_requests` records requests; `deletions` journals retryable cleanup; `accounts` and `auth_sessions` support login. Approved records are a query on requirements, not a separate authoritative collection. Startup reconciles history and interrupted jobs. Phase 6 itself introduces no migration or renumbering. The integrated schema commits add idempotent schema-v2 backfills, indexes and moderate validators; see [database schema](DATABASE_SCHEMA.md) and [database operations](DATABASE_OPERATIONS.md). No workspace reset was run by this Phase 6 verification. Requirement and analysis routes now require a matching project_id; the UI retains one active project across reloads.

## Installation and startup

Use the existing virtual environment, native MongoDB and cached model. For a fresh authorized installation follow README and `scripts/setup.ps1`; model installation is an explicit operator step, never an automatic runtime download. Keep credentials in the ignored root `.env`. Never copy real documents or credentials into Git.

```powershell
# From the selected checkout, in separate terminals:
powershell -ExecutionPolicy Bypass -File .\scripts\backend.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\frontend.ps1
# Provision or reset a local account; password is entered interactively:
.\.venv\Scripts\python.exe -m backend.account --email reviewer@example.com
# Routine regression: real cached transcription, fixture inference, no cloud requests:
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
```

Open http://127.0.0.1:5173. API is http://127.0.0.1:8000; `/api/health` is public and `/api/health/database` requires login. Stop only the relevant foreground service with Ctrl+C. Restart the backend after server configuration changes. Do not start two API processes against the same database. Port owners must be identified before restarting an existing service; no unrelated process was stopped in verification.

Login uses scrypt password hashes, random HttpOnly SameSite=Strict session cookies, hashed tokens in MongoDB and an eight-hour default expiry. Mutations carry an in-memory client CSRF token. Logout and account reset invalidate sessions. Account provisioning accepts 12–512 characters. It can create local accounts, but there is **no role isolation or tenant authorization**.

## Providers and limits

Settings selects a named provider/model and discovers models when supported. Endpoint addresses and keys remain server-only. A connection test performs a tiny connectivity request plus a structured-output request; it does not save settings. Existing configuration resolved to Groq `openai/gpt-oss-120b` during the live run. Cloud inference sends extracted text; use only authorized source material.

For LM Studio, start its already installed local server on port 1234 and load a compatible model. For Ollama, start its already installed server on port 11434 with an installed model. Configure `LMSTUDIO_BASE_URL=http://127.0.0.1:1234/v1` or `OLLAMA_BASE_URL=http://127.0.0.1:11434/v1`, discover/select a model in Settings, test, then save. Local profiles require loopback URLs. Neither server was available during this verification; no software or models were installed. Both discovery failures returned controlled messages and manual-model fallback. Local inference is implemented and fixture-tested, **not live-verified**.

Defaults: ten files, 100 MB per file, 250 MB combined, 120,000 text-context characters, one-hour recordings, 900-second per-source timeout and 3,600-second analysis deadline. Archive expansion/text limits and FFprobe checks reject malformed or oversized sources. Evaluation reserves time for persistence. Source upload directories and normalized temporary WAV files are cleaned on success, failure and recovery.

`WHISPER_THREADS=2` is configurable from 1–8. `scripts/backend.ps1` defaults OPENBLAS_NUM_THREADS and OMP_NUM_THREADS to 1 while preserving operator overrides. The sequential check script sets both to 1 and GOMAXPROCS to 2. Its temporary files live under LocalApplicationData/RequirementsStudio/test-temp, outside the repository so reset-test backups satisfy the backup safety rule. Cached-model-only initialization prevents downloads. Initialization errors are sanitized and explicitly mention memory/device/cache; MemoryError has a distinct actionable message. Close unused applications before media work; do not run a large local LLM alongside Whisper on this laptop.

## Actual runtime and live results

Python 3.13.9, Node 22.18.0, npm 10.9.3, MongoDB 8.3.8, FFmpeg/FFprobe and cached Whisper Small were available. MongoDB was running. At observation the 16 GB host had approximately 3.0 GB free physical and 5.0 GB free virtual memory; E: had 70.4 GB free. Phase 5 documented a 114-second passing suite, but did not record a comparable memory snapshot. Phase 6 therefore re-ran real media and added conservative thread limits rather than assuming the earlier memory failure was permanently resolved.

The live application lifecycle verified health, authenticated database health, login, settings and existing-record access. Existing-record access was verified without exporting record contents. Existing data was preserved. The temporary QA account was removed after verification. The synthetic project and analysis were retained at the end of the 7 December run. On resumption on 8 December, a read-only check found the shared database empty (zero projects, sessions and requirements); the synthetic session is no longer available. This verification did not reset or restore the workspace. The private live-result JSON remains in `.studio/phase6-live.json`. Restarting the application preserved the completed session. Real HTTP startup was also exercised by the Edge harness; Vite startup returned HTTP 200 on loopback.

**Live Groq:** one connection test succeeded, followed by one synthetic library analysis. `Online Library Portal` produced five functional requirements: search, borrowing limit, return deadline, catalogue management and late penalties. All five contained quotations verified against the supplied paragraph. The unspecified penalty was flagged; catalogue-management scope was also flagged. All 11 generated acceptance criteria were labelled suggested (none explicitly labelled source-stated). This labeling and the added catalogue actions require human review; schema success is not proof of semantic accuracy.

Four evaluations completed with scores 87, 100, 100 and 100. The penalty evaluation failed with HTTP 429 category `quota_exhausted` and retained a null score plus the provider error. The completed session retained all five requirements. Reported usage was 3,554 input + 3,443 output = 6,997 tokens, **partial coverage** across four attempts (three reported tokens); no retries. Inference time was 8.347 seconds and total analysis time 10.172 seconds. Connection-test tokens are not included in that session total. Rejection, subsequent approval and frozen-state rejection (409) passed, followed by persistence across application restart.

No further live calls were made after quota exhaustion. The consistency benchmark and live rewrite/reevaluation are deferred; fixture tests cover those paths. There are no repeated-run overlap or distribution results to report. Once quota is available, an operator can run:

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --runs 2 --out .studio/benchmark.json
```

Confirm provider/model configuration first; the CLI uses server configuration rather than saved UI preferences. Each run consumes extraction/consolidation/evaluation quota. Inspect quota before starting. Lexical Jaccard overlap is only a quality indicator, not semantic equivalence, deterministic behavior or an accuracy guarantee.

## Security and dependency review

Authentication defaults to true; protected catalog, requirements, analyses and settings endpoints reject anonymous requests. Expired sessions, logout, CSRF rejection, origin checks and bounded in-memory login throttling are tested. Non-ASCII cookies return 401 and non-ASCII CSRF returns 403, without an unhandled exception. Provider errors are classified and sanitized; TLS verification remains enabled using the system trust store. Upload validation, timeout recovery and cleanup are covered by regression tests. Server binding is constrained to loopback. Secrets, models, logs, uploads, build outputs and private brand PNGs are ignored.

GitHub repository visibility was confirmed public and the authenticated account has push permission. Five open Dependabot advisories were read through the authorized API:

| Package before remediation | Scope | Advisory | Severity / remediation |
| --- | --- | --- | --- |
| tinypool 1.1.1 | transitive development | GHSA-5gmw-xhrv-c9v3 | Critical; fixed upstream 2.1.1 |
| tinypool 1.1.1 | transitive development | GHSA-85c8-ppgw-ccpr | Critical; fixed upstream 2.1.2 |
| vitest 3.2.7 | direct development | GHSA-82fw-gwwq-j7x9 | Moderate; fixed 4.1.11 |
| @vitest/mocker 3.2.7 | transitive development | GHSA-82fw-gwwq-j7x9 | Moderate; fixed 4.1.11 |
| @vitest/mocker 3.2.7 | transitive development | GHSA-qxg6-89mg-rqv8 | Moderate; fixed 4.1.12 |

Tinypool's worker machinery is used by the old test runner; the reported prototype-pollution gadgets could affect development/CI if an attacker first gains a pollution primitive. The mocker advisories affect development-server mock interception; this app does not expose that plugin or use Vitest browser mode (Edge tests use standalone Playwright). These packages are not shipped in the production browser bundle, but development exposure still matters.

Focused remediation upgrades Vitest and its dependencies to 4.1.12, removes Tinypool, and explicitly declares Testing Library's DOM peer. Node 22/Vite 7 compatibility and frontend regressions were verified. npm 10 hit an Arborist peer-resolution error during the initial upgrade; explicit peer declaration plus the scoped legacy-peer resolution completed it. A subsequent ordinary `npm ci --dry-run --ignore-scripts` succeeded. No force upgrade or application dependency update was used. Final npm audit reports zero known vulnerabilities; remote alert closure is asynchronous after publication and must be checked separately. Python `pip check` passed, but `pip-audit` is not installed, so **Python vulnerability auditing remains unverified**; no claim that every dependency is secure is made.

No RBAC, SSO, tenant isolation, durable distributed throttling or enterprise audit trail exists. HTTPS, Secure cookies and persistent distributed throttling are prerequisites for future network deployment. Formal security approval is still an engineering responsibility. Unresolved critical advisories, if present in a later audit, block distribution.

## Verification and visuals

See IMPLEMENTATION_STATUS.md for final test counts. Automated inference uses a loopback HTTP fixture; audio, microphone MediaRecorder capture, video extraction, silent-video rejection, Word/Excel and combined six-input analysis use real local processors and cached Whisper. They are not live-cloud accuracy tests. Browser tests use disposable random databases, synthetic credentials and synthetic media, then remove only their own databases. Real microphone capture from synthetic input survives navigation.

Regression additions cover malformed authentication input, provisioning length, legacy/partial token coverage, stale content-version scores, alternate-theme logo recovery, and Whisper cache/thread/memory-error behavior. Routine checks exclude the opt-in live marker; excluded tests are not passes. The frontend displays legacy token totals as partial unless coverage is explicitly known, and suppresses stale alignment scores.

Local screenshots are under `.studio/documentation-assets/phase6/` in the isolated checkout, ignored and not authorized for publication. They use synthetic fixture inference and must be labelled as such in guides. Both workspace themes and 1366×768, 1440×900, 390×844 workflows were captured; 1024×768 setup also has an overflow check. Screenshot manifest and inspection findings are finalized below. Login intentionally retains its fixed light sign-in panel under either saved theme preference. The two external Word documents were not supplied, accessed or regenerated.

## Repeatable stakeholder demonstration (requires a completed analysis)

1. Sign in and open Control Center. Once a completed analysis exists, select its synthetic project, feature and release. The previously created **Synthetic QA Phase 6 Library** is absent after the external workspace reset.
2. Open the retained **Online Library Portal** analysis to avoid cloud quota. Show source quotations, the borrowing limit and deadline, catalogue ambiguity and undecided penalty.
3. Explain scores as review aids. Show the penalty's explicit evaluation failure and partial token coverage, not a fabricated score.
4. Show the approved penalty requirement's frozen state, Approved Requirements and Analysis History. The other four remain pending.
5. For a quota-free edit demo, revise a pending synthetic requirement manually; show its new revision, pending status and stale/absent evaluation. AI proposal and reevaluation require restored provider quota and must not be represented as successful live actions before then.
6. With quota restored, create a new small synthetic analysis, inspect real progress, propose a rewrite, confirm it, reevaluate, approve and demonstrate freeze. Provider switching in Settings affects only future work; do not click Test Connection while quota is exhausted.

The original fallback analysis was genuinely generated and reviewed, but is no longer in MongoDB. Until an authorized synthetic rerun is possible, use the private live-result report for a factual offline walkthrough; do not present it as a currently available interactive analysis. Browser-fixture screenshots are documentation aids, not substitute live inference results. Future modules (roles/registration/SSO, Jira, RAG/OCR, test generation, change requests and network/cloud deployment) remain out of scope.

## Troubleshooting and release decision

401: sign in again; 403 on a mutation: reload to obtain the session CSRF token. 409 during review: refresh after a concurrent change; approved records cannot be rewritten. Quota exhausted: stop live calls, use retained results, wait for provider allowance. Local unavailable: start the configured local server/model and confirm its loopback port. Whisper initialization failure: check free physical/virtual memory, cached model, CPU/device settings and thread limits; do not redownload an existing cache. No audio track: use a video containing audio. Interrupted processing: resubmit original sources after restart. Never terminate an unidentified port owner.

The verified code supports a local demonstration, but the current empty workspace has no completed-analysis fallback. A new authorized synthetic run (with provider quota) or operator-approved restoration is needed for the full interactive demonstration. Formal QA distribution is not certified: obtain engineering security review, complete Python vulnerability auditing and retain the combined regression evidence. No public deployment was performed.

## Local screenshot manifest

These filenames refer to the ignored `.studio/documentation-assets/phase6/` directory; the images are not published.

- `analysis-history-dark-1440.png`
- `analysis-history-dark-390.png`
- `analysis-history-light-1440.png`
- `analysis-history-light-390.png`
- `approved-dark-1366.png`
- `approved-light-1366.png`
- `approved-requirements-dark-1440.png`
- `approved-requirements-dark-390.png`
- `approved-requirements-light-1440.png`
- `approved-requirements-light-390.png`
- `completed-dark-1366.png`
- `completed-light-1366.png`
- `control-center-dark-1366.png`
- `control-center-dark-1440.png`
- `control-center-dark-390.png`
- `control-center-light-1366.png`
- `control-center-light-1440.png`
- `control-center-light-390.png`
- `history-dark-1366.png`
- `history-light-1366.png`
- `login-dark-1366.png`
- `login-light-1366.png`
- `processing-dark-1366.png`
- `processing-light-1366.png`
- `projects-dark-1440.png`
- `projects-dark-390.png`
- `projects-light-1440.png`
- `projects-light-390.png`
- `projects-recording-dark-1366.png`
- `projects-recording-light-1366.png`
- `review-dark-1366.png`
- `review-light-1366.png`
- `review-requirements-dark-1440.png`
- `review-requirements-dark-390.png`
- `review-requirements-light-1440.png`
- `review-requirements-light-390.png`
- `rewrite-dark-1366.png`
- `rewrite-light-1366.png`
- `settings-dark-1366.png`
- `settings-dark-1440.png`
- `settings-dark-390.png`
- `settings-light-1366.png`
- `settings-light-1440.png`
- `settings-light-390.png`
- `setup-dark-1366.png`
- `setup-light-1366.png`
- `setup-responsive-dark-1024.png`
- `setup-responsive-dark-1366.png`
- `setup-responsive-dark-1440.png`
- `setup-responsive-dark-390.png`
- `setup-responsive-light-1024.png`
- `setup-responsive-light-1366.png`
- `setup-responsive-light-1440.png`
- `setup-responsive-light-390.png`
