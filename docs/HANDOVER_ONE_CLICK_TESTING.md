# Hand-over: one-click functional testing for the Super User

A working note for whoever continues this branch. Delete it once the feature is built and described in `FUNCTIONAL_TESTING.md` and `IMPLEMENTATION_STATUS.md`.

Written 16 December 2026.

## Rules for this work

* Work on `feature/functional-testing-agent` only. Commit there and push only that branch. Never merge into `main`, never push `main`.
* Mocked inference and isolated databases only. No paid model calls. No live data.
* No subagents or workflows.
* Before finishing: relevant regression tests, frontend lint, typecheck, tests and build, Ruff, `python -m backend.rbac_matrix --check`.
* Keep `AGENTS.md`'s engineering conventions.

## The request, verbatim

> **One-Click Functional Testing for Super User**
> Continue on `feature/functional-testing-agent`.
> Integrate the existing Functional Testing Agent directly into the real Organization Super User workspace.
>
> 1. One-click execution. Add a prominent Run Functional Testing button to the Organization Control Center.
>    * Use the existing authenticated Super User account.
>    * Do not require separate test-account sign-in, manual scenario selection, prompt entry or plan generation.
>    * Clicking the button starts all currently supported functional testing scenarios.
>    * Automatically manage disposable databases and synthetic browser accounts internally.
>    * Preserve the existing application data and authenticated user session.
> 2. Live execution. Automatically display:
>    * Real browser preview with cursor movements and clicks.
>    * Current feature being tested.
>    * Execution progress.
>    * Passed, failed and blocked tests.
>    * Network, Console and Elements diagnostics.
>    * Stop Test control.
>
>    Reuse the existing LangGraph, Playwright, diagnostic and background-worker infrastructure.
> 3. Automatic failure analysis. Investigate failed tests using captured browser evidence, network errors, console exceptions and expected application behavior. Use deterministic diagnostics by default. Where AI investigation is enabled, reuse the configured DeepSeek provider and existing spending controls. After execution, display concise findings that identify:
>    * Feature where the failure occurred.
>    * What went wrong.
>    * Expected versus actual behavior.
>    * Relevant error messages.
>    * Suspected cause, when supported by evidence.
> 4. Consolidated PDF report. Provide one Download PDF Report button covering the entire testing session. Include: executive summary; all tested features and their results; detected bugs and severity; reproduction steps; network and console errors; screenshots and evidence; suspected root causes; recommended fixes; untested functionality. Reuse the existing PDF reporting implementation and extend it to aggregate multiple scenarios into one report.
> 5. Integration and verification
>    * Initially restrict this one-click feature to the Organization Super User.
>    * Maintain server-side RBAC and evidence security.
>    * Prevent duplicate concurrent executions.
>    * Use real recorded results.
>    * Verify the complete workflow using mocked inference and isolated databases.
>    * Run relevant regression tests and production build checks.
>    * Commit locally and provide instructions for enabling the feature in my existing application.
>
> Do not push, modify live data during development, use subagents or make paid API calls during verification.

The later instruction for this hand-over allows pushing `feature/functional-testing-agent`, and only that branch.

## Where the branch stands

Nothing of the one-click feature is implemented yet. The last feature commit is `00c8c50` (diagnostics and failure analysis). On Windows at that commit: the functional testing tests passed (89 in one run, then the two that had failed passed after their tests were corrected), 150 frontend tests, typecheck, lint, build, Ruff and the permission matrix check passed. The full backend suite has not been run since before the visual execution work.

Reuse:

* `backend/functional_testing/`: `service.py` (one worker and queue, planning, `investigate`, stop), `storage.py`, `runner.py` (`execute`, `judge`, `watcher`), `scenarios.py` (six scenarios, criteria, expected refusals), `diagnostics.py` (classification and rule findings), `investigator.py`, `reports.py` (per-run PDF), `router.py`.
* `frontend/src/functional/`: `LivePreview.tsx`, `Diagnostics.tsx`, `FunctionalTests.tsx`, `model.ts`. The Super User's home is `OrganizationControlCenter` in `frontend/src/dashboards/roles.tsx` (`delegated` is true for the Organization User).

## Design decided, not yet built

