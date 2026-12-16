# Functional testing agent: foundation

It runs a scripted multi-user scenario in real browsers against a throwaway copy of this application and records what happened, with evidence. There is no planner and no screen for it yet.

## Running it

Build the client once (`npm run build` in `frontend/`), have MongoDB running on this machine, then:

```powershell
.venv\Scripts\python.exe -m backend.functional_testing onboarding
```

The command prints each step and database check, ends with `PASSED` or the reason, and names the evidence folder. It exits 0 only for a pass. It needs no account and no model key.

To start runs through the API instead, set `FUNCTIONAL_TESTS_ENABLED=true` in `.env` and restart the application. It cannot be enabled together with demonstration mode.

| Method and path | Permission |
|---|---|
| `GET /api/functional-tests/scenarios` | `functional_tests.read` |
| `POST /api/functional-tests/runs` with `{"scenario": "onboarding"}` | `functional_tests.run` |
| `GET /api/functional-tests/runs`, `GET …/runs/{run_id}` | `functional_tests.read` |
| `GET …/runs/{run_id}/evidence/{name}` | `functional_tests.read` |

Both permissions are administrative and only the Organization Super User holds them. `POST` needs the usual CSRF header, writes a `functional_test.requested` audit event, and answers 409 while another run is unfinished. The worker checks the requester's permission again before starting anything.

## Isolation

- Each run has its own application process on a free loopback port and its own database, `requirements_studio_ft_<32 hex>`. Teardown drops that name pattern and nothing else.
- Only a MongoDB server on this machine is accepted.
- The application under test reads no `.env` and inherits no setting, key, token or password from the parent process. Inference is the repository's loopback mock; Google sign-in is replaced by a verifier that accepts only `@example.test` identities. The Super User password is random per run.
- A request chooses a scenario by name. It cannot supply an address, script, selector or database.
- Run records live in a separate database (`<MONGODB_DATABASE>_ft`, or `FUNCTIONAL_TESTS_DATABASE`), collections `functional_test_runs` and `functional_test_steps`. No product collection or schema version changes.

## Results and evidence

A run ends as `passed`, `failed` (the application did not behave as required), `error` (the run could not be carried out) or `interrupted`. `passed` needs every listed step to pass, no uncaught page error or 5xx response, and every database check to hold. A finished run is never rewritten. Unfinished runs left by a stopped process are closed, and their databases removed, the next time the same owner starts.

Evidence is in `.studio/functional-tests/<run_id>/`: screenshots (including every participant's screen when a step fails), `summary.json`, `application.log` and `browser.log`. The run record lists each file with its size and SHA-256.

## The onboarding scenario

Three browser sessions with separate cookies: the Super User signs in; a colleague registers with a synthetic Google identity and can reach nothing; the Super User is notified without reloading and assigns Business Analyst on one project; the colleague's open page enters that workspace, sees only that project and signs in again without a new role prompt; a third registrant checks the waiting page at phone and tablet widths. Eleven database checks then confirm roles, memberships, the notification, audit events and that no model was called.

The script is `frontend/tests/functional/onboarding.mjs` (formerly `frontend/tests/onboarding.mjs`). Read screen content with a retrying `expect`, not a one-off read: a one-off read of the role list failed once before the list had loaded.

## Adding a scenario

Write a script that reports the same `step` and `result` JSON lines, add a `Scenario` with its required step identifiers and database checks in `backend/functional_testing/scenarios.py`, and include a case that proves it can fail.

## Not built yet

- LangGraph planning. It should choose among registered scenarios and summarise results, not produce code or selectors. Any model call needs the usual budget controls.
- A frontend page: start a run, follow steps, view evidence.
- More scenarios (requirement authoring and review, reviewer decisions, portfolio moves).
- Evidence and run-record retention; nothing is deleted automatically.
- Who besides the Super User may run tests.
- Running on another machine or in CI: Windows with Microsoft Edge is what has been exercised (`STUDIO_BROWSER_CHANNEL` selects another installed browser).
