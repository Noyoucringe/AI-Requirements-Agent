# Functional testing agent

Describe a test in words, review the plan it becomes, then run it in real browsers against a throwaway copy of this application and read the evidence. A model only chooses which registered scenario matches; everything that executes is fixed code in this repository.

## Turning it on

Build the client (`npm run build` in `frontend/`), set `FUNCTIONAL_TESTS_ENABLED=true` in `.env` and restart. It cannot be enabled together with demonstration mode. The **Functional testing** page then appears for people who hold one of its permissions (see below); with it off, the page and the API do not exist.

Planning uses the provider and model chosen in AI settings, so it can cost money with a hosted provider. Running a scenario calls no model.

The command line runs a scenario without an instruction, an account or a model key:

```powershell
.venv\Scripts\python.exe -m backend.functional_testing onboarding
```

It prints each step and database check, ends with `PASSED` or the reason, and names the evidence folder. It exits 0 only for a pass.

## Using the page

Instruction → planner → validated plan → your confirmation → Playwright → results and evidence. Nothing runs when a plan is made.

1. Choose the project and testing environment and describe what to test.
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
| `POST …/plans` `{"instruction", "project_id"?, "environment_id"?}` | `run` in that scope |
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

**Credentials.** A trace as the browser writes it contains typed passwords, session cookies and CSRF tokens. `backend/functional_testing/redaction.py` rewrites each one before it is kept, and the same values are removed from logs, step errors and the summary. A trace that cannot be read and checked is discarded and the result says so. The unredacted files exist only in the run's `raw/` folder while it runs; they are removed when it ends, or at the next start if the process died. They are never listed or served. Screenshots are kept as taken: password fields are masked by the browser.

## The onboarding scenario

Three browser sessions with separate cookies: the Super User signs in; a colleague registers with a synthetic Google identity and can reach nothing; the Super User is notified without reloading and assigns Business Analyst on one project; the colleague's open page enters that workspace, sees only that project and signs in again without a new role prompt; a third registrant checks the waiting page at phone and tablet widths. Eleven database checks then confirm roles, memberships, the notification, audit events and that no model was called.

The script is `frontend/tests/functional/onboarding.mjs`. Read screen content with a retrying `expect`, not a one-off read: a one-off read of the role list failed once before the list had loaded.

## Adding a scenario

Write a script that reports the same `step_started`, `step` and `result` JSON lines. Add a `Scenario` in `backend/functional_testing/scenarios.py` with its steps, expected behaviour, acceptance criteria (each naming the steps and database checks that verify it) and a verify function, and include a case that proves it can fail. The planner offers it from then on. Claim in a criterion only what a named step or check looks at.

## Not built yet

- More scenarios (requirement authoring and review, reviewer decisions, portfolio moves). With one scenario, most instructions are correctly Blocked.
- A model-written summary of results.
- Evidence, plan and run-record retention; nothing is deleted automatically.
- A testing environment other than the throwaway copy (for example a shared staging server).
- A way for one person to run another's plan.
- Running on another machine or in CI: Windows with Microsoft Edge is what has been exercised (`STUDIO_BROWSER_CHANNEL` selects another installed browser).
