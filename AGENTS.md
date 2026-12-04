# Requirements Studio engineering conventions

Run services on loopback. Use the native MongoDB instance and one API process per database. Keep private credentials in the ignored root .env or server process environment. Production code calls the configured provider and surfaces errors.

## Architecture

- The React client submits one multipart request with ordered files, matching source kinds and optional text. The API chooses temporary filenames. Configure network endpoints on the server.
- One bounded worker manages sessions. Local parsers and a cached CPU Whisper model run in a reusable child process. Each processor returns text, a backend segment identifier and a location. Apply limits explicitly and preserve paragraph, row and time references.
- Prompt templates live in backend/app/prompts. The provider implements the OpenAI-compatible protocol. Pydantic validates responses. Verify quotations against analyzed segments and preserve unresolved evidence as clarification notes.
- The completed session state makes records available for review. Allocate IDs with an atomic counter. Store decisions and revision snapshots in one atomic MongoDB document update guarded by version, sequence and expected status. Mirror events to requirement_revisions idempotently. Startup reconciles the mirror.
- Update review state after API acknowledgement. AI edits are proposals. Confirming a rewrite increments the version and returns the record to pending review.

## Verification

Run scripts/check.ps1 with MongoDB running and Whisper Small cached. Tests create random requirements_studio_test_ databases and remove only their own generated database. Browser smoke tests use Edge, synthetic microphone input, the production React build, a real API, local transcription and a loopback provider fixture. The live provider check sends only a synthetic library requirement.

Update docs/IMPLEMENTATION_STATUS.md when verification changes. Keep real source documents, recordings, private configuration and build outputs out of version control.
