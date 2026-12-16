# Functional testing agent

Describe a test in words, review the plan it becomes, then run it in real browsers against a throwaway copy of this application and read the evidence. A model only chooses which registered scenario matches; everything that executes is fixed code in this repository.

## Turning it on

Build the client (`npm run build` in `frontend/`), set `FUNCTIONAL_TESTS_ENABLED=true` in `.env` and restart. It cannot be enabled together with demonstration mode. The Super User and Quality Engineer workspaces then show **Functional tests**; with it off, the page and the API do not exist.

Planning uses the provider and model chosen in AI settings, so it can cost money with a hosted provider. Running a scenario calls no model.

The command line runs a scenario without an instruction, an account or a model key:

```powershell
.venv\Scripts\python.exe -m backend.functional_testing onboarding
```

It prints each step and database check, ends with `PASSED` or the reason, and names the evidence folder. It exits 0 only for a pass.

## Using the page

1. Choose the project and describe what to test.
2. **Create plan.** The plan shows the scenario, its steps, the acceptance criteria the run verifies, related criteria from that project's approved requirements (for comparison only), the time limit and what planning used. A **Blocked** plan says why and cannot be started.
3. **Start run.** Steps update as they finish; **Stop run** ends it and removes the test environment.
4. Read the report: each criterion as passed, failed or not verified, database checks, step notes, screenshots and log files.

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

The model receives the instruction and the registered scenarios. It never receives requirements or other project content. LangSmith tracing is switched off for the graph whatever the environment says. Each model request is recorded in `llm_requests` with kind `functional_test_plan`. The prompt is `backend/app/prompts/plan_tests.txt`.

A plan lasts 30 minutes, runs once, and is refused if the scenario or its script changed since. Only the person who asked for it can read or run it.

## Who may do what

`functional_tests.read` and `functional_tests.run` are held by the Organization Super User (everywhere) and by a Quality Engineer on their assigned project. An administrator can also grant them on a membership.

- A plan or run made for a project is governed by permissions on that project. A Quality Engineer must choose their project and cannot see or stop another project's runs.
- A run for the whole organization needs the permission at organization scope.
- The project decides who may ask for and see a run. The run itself never reads or changes that project's data.
- One run at a time per organization; another request gets 409.
- The worker checks the requester's permission again before starting.
- Planning, starting and stopping are audited (`functional_test.planned`, `.requested`, `.stopped`).

## API

| Method and path | Needs |
|---|---|
| `GET /api/functional-tests/scenarios` | `read` somewhere |
| `POST /api/functional-tests/plans` `{"instruction", "project_id"?}` | `run` in that scope |
| `GET /api/functional-tests/plans/{plan_id}` | the requester, with `run` |
| `POST /api/functional-tests/plans/{plan_id}/run` | the requester, with `run` |
| `POST /api/functional-tests/runs` `{"scenario", "project_id"?}` | `run` in that scope; skips planning |
| `GET /api/functional-tests/runs[?project_id=]`, `GET …/runs/{run_id}` | `read` on the run's scope |
| `POST …/runs/{run_id}/stop` | `run` on the run's scope |
| `GET …/runs/{run_id}/evidence/{name}` | `read` on the run's scope |

`POST` needs the usual CSRF header.

## Isolation

- Each run has its own application process on a free loopback port and its own database, `requirements_studio_ft_<32 hex>`. Teardown drops that name pattern and nothing else.
- Only a MongoDB server on this machine is accepted.
- The application under test reads no `.env` and inherits no setting, key, token or password from the parent process. Inference is the repository's loopback mock; Google sign-in is replaced by a verifier that accepts only `@example.test` identities. The Super User password is random per run.
- A request cannot supply an address, script, selector or database.
- Plan and run records live in a separate database (`<MONGODB_DATABASE>_ft`, or `FUNCTIONAL_TESTS_DATABASE`). No product collection or schema version changes.

## Results and evidence

A run ends as `passed`, `failed` (the application did not behave as required), `error` (the run could not be carried out) or `interrupted` (stopped, or its process ended). `passed` needs every listed step to pass, no uncaught page error or 5xx response, and every database check to hold. A finished run is never rewritten. Unfinished runs left by a stopped process are closed, and their databases removed, the next time the same owner starts.

Evidence is in `.studio/functional-tests/<run_id>/`: screenshots (including every participant's screen when a step fails), `summary.json`, `application.log` and `browser.log`. The run record lists each file with its size and SHA-256.

## The onboarding scenario

Three browser sessions with separate cookies: the Super User signs in; a colleague registers with a synthetic Google identity and can reach nothing; the Super User is notified without reloading and assigns Business Analyst on one project; the colleague's open page enters that workspace, sees only that project and signs in again without a new role prompt; a third registrant checks the waiting page at phone and tablet widths. Eleven database checks then confirm roles, memberships, the notification, audit events and that no model was called.

The script is `frontend/tests/functional/onboarding.mjs`. Read screen content with a retrying `expect`, not a one-off read: a one-off read of the role list failed once before the list had loaded.

## Adding a scenario

Write a script that reports the same `step_started`, `step` and `result` JSON lines. Add a `Scenario` in `backend/functional_testing/scenarios.py` with its steps, expected behaviour, acceptance criteria (each naming the steps and database checks that verify it) and a verify function, and include a case that proves it can fail. The planner offers it from then on. Claim in a criterion only what a named step or check looks at.

## Not built yet

- More scenarios (requirement authoring and review, reviewer decisions, portfolio moves). With one scenario, most instructions are correctly Blocked.
- A model-written summary of results.
- Evidence, plan and run-record retention; nothing is deleted automatically.
- A way for one person to review and run another's plan.
- Running on another machine or in CI: Windows with Microsoft Edge is what has been exercised (`STUDIO_BROWSER_CHANNEL` selects another installed browser).
