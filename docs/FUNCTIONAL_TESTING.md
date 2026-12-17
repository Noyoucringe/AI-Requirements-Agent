# Functional testing agent

An authenticated Organization Super User can run [Autonomous AI Testing](AUTONOMOUS_TESTING.md) with explicit server approval. It discovers controls in the browser, chooses one supported action at a time and checks the outcome against independent evidence.

The registered **Regression Testing** path below also supports a written instruction. Its planner chooses the matching registered scenario for review. Only the approved scenario runs.

## Turning it on

Build the client (`npm run build` in `frontend/`), set `FUNCTIONAL_TESTS_ENABLED=true` in `.env` and restart. It cannot be enabled together with demonstration mode. The **Functional testing** page then appears for people who hold one of its permissions (see below); with it off, the page and the API do not exist.

Planning uses the provider and model chosen in AI settings, so it can cost money with a hosted provider. Running a scenario calls no model.

The Organization Super User also gets **Run Functional Testing** on the Organization Control Center (see [One click](#one-click-every-test)). With `FUNCTIONAL_TESTS_ENABLED=false` the button is not shown.

The command line runs a scenario without an instruction, an account or a model key:

```powershell
.venv\Scripts\python.exe -m backend.functional_testing onboarding
```

Scenario names: `onboarding`, `portfolio_reassignment`, `requirement_revisions`, `requirement_decisions`, `test_design`, `role_restrictions`. It prints each step and database check, ends with `PASSED` or the reason, and names the evidence folder. It exits 0 only for a pass.

## Using the page

Instruction → planner → validated plan → your confirmation → Playwright → results and evidence. Nothing runs when a plan is made.

1. Choose the project and testing environment. Then either pick a registered **Scenario**, or leave it on the planner and describe what to test. A picked scenario is planned from the registry alone: no model is asked, and no instruction can be sent with it.
2. **Generate test plan.** The plan shows the scenario, its steps, the acceptance criteria the run verifies, related criteria from that project's approved requirements (for comparison only), the environment, the time limit and what planning used. A **Blocked** plan says why and cannot be run.
3. Choose an **Execution mode**, then **Start test**. Steps update as they finish. **Stop test** saves what had happened, then removes the test environment.
4. Read the result: each criterion as passed, failed or not verified, database checks, step notes, screenshots, traces and log files.
5. **Test execution history** lists runs and refused instructions, filtered by status. The **Quality report** counts outcomes by project.

A Reviewer records **Accept** or **Needs attention** (with a comment) on a finished result. A review never changes the result.

## One click: every test

With **Regression Testing** selected, **Run Functional Testing** on the Organization Control Center runs all six scenarios, one after another, in one *testing session*. There is nothing to choose or type, no second sign-in and no plan to confirm. Each scenario gets its own throwaway copy of the application and database with synthetic accounts, exactly as a single run does; the workspace's data is not read or changed, and the person stays signed in.

While it runs the panel shows the current feature and step, progress, passed, failed and blocked counts, the live preview and diagnostics of the run in progress, and **Stop Test**, which ends the whole session: the current run is cancelled and the rest are not run. Findings appear as soon as a scenario fails. Leaving or reloading the page changes nothing; the panel picks the session up again.

**Findings.** One per failed step, failed database check, or page or server error: the feature, what went wrong, expected (the acceptance criterion) and actual, the related request or console errors, a suspected cause only where the fixed rules find one in the evidence, steps to reproduce (the steps up to the failure, what the failing one sent, and the script that replays them), a recommended fix and screenshots. Severity is declared on each acceptance criterion in `scenarios.py`: critical for access control and separation of duties, medium for supporting behaviour, low for presentation, high otherwise. An allowed request that had to be refused is always critical, and a server error at least high.

**Model investigation** is off unless `FUNCTIONAL_TESTS_AUTO_INVESTIGATE=true`. Then each failed scenario is investigated as under [Diagnostics](#diagnostics), within the same per-request limits and allowances, and suggestions are labelled unverified. A session that is stopped does not wait for the model.

**Download PDF Report** covers the whole session: A executive summary, B features tested and their results, C detected bugs with severity and steps to reproduce, D network and console errors, E screenshots and evidence, F suspected root causes and recommended fixes, G untested functionality, H how it was run. G comes from a hand-kept catalogue (`coverage.py`) of features, the acceptance criteria that show them and what those do not check. A feature counts as exercised only when its criteria were judged in the session, so a scenario that fails early leaves the rest "not exercised"; "passed" means only what the scenarios claim.

**Limits.** One session or run at a time per organization: a second request gets 409. Each scenario has its own time limit, so a session lasts the sum of them. The requester's permission is checked again before each scenario. A session left unfinished by a stopped application is closed as Blocked at the next start, with a report of what had finished.

## Watching a run

| Mode | What happens |
|---|---|
| Live preview (default on the page) | The browser runs in the background. The page shows frames from it, the current page, step and latest action, with a marker where the mouse is and a box round the element. |
| Visible browser window | A real Edge window opens **on the machine running the application**, one per participant, with a cursor marker and click highlights. Offered only when that machine has an interactive desktop; otherwise the live preview is used and the run says so. |
| Background | No preview. The command line default; `--mode visible` opens a window. |

Positions and actions come from the input events the page under test received, so they are the real ones. Playwright's mouse is moved to a field before it is filled so the marker follows. The scripts' assertions and waiting are unchanged; watched runs add a pause after each browser operation (`FUNCTIONAL_TESTS_SLOW_MO_MS`, 250) and get twice the time limit.

Frames come from the browser's screencast as JPEG, at most 960 pixels wide and under two a second. Only the latest is kept, in the run's `preview/` folder, and it is deleted when the run ends. The visible window and the machine's screen are never captured. Password, token and key fields are blanked in the page itself, so no screenshot, frame or trace shows them; progress events record how many characters were typed, never which. The preview shows synthetic data only.

If the window is closed or the browser crashes, the run is **Blocked**, not Failed. Moving your own mouse does nothing to the test's mouse, but clicking or typing in the test window can change its result.

## Diagnostics

Each run records what the browser's developer tools show, tied to the step in progress:

| Panel | Records | From |
|---|---|---|
| Network | The application's own requests: method, path, status, time to the headers and to the end, and a refusal's one-line `detail` | Chrome DevTools Protocol, `Network` |
| Console | Console errors and warnings, uncaught exceptions | DevTools `Runtime` and `Log` |
| Elements | After each step: headings, dialogs, messages, buttons, fields (filled or not) and table rows | a script run in the page |
| Failure analysis | Suspected causes | below |

No header, cookie, request body, query string or field value is read, and events pass the same redaction as logs. Requests to other origins, and errors raised by scripts from elsewhere, are left out. A run keeps at most 1500 events, of which 600 successful requests.

| Class | Meaning |
|---|---|
| Expected | A refusal the scenario requires (declared in `scenarios.py` by step, method, path and status), a 401 before sign-in, a missing optional picture, a cancelled request |
| Unexpected | Any other failure: an undeclared 4xx, a 5xx, an uncaught exception, a logged error, a request still unfinished after 3 s when a step failed |
| Warning | A console warning |

Requests of 3 s or more are marked slow. **The class never changes a result**: assertions and database checks alone decide it.

**Failure analysis.** For a failed run, fixed rules list what the evidence shows: a required refusal that was allowed, a server error, a script error, a failed request. A person with `run` may then ask to **Investigate with the model**, once per run. A LangGraph graph (`investigator.py`: collect → ask → verify) sends the failed steps, up to 40 notable events and the screen outlines to the workspace's provider and model, and drops any suggestion that cites no event that was sent. It has the same per-request limits and allowances as planning, is recorded in `llm_requests` (kind `functional_test_analysis`) and is audited. An answer that could not be had is not kept, so it can be asked again. Every cause is shown as suspected, not established. The prompt is `backend/app/prompts/investigate_failure.txt`.

## PDF report

**Download PDF report** appears on a finished run. The report is written when the run ends, whatever the outcome, from the stored records: summary, coverage counts, each step with its expected and actual result, failure analysis, screenshots and conclusion, with no accuracy or coverage percentage. The full report lists the unexpected diagnostic events, and causes only as suspected: those found by rule and, if the run was investigated, the model's (the report is then rebuilt).

| Caller | Gets |
|---|---|
| `functional_tests.read` on the run's scope | The full report |
| `functional_tests.report` only (QCoE Leader) | A summary: outcome, criteria, step statuses and reviews. No instruction, requester, error text, log, screenshot, diagnostic event or suspected cause |

A testing session has one report of its own (see [One click](#one-click-every-test)), for the Organization Super User only; each of its runs keeps its own report too.

At most 16 screenshots and 15 MB. Reports are stored in `.studio/functional-reports/` for `FUNCTIONAL_TESTS_REPORT_DAYS` (180), so they keep their screenshots after the evidence is removed. A report rebuilt after that, or after a new review once the evidence is gone, has no screenshots.

## Planning

`backend/functional_testing/planner.py` is a LangGraph graph: validate → retrieve → match → review → assemble.

| Blocked because | When |
|---|---|
| Not supported | No scenario verifies the request, or any part of it; or it names an address. A partly covered request is blocked, never partly run. |
| Ambiguous | Too vague to choose, or more than one scenario matches. |
| Unusable model answer | The model named something that is not registered, twice. |
| Planning budget reached, timed out, model unavailable | A limit was reached or the provider failed. |

Limits per plan, on top of `LLM_SPEND_ALLOWANCE_USD`:

| Setting | Default |
|---|---|
| `FUNCTIONAL_TESTS_PLAN_MAX_REQUESTS` | 3 model requests, retries included |
| `FUNCTIONAL_TESTS_PLAN_MAX_TOKENS` | 24000 |
| `FUNCTIONAL_TESTS_PLAN_MAX_COST_USD` | 0.02 |
| `FUNCTIONAL_TESTS_PLAN_TIMEOUT_SECONDS` | 90, for the whole graph |

### Spending

Each plan and each failure investigation is held against two cumulative allowances, both reserved at the worst case before a request is sent and settled after it:

| Allowance | Ledger (`spend_ledger`) | Default |
|---|---|---|
| `FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD`, all planning and investigation together | `functional_test_planning` | 1.00 |
| `LLM_SPEND_ALLOWANCE_USD`, the whole application | `application` | unset |

Once either does not cover the next request, no request is sent and the plan is Blocked. Changing an allowance starts a new count. A model with no configured price cannot be held to an allowance, so it is refused; local providers are free. Costs are estimates from `backend/app/pricing.json`, not a provider's invoice.

Every request is recorded in `llm_requests` (kind `functional_test_plan`, with the plan, project and account): model, attempts, retries, tokens, estimated cost and outcome. A request cancelled or timed out in flight is recorded too and counted at its worst case.

The model receives the instruction and the registered scenarios. It never receives requirements or other project content. LangSmith tracing is switched off for the graph whatever the environment says. The prompt is `backend/app/prompts/plan_tests.txt`.

A scenario or criterion the model names must be exactly a registered identifier; assertions live in code and the model cannot change them.

A plan lasts 30 minutes, runs once, and is refused if the scenario or its script changed since. Only the person who asked for it can read or run it.

## Who may do what

| Permission | Allows | Preset roles |
|---|---|---|
| `functional_tests.run` | Plan, run, stop and investigate a failure | Super User, Quality Engineer |
| `functional_tests.read` | Runs, history, evidence and diagnostics | Super User, Quality Engineer, Reviewer |
| `functional_tests.review` | Record a review | Super User, Reviewer |
| `functional_tests.report` | The quality report only: outcomes, criteria and reviews | Super User, QCoE Leader |
| `functional_tests.run_all` | Run every scenario in one testing session, watch and stop it, and download its report | Super User only; it cannot be granted |

Stopping one run of a session stops the whole session, so it needs `run_all` as well.

No other role holds any of them unless an administrator grants it on a membership. `read` also includes the report.

- A plan or run made for a project is governed by permissions on that project, evidence downloads included. Another project's run answers 404.
- A run for the whole organization needs the permission at organization scope.
- The project decides who may ask for and see a run. The run itself never reads or changes that project's data.
- One run at a time per organization; another request gets 409.
- The worker checks the requester's permission again before starting.
- Planning, starting, stopping, reviewing, investigating and report downloads are audited (`functional_test.planned`, `.requested`, `.session_requested`, `.stopped`, `.session_stopped`, `.reviewed`, `.analyzed`, `.report_downloaded`).

## API

| Method and path | Needs |
|---|---|
| `GET /api/functional-tests/scenarios` | `read` somewhere |
| `GET …/config` (environments, limits, spending) | `run` somewhere |
| `POST …/plans` `{"instruction" or "scenario_id", "project_id"?, "environment_id"?}` | `run` in that scope |
| `GET …/plans/{plan_id}` | the requester, with `run` |
| `POST …/plans/{plan_id}/run` `{"mode"?}` | the requester, with `run`: the only way the API starts a run |
| `GET …/runs[?project_id=]`, `GET …/history`, `GET …/runs/{run_id}` | `read` on the run's scope |
| `GET …/report[?project_id=]` | `report` or `read` on the project |
| `POST …/runs/{run_id}/stop` | `run` on the run's scope |
| `POST …/runs/{run_id}/review` `{"decision", "comment"?}` | `review` on the run's scope; finished runs |
| `GET …/runs/{run_id}/evidence/{name}` | `read` on the run's scope; only files in the run's manifest |
| `GET …/runs/{run_id}/live`, `…/live/frame` | `read` on the run's scope; the frame only while it runs |
| `GET …/runs/{run_id}/report.pdf` | `read` (full) or `report` (summary) on the run's scope; finished runs |
| `GET …/runs/{run_id}/diagnostics` | `read` on the run's scope |
| `POST …/runs/{run_id}/analysis` | `run` on the run's scope; a failed run not yet investigated |
| `GET …/sessions` (what would run, and the latest sessions) | `run_all` |
| `POST …/sessions` `{"mode"?}` | `run_all`; starts every scenario and accepts nothing else |
| `GET …/sessions/{session_id}`, `POST …/stop`, `GET …/report.pdf` | `run_all`; the report once the session has finished |

`POST` needs the usual CSRF header.

## Isolation

- The only registered environment is `isolated`: each run has its own application process on a free loopback port and its own database, `requirements_studio_ft_<32 hex>`. Teardown drops that name pattern and nothing else. No scenario can be pointed at a live or production database.
- Only a MongoDB server on this machine is accepted.
- The application under test reads no `.env` and inherits no setting, key, token or password from the parent process. Inference is the repository's loopback mock; Google sign-in is replaced by a verifier that accepts only `@example.test` identities. The Super User password is random per run.
- A request cannot supply an address, script, selector or database.
- Plan and run records live in a separate database (`<MONGODB_DATABASE>_ft`, or `FUNCTIONAL_TESTS_DATABASE`). No product collection or schema version changes.

## Results and evidence

| Status | Meaning |
|---|---|
| Passed | Every step passed, no uncaught page error or 5xx response, and every database check holds. |
| Failed | The application did not behave as required. A failed step stays Failed however the run then ended. |
| Blocked | The test could not be carried out: the instruction was refused, the environment did not start, time ran out, access was withdrawn or the application restarted. |
| Cancelled | A person stopped it. |

A finished run is never rewritten. Unfinished runs left by a stopped process are closed as Blocked, and their databases removed, the next time the same owner starts.

Evidence is in `.studio/functional-tests/<run_id>/`: screenshots (every participant's screen when a step fails or the run is stopped), one Playwright trace per participant (`trace-<actor>.zip`), `summary.json`, `application.log` and `browser.log`. The run record lists each file with its size and SHA-256. To open a downloaded trace, from `frontend/`:

```powershell
npx playwright show-trace path\to\trace-colleague.zip
```

**Retention.** Screenshots, traces and logs are deleted after `FUNCTIONAL_TESTS_EVIDENCE_DAYS` (30), or once `FUNCTIONAL_TESTS_EVIDENCE_RUNS` (100) newer finished runs have evidence. Failed runs are kept for `FUNCTIONAL_TESTS_FAILED_EVIDENCE_DAYS` (90) instead. Diagnostic events are removed with the files. The run record, verdicts, steps and reviews are kept, and the report says the files were removed. The limit is applied when the worker starts and after each run; it covers only runs recorded in the configured results database.

**Interrupted runs.** If the process running a test dies, the browser script and the test application end by themselves when their input closes. At the next start the run is closed as Blocked, its test database and uploads are removed, and its traces and logs are deleted because they were never cleaned of credentials. Screenshots are kept.

**Credentials.** A trace as the browser writes it contains typed passwords, session cookies and CSRF tokens. `backend/functional_testing/redaction.py` rewrites each one before it is kept, and the same values are removed from logs, step errors and the summary. A trace that cannot be read and checked is discarded and the result says so. The unredacted files exist only in the run's `raw/` folder while it runs; they are removed when it ends, or at the next start if the process died. They are never listed or served. Screenshots are kept as taken: password fields are masked by the browser.

## Scenarios

Each run gets its own application and database, seeded with the Super User, one portfolio, two projects and only the people and requirements that scenario declares. Requirements are seeded through the real analysis pipeline with mock inference. The acceptance criteria, and which steps and database checks verify each, are in `backend/functional_testing/scenarios.py`.

| Scenario | What it verifies | A fault the tests use to prove it can fail |
|---|---|---|
| `onboarding` | A new sign-in has no access until the Super User assigns one role and project; the waiting page then opens the workspace. | Self-registration switched off |
| `portfolio_reassignment` | Create a portfolio; preview, cancel and confirm a project move; portfolio-level access follows it; a Business Analyst is refused. | Portfolio Owner cannot read projects |
| `requirement_revisions` | Generate a requirement from text, edit it twice, read the history; an edit against an old version is refused. | Analyst cannot rewrite or edit |
| `requirement_decisions` | An analyst cannot decide; a rejection needs a reason; an approved requirement is frozen. | Analyst granted approval |
| `test_design` | A Quality Engineer writes, edits and submits a scenario and case; only a Reviewer approves, scenario first; coverage counts it. | Engineer granted approval |
| `role_restrictions` | All eight roles: workspace entries, visible projects and server refusals, against a list written in the script. | Project Member granted editing |

The faults are permissions granted or withheld in the throwaway copy, or requests made to fail (`faults`), through `execute(options=…)`, which only tests can set: the API accepts no such field.

Scripts are in `frontend/tests/functional/`; `harness.mjs` holds what they share (step reports, evidence, traces, stop handling) and blocks the browser from any origin but the test application. Read screen content with a retrying `expect`, not a one-off read.

## Adding a scenario

Write a script that uses `harness.mjs` (`run`, `join`, `step`, `shot`, `note`). Add a `Scenario` in `scenarios.py` with its people, requirements, steps, expected behaviour, acceptance criteria, the refusals it expects and a verify function, and add a fault to `backend/tests/test_functional_scenarios.py` that proves it can fail. The selector and the planner offer it from then on. Claim in a criterion only what a named step or check looks at.

## Not built yet

- A model-written summary of results, or an established cause for a failure.
- Diagnostics from inside the server: only what the browser saw, plus `application.log`.
- Telling apart two requests that differ only in their query string, such as which project was read: query strings are never recorded.
- Watching a window from another computer: the visible mode opens it on the server's desktop.
- A record of each assertion: progress and reports record each step's outcome.
- Retention of plan and run records; only evidence files are removed.
- A testing environment other than the throwaway copy (for example a shared staging server).
- A way for one person to run another's plan.
- Running a chosen few scenarios as one session: a session runs all of them.
- A testing session from the command line or on a schedule.
- Running on another machine or in CI: Windows with Microsoft Edge is what has been exercised (`STUDIO_BROWSER_CHANNEL` selects another installed browser).