1. **Permission** `functional_tests.run_all`, added to the Functional testing group and to `ADMIN_PERMISSIONS` so it cannot be granted one by one. Only the Super User has it. Regenerate `ROLE_PERMISSION_MATRIX.md`.
2. **Setting** `FUNCTIONAL_TESTS_AUTO_INVESTIGATE`, default false (`config.py`, `.env.example`). Rules always run; the model is asked about failed scenarios only when true, through the existing `investigate`, so the planning limits and allowances apply.
3. **Storage**: a `functional_test_sessions` collection (`FTS-` plus 32 hex), with a unique partial index on `organization_id` while active. Runs gain `session_id`. A session is refused while a run is unfinished; a run outside the session is refused while a session is active (`Busy`). Start-up recovery closes an interrupted session.
4. **Service**: queue items are a run or a session. A session runs the scenarios one after another through `runner.execute`, checking the permission again before each. One cancel event is shared with the current run; a stop records who asked on both. Stopping a session's run stops the session. Shutdown waits for the unit of work. A lock covers admission.
5. **API**, each guarded by `Authorize("functional_tests.run_all")`: `GET` and `POST /api/functional-tests/sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/stop`, `GET /sessions/{id}/report.pdf`, with audit events. `/api/workspace` gains a flag saying whether functional testing is enabled, so the button can say why it is off.
6. **Bugs**: one per failed step, failed database check, or page or server error, with feature, what went wrong, expected (criterion text), actual, related events, suspected cause (`diagnostics.findings`, plus model suggestions labelled unverified), severity and recommended fix. Give rule findings a `kind` to choose the recommendation.
7. **Severity** is declared on each `Criterion`, default high. Critical: ONB-AC1, AC2, AC3, AC5, AC7; PFL-AC4, AC5; DEC-AC1; TDS-AC2; ROL-AC1 to AC10. Medium: ONB-AC4, AC6, AC9, AC11; PFL-AC6; DEC-AC2, AC5; TDS-AC4, AC5; ROL-AC11. Low: ONB-AC8, AC10. A request that was allowed but must be refused is critical; a server error is at least high.
8. **Untested functionality** comes from a catalogue of features, the scenarios that exercise each and what they do not check, with a test that every scenario is listed and every id exists. Features and gaps: sign-in and registration (real Google sign-in, password change, linked sign-in methods); role assignment and notifications (invitations, revoke, restore, deactivate); role restrictions (per-person grants and unprobed actions); portfolios (editing, owners, organization structure); projects, features and releases (none tested through the screen); requirement generation (files, audio, video, voice, analysis history, real model output); editing and history (rewrite, re-evaluation, clarifications, deletion); approval and rejection (two people deciding at once); test scenarios and cases (deletion); coverage and traceability (export); audit page; AI settings; help page and dashboard figures; functional testing itself.
9. **Report**: `reports.build_session`, reusing `Writer`, `_picture` and `_diagnostic_table`, within the 15 MB limit, with the sections the request lists. `purge_reports` must also match `FTS-*`.
10. **Screen**: `frontend/src/functional/TestingSession.tsx` at the top of the Control Center for a non-delegated holder of the permission: the button, an optional watch mode (default live preview), the current feature and step, progress, counts, preview and diagnostics of the current run, Stop, then findings, per-feature rows and Download PDF Report.
11. **Tests**: fast orchestration tests with a fake `service.execute` (order, statuses, duplicates, stop, RBAC, CSRF, automatic investigation off and on with the mock, recovery, report text); one real browser journey from the Control Center with two injected defects (grant `requirements.approve` to the Business Analyst in `requirement_decisions`; a 500 on `POST /api/test-design/scenarios` in `test_design`), downloading the PDF and reading it with pypdf; a stop test.

Found while reading: `service.authorized` looks the requester up by account id. With `AUTH_REQUIRED=false` the id is `LOCAL-OPERATOR`, which has no account, so every run would be blocked as "Access was withdrawn". Fix it while generalising that check.

Functional testing and demonstration mode cannot be enabled together; say so in the enabling instructions.

## Setting up in a Linux container

Nothing here has been run on Linux yet.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt          # the lock file is for Windows
(cd frontend && npm ci && npm run build && npx playwright install --with-deps chromium)
export STUDIO_BROWSER_CHANNEL=chromium           # the scripts default to msedge
export MONGODB_URI=mongodb://127.0.0.1:27017     # a MongoDB server started for this work, loopback only
python -m pytest backend/tests/test_functional_testing.py -q
```

* No `.env` and no provider key are needed: the tests use the loopback mock. Do not add one.
* Tests create and drop their own `requirements_studio_test_*` databases.
* `edge_processes()` in `test_functional_visual.py` needs `pwsh` and Edge process names; adapt it or expect the crash and cancel tests there to fail. Visible-window tests skip.
* Speech tests need a cached Whisper model.
* `frontend/public/brand/` is not in Git: screens show no logo and the PDF falls back to text.
* If a MongoDB server cannot be installed, say so rather than replacing it.
