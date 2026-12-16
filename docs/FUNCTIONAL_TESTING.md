# Functional testing agent

Describe a test in words, review the plan it becomes, then run it in real browsers against a throwaway copy of this application and read the evidence. A model only chooses which registered scenario matches; everything that executes is fixed code in this repository.

## Turning it on

Build the client (`npm run build` in `frontend/`), set `FUNCTIONAL_TESTS_ENABLED=true` in `.env` and restart. It cannot be enabled together with demonstration mode. The **Functional testing** page then appears for people who hold one of its permissions (see below); with it off, the page and the API do not exist.

Planning uses the provider and model chosen in AI settings, so it can cost money with a hosted provider. Running a scenario calls no model.

The command line runs a scenario without an instruction, an account or a model key:

```powershell
.venv\Scripts\python.exe -m backend.functional_testing onboarding
```

Scenario names: `onboarding`, `portfolio_reassignment`, `requirement_revisions`, `requirement_decisions`, `test_design`, `role_restrictions`. It prints each step and database check, ends with `PASSED` or the reason, and names the evidence folder. It exits 0 only for a pass.

## Using the page

Instruction → planner → validated plan → your confirmation → Playwright → results and evidence. Nothing runs when a plan is made.

1. Choose the project and testing environment. Then either pick a registered **Scenario**, or leave it on the planner and describe what to test. A picked scenario is planned from the registry alone: no model is asked, and no instruction can be sent with it.
2. **Generate test plan.** The plan shows the scenario, its steps, the acceptance criteria the run verifies, related criteria from that project's approved requirements (for comparison only), the environment, the time limit and what planning used. A **Blocked** plan says why and cannot be run.
3. **Run test.** Steps update as they finish. **Stop test** saves what had happened, then removes the test environment.
4. Read the result: each criterion as passed, failed or not verified, database checks, step notes, screenshots, traces and log files.
5. **Test execution history** lists runs and refused instructions, filtered by status. The **Quality report** counts outcomes by project.

A Reviewer records **Accept** or **Needs attention** (with a comment) on a finished result. A review never changes the result.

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

Each plan is held against two cumulative allowances, both reserved at the worst case before a request is sent and settled after it:

| Allowance | Ledger (`spend_ledger`) | Default |
|---|---|---|
| `FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD`, all planning together | `functional_test_planning` | 1.00 |
| `LLM_SPEND_ALLOWANCE_USD`, the whole application | `application` | unset |

Once either does not cover the next request, no request is sent and the plan is Blocked. Changing an allowance starts a new count. A model with no configured price cannot be held to an allowance, so it is refused; local providers are free. Costs are estimates from `backend/app/pricing.json`, not a provider's invoice.

Every request is recorded in `llm_requests` (kind `functional_test_plan`, with the plan, project and account): model, attempts, retries, tokens, estimated cost and outcome. A request cancelled or timed out in flight is recorded too and counted at its worst case.

The model receives the instruction and the registered scenarios. It never receives requirements or other project content. LangSmith tracing is switched off for the graph whatever the environment says. The prompt is `backend/app/prompts/plan_tests.txt`.

A scenario or criterion the model names must be exactly a registered identifier; assertions live in code and the model cannot change them.

A plan lasts 30 minutes, runs once, and is refused if the scenario or its script changed since. Only the person who asked for it can read or run it.

## Who may do what

| Permission | Allows | Preset roles |
|---|---|---|
| `functional_tests.run` | Plan, run and stop | Super User, Quality Engineer |
| `functional_tests.read` | Runs, history and evidence | Super User, Quality Engineer, Reviewer |
| `functional_tests.review` | Record a review | Super User, Reviewer |
| `functional_tests.report` | The quality report only: outcomes, criteria and reviews | Super User, QCoE Leader |

No other role holds any of them unless an administrator grants it on a membership. `read` also includes the report.

- A plan or run made for a project is governed by permissions on that project, evidence downloads included. Another project's run answers 404.
- A run for the whole organization needs the permission at organization scope.
- The project decides who may ask for and see a run. The run itself never reads or changes that project's data.
- One run at a time per organization; another request gets 409.
- The worker checks the requester's permission again before starting.
- Planning, starting, stopping and reviewing are audited (`functional_test.planned`, `.requested`, `.stopped`, `.reviewed`).

## API

| Method and path | Needs |
|---|---|
| `GET /api/functional-tests/scenarios` | `read` somewhere |
| `GET …/config` (environments, limits, spending) | `run` somewhere |
| `POST …/plans` `{"instruction" or "scenario_id", "project_id"?, "environment_id"?}` | `run` in that scope |
| `GET …/plans/{plan_id}` | the requester, with `run` |
| `POST …/plans/{plan_id}/run` | the requester, with `run`: the only way the API starts a run |
| `GET …/runs[?project_id=]`, `GET …/history`, `GET …/runs/{run_id}` | `read` on the run's scope |
| `GET …/report[?project_id=]` | `report` or `read` on the project |
| `POST …/runs/{run_id}/stop` | `run` on the run's scope |
| `POST …/runs/{run_id}/review` `{"decision", "comment"?}` | `review` on the run's scope; finished runs |
| `GET …/runs/{run_id}/evidence/{name}` | `read` on the run's scope; only files in the run's manifest |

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

**Retention.** Screenshots, traces and logs are deleted after `FUNCTIONAL_TESTS_EVIDENCE_DAYS` (30), or once `FUNCTIONAL_TESTS_EVIDENCE_RUNS` (100) newer finished runs have evidence. The run record, verdicts, steps and reviews are kept, and the report says the files were removed. The limit is applied when the worker starts and after each run; it covers only runs recorded in the configured results database.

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

The faults are permissions granted or withheld in the throwaway copy through `execute(options=…)`, which only tests can set: the API accepts no such field.

Scripts are in `frontend/tests/functional/`; `harness.mjs` holds what they share (step reports, evidence, traces, stop handling) and blocks the browser from any origin but the test application. Read screen content with a retrying `expect`, not a one-off read.

## Adding a scenario

Write a script that uses `harness.mjs` (`run`, `join`, `step`, `shot`, `note`). Add a `Scenario` in `scenarios.py` with its people, requirements, steps, expected behaviour, acceptance criteria and a verify function, and add a fault to `backend/tests/test_functional_scenarios.py` that proves it can fail. The selector and the planner offer it from then on. Claim in a criterion only what a named step or check looks at.

## Not built yet

- A model-written summary of results.
- Retention of plan and run records; only evidence files are removed.
- A testing environment other than the throwaway copy (for example a shared staging server).
- A way for one person to run another's plan.
- Running several scenarios as one plan: choose them one at a time.
- Running on another machine or in CI: Windows with Microsoft Edge is what has been exercised (`STUDIO_BROWSER_CHANNEL` selects another installed browser).
