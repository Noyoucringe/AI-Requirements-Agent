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

Open the [local workspace](http://127.0.0.1:5173) or [API documentation](http://127.0.0.1:8000/docs). Use **Settings → Save and test connection** to send a synthetic inference request. Stop a foreground service with Ctrl+C. Restart the backend after changing server configuration. If the backend port changes, restart Vite as well.

## Generate and review

1. Select a project, feature and release, then select Text, Voice, Audio, Word, Excel or Video. Add any combination to one queue. Voice uses the browser microphone permission, shows elapsed time, and provides playback and removal. Add optional text context alongside files.
2. Select **Generate Requirements**. The queue reports actual parser and analysis stages. Open the completed session in Review. The session selector also retrieves earlier sessions after a restart.
3. Inspect the summary and each record's description, acceptance criteria, evidence, source location and clarification flags. Criteria distinguish explicit statements from suggestions.
4. Approve or reject a requirement, or choose **Rewrite**. Edit manually or request an AI proposal. Compare the original and proposed content, then confirm to create a pending revision. Approved requirements provides search, category filtering, approval times, the originating session and history.

| Input | Supported content and references |
| --- | --- |
| Text | Paragraphs and offsets in text context |
| Voice and audio | Browser recordings, MP3, WAV, M4A, WebM, Ogg. Transcription retains language and timestamps |
| Word | DOCX paragraphs, headings, lists and tables in document order |
| Excel | XLSX, XLS, UTF-8 CSV. Sheet names, headings, row numbers and cell addresses |
| Video | MP4, MOV, MKV, WebM. Spoken audio and timestamps. A silent video produces an explicit error |

Documents and media are parsed locally. **Cloud inference sends extracted text and rewrite inputs to the configured provider. Use synthetic data until company authorization covers the content.** Original file uploads are temporary. MongoDB retains normalized segments, quotations and review records.

## Architecture and repository

```text
frontend/src/            Generate, Review, approved records, Settings, recorder, API types
backend/app/main.py      Local REST API, multipart ingestion, limits and application lifecycle
backend/app/jobs.py      Bounded queue, reusable processor process, timeout and recovery
backend/app/processors.py  Word, spreadsheet, FFprobe, FFmpeg and cached Whisper extraction
backend/app/ai.py        Chunking, inference, schema validation, evidence checks, consolidation
backend/app/prompts/     Extraction, consolidation, summary and rewrite instructions
backend/app/db.py        Async PyMongo, sequential identifiers, review and revision storage
backend/tests/           Parser, provider, MongoDB, concurrency and browser integration tests
frontend/tests/          Edge browser workflow driven by pytest
samples/                 Synthetic library brief and DOCX, XLSX, XLS and CSV fixtures
scripts/                 Windows setup, startup, media fixture generation and verification
docs/                    Implementation and verification status
```

All input types produce source segments with backend identifiers. The provider returns candidate requirements with segment IDs and quotations. The service checks each quote against its segment and derives filenames and locations from local records. It flags unverifiable references, compares requirements across chunks and consolidates summaries.

One worker processes a session at a time and holds up to four waiting analyses or uploads. The UI remains responsive during transcription. If the service stops mid-job, startup marks the session failed and cleans partial requirement writes. Resubmit from the retained browser queue, or reselect the original files after a page reload.

Decisions and revision snapshots use atomic single-document updates. Version, event sequence and expected status protect against concurrent edits. A unique revision mirror supports Compass queries and recovers from the embedded history on startup. Approved records are queried from the requirements collection. Sequential IDs can have gaps after interrupted jobs.

## Provider and speech configuration

Set `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL` and the credential together in the server configuration. Choose a model available to your account or local server. Settings can save the active model, beam size and silence filter in MongoDB. Browser clients cannot supply an endpoint or retrieve a credential.

| Provider setting | Server endpoint |
| --- | --- |
| gemini | https://generativelanguage.googleapis.com/v1beta/openai/ |
| lmstudio | http://127.0.0.1:1234/v1 for a loopback LM Studio server |
| openai | https://api.openai.com/v1 |
| openrouter | https://openrouter.ai/api/v1 |
| custom | Explicitly configured compatible HTTPS endpoint or loopback HTTP server |

Set `LLM_OUTPUT_MODE` to `json_object`, `json_schema` or `prompt` according to model support. All modes use the same Pydantic validation. `LLM_RETRIES` bounds malformed-output retries. Timeout, output token budget, temperature and input chunk size are configurable. The default endpoint follows [Google's OpenAI compatibility documentation](https://ai.google.dev/gemini-api/docs/openai).

Use `WHISPER_MODEL` for a cached model name or local directory. Configure `FFMPEG_PATH` and `FFPROBE_PATH` with absolute executable paths if the commands are unavailable. Defaults and upload limits are in [.env.example](.env.example). The Windows lock pins Faster Whisper 1.2.1 and PyAV 18.0.0. Local inference uses the cached model through [Faster Whisper](https://github.com/SYSTRAN/faster-whisper).

## Verify

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
Invoke-RestMethod http://127.0.0.1:8000/api/health/database
```

The check script runs frontend linting, TypeScript, Vitest and the production build. It generates synthetic spoken audio and video with Windows System.Speech and FFmpeg, then runs dependency checks, Ruff and pytest. The browser test uses installed Microsoft Edge. For another installed Chromium channel, set `STUDIO_BROWSER_CHANNEL`. The live provider test runs when private credentials or a local inference endpoint are configured. Other provider tests use a loopback fixture exclusively in tests.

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


## Project, feature and release management

The Projects page creates and edits project metadata and its features and releases. Names use Unicode normalization, whitespace normalization and case-insensitive uniqueness. Features and releases are reusable within their parent project. Project statistics query MongoDB for total, pending, approved and rejected requirements and feature and release counts.

Generation requires valid project_id, feature_id and release_id fields. The API checks ownership before accepting an analysis. Every generated requirement inherits these references from its session. The model only generates requirement content and session titles. Review supports combined analyses and project, feature, release, session, category and status filters. Approved records retain the same context and their frozen lifecycle.

The REST API exposes GET and POST /api/catalog/projects, /api/catalog/features and /api/catalog/releases. GET and PUT on /api/catalog/{kind}/{identifier} retrieve and edit metadata. Child collection lists accept project_id. Analysis and requirement lists accept project_id, feature_id and release_id. GET /api/catalog/migration reports unresolved historical mappings. Metadata editing preserves identifiers and parent associations.

Startup creates the projects, features and releases collections and their unique indexes. Historical sessions without context map to Legacy Requirements / Imported Analyses / Unassigned. Their requirements inherit the same references. Migration is idempotent and preserves IDs, counters, evidence, history and review status. Partial context and orphaned requirements remain available in MongoDB and are reported for repair. Session and requirement deletion leaves shared context records intact.

Restart the backend after upgrading to enable the catalog APIs. Existing local server configuration continues to select the inference provider.
