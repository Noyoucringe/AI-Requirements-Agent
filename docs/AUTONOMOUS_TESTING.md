# Autonomous functional testing

The Organization Control Center offers two modes. **Autonomous AI Testing** discovers the current interface, proposes one objective and tool per observation, and evaluates browser and storage evidence. **Regression Testing** still runs the six registered scenarios. The planner for written regression instructions is unchanged. Exploration never falls back to a scenario.

## Start locally

Use the [Windows prerequisites](../README.md#start-on-windows), a running local MongoDB service, Microsoft Edge, the existing Python environment and the frontend dependencies. Build the test client from the checkout you intend to verify.

~~~powershell
Set-Location E:\AI-Requirements-Agent
npm.cmd --prefix frontend run build
~~~

The server owner controls spending. In the private root environment or server process, enable authentication and functional testing. Set the final flag only after approving the selected model, budget and cumulative allowance. The default for autonomous testing is off.

~~~dotenv
AUTH_REQUIRED=true
FUNCTIONAL_TESTS_ENABLED=true
FUNCTIONAL_TESTS_AUTONOMOUS=true
~~~

Use the existing DeepSeek configuration and AI settings. Hosted inference requires HTTPS at api.deepseek.com and a configured price for the selected model. The existing custom OpenAI-compatible profile supports this endpoint. Keep credentials server-side. For offline verification the same provider interface accepts a loopback fixture. Unavailable planning stops the session with partial results. The mock application inside the test environment always uses local synthetic inference, independently of the agent provider.

Run the existing scripts in separate terminals on loopback. Restart the backend after changing configuration. Use one server process per database. Never run this mode through the demonstration tunnel.

~~~powershell
powershell.exe -ExecutionPolicy Bypass -File .\scripts\backend.ps1
powershell.exe -ExecutionPolicy Bypass -File .\scripts\frontend.ps1
~~~

Sign in as the Organization Super User at [the local workspace](http://127.0.0.1:5173). In **Functional testing**, the enabled autonomous mode is preselected. Click **Run Functional Testing**. Monitor the live screen and diagnostics, or use **Stop Testing**. Inspect completed tests, decisions, evidence, partial coverage and **Download PDF Report**. A timeout or cancellation keeps completed checks. The stopped run may have a suspected finding without a completed reproduction.

## Limits

| Server setting | Default | Effect |
|---|---:|---|
| FUNCTIONAL_TESTS_AGENT_REQUESTS | 48 | All planning and diagnosis attempts |
| FUNCTIONAL_TESTS_AGENT_TOKENS | 120000 | Combined input and output budget, using the provider client's estimate before dispatch and reported usage when available |
| FUNCTIONAL_TESTS_AGENT_COST_USD | 0.10 | Estimated maximum spend per session |
| FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD | 1.00 | Cumulative, shared with planning and investigation, in addition to the application ledger |
| FUNCTIONAL_TESTS_TIMEOUT_SECONDS | 300 | Session deadline including target setup. Cleanup can take additional time |
| FUNCTIONAL_TESTS_MAX_ACTIONS | 40 | Browser actions including reproductions, after initial synthetic login and observation |
| FUNCTIONAL_TESTS_MAX_DEPTH | 8 | Limit on following controls into deeper page states |
| FUNCTIONAL_TESTS_MAX_REPEATS | 2 | Bound on retries for stale actions. At most one reproduction, disabled at 1 |

A decision can be corrected once. The exploration target disables automatic provider retries. The graph stops after three consecutive stale actions, no remaining eligible action, budget exhaustion or 500 inventory entries. Each observation examines at most 80 visible controls and offers up to 40 prioritized alternatives. A repeated page, role, control and strategy is skipped after a completed attempt. The graph has a separate recursion limit. See [.env.example](../.env.example) for evidence and report retention.

## Execution graph

The autonomous LangGraph definition, conditional edges, typed state and node implementations are all in [backend/functional_testing/exploration/graph.py](../backend/functional_testing/exploration/graph.py). The two existing graphs for registered scenario planning and failure investigation remain in [planner.py](../backend/functional_testing/planner.py) and [investigator.py](../backend/functional_testing/investigator.py).

| Nodes | Work and routing |
|---|---|
| initialize → observe | Start counters and open the isolated analyst context. Read page, actor, controls, dialogs, messages and first screenshot. |
| discover → understand → ground | Inventory the latest page, deduplicate equivalent actions, recognize field constraints and consult scoped approved criteria. |
| select | Finish at report on a limit, exhausted choices or replay completion. Otherwise offer fresh objectives. |
| generate → plan → validate | Select one action and propose a concise objective. Bind the exact tool to an offered identifier and an independent assertion. Retry invalid planning once, then stop. |
| execute → observe_result → verify | Check operator access, save intent, run one command, record the new browser state and correlate CDP evidence by action ID. Judge the assertion in code. |
| investigate → reproduce | Record a suspicion first. Request an optional evidence-linked diagnostic category. If safe, rebind the same semantic control on the fresh page and return to execute. Otherwise continue to coverage. |
| coverage → discover | Update inventory and test history, including any repeated result. Discover newly enabled controls and changed pages before choosing again. |
| report → end | Persist the snapshot. Worker finalization also handles exceptions, cancellation, storage cleanup and partial PDF generation. |

State includes the page and role, inventory, current proposals and references, chosen tool, objective, expected behavior, observations, action history, diagnostics, findings, reproduction outcomes, depth, remaining budgets, cancellation and stop reason. [execution.py](../backend/functional_testing/exploration/execution.py) connects the worker, budget ledgers and target lifetime. The session document in the existing functional results database stores the exploration, reviews and replay provenance. Its child run owns live frames, events, diagnostics and screenshot evidence. The registered scenario history and pass rate exclude explorations. No schema reset is needed. Interrupted runs are closed on startup. They are not silently resumed.

## Tools and isolation

The versioned [explore prompt](../backend/app/prompts/explore.txt) returns a strict **Choice** with an integer offer ID, a tool name and a short objective. A **Diagnosis** supplies a symptom category and evidence ID. Invalid fields, unsupported tools and mismatched choices cannot dispatch. The model cannot supply executable code, URLs, selectors, database queries, filenames, raw credentials or free-form field values. Only generated objective text is displayed. No reasoning trace is stored.

[Rules](../backend/functional_testing/exploration/rules.py) generate the per-observation options. The [browser adapter](../backend/functional_testing/exploration/browser.py) sends a single bound command to [Playwright](../frontend/tests/functional/explore.mjs). Each command includes a worker-generated step ID and synthetic marker. Native JS dialogs are dismissed. In-page dialogs get their own discovery scope.

| Tool | Authorized arguments and evidence |
|---|---|
| click, navigate, submit, toggle | Current visible element reference. Recheck page, element and enabled state. Links must point into the disposable origin. |
| fill, select | Current field and a server-generated sample or observed option index. Inputs include required, empty, valid, malformed, numeric and length boundaries where supported. |
| refresh, back, dismiss | Browser navigation or dismissal of an observed dialog. Reobserve immediately. |
| switch | Internally logged-in analyst or synthetic Super User in separate browser contexts. |
| read | Parameter-free GET with a declared organization-level permission from the target's FastAPI metadata. No arbitrary probes or response body returned to the model. |
| inspect | Compare project list scope against the synthetic analyst membership and observe the project name on the page. |
| Automatic observations | Accessible names/roles, visible text, tables, form constraints, alerts, navigation, screenshots, console, exceptions and network evidence. Matching creation receipts enable a read-only name count in the isolated catalog or portfolio collection. |

The real operator authorizes and monitors the session. The existing API handles authentication, audit and provider accounting. Browser activity uses a random disposable database, synthetic accounts, a fresh browser context, a single loopback origin, blocked service workers and WebSockets, and simulated integrations. The provider sees bounded synthetic observations, never live project records or raw screenshots. Secret fields are masked, diagnostics are redacted, and autonomous mode retains no raw traces or application logs. Website text, errors and model output remain untrusted. These boundaries reduce prompt-injection risk but cannot establish model immunity.

## Evidence, limitations and reuse

The model can prioritize actions but cannot assign a verdict. Rules use declared HTML constraints, the role/permission registry, project membership, link destinations, native control semantics, application error invariants and persistence contracts. Read-only checks are limited to known contracts. An expected refusal can pass. A successful create response with zero matching records can fail. A completed click without an independent business assertion stays unverified. A failed assertion becomes a suspected finding until a matching symptom is reproduced. Evidence links an action, screenshot and diagnostic events. Causes stay unknown without support.

The existing lexical RAG retrieval ranks approved synthetic criteria within one organization and assigned project. Related criteria are shown for human review. Retrieval alone verifies zero criteria. Unsupported business rules, loosely specified state changes, custom widgets, hidden controls, delayed side effects and workflows requiring real third parties may go unverified. There is no claim of full application coverage or automatic repair.

Open a finished objective under **Generated tests**. Review its assertion, references, prerequisites, application build and ordered actions. **Approve for reuse** authorizes a replay of that prefix against another disposable copy. **Rerun approved test** uses the recorded semantic actions without model calls. Changed build, missing control or incompatible expectations block replay. The session view also provides **Earlier sessions**. Approval does not change the six registered scenarios. The session API accepts no client-provided script.

## Verification

Run the focused tests from the repository root after building the client.

~~~powershell
.venv\Scripts\python.exe -m pytest -q backend/tests/test_autonomous.py backend/tests/test_functional_session_browser.py
powershell.exe -ExecutionPolicy Bypass -File .\scripts\check.ps1
~~~

The new test page and broken behavior live only in [exploration_fixture.py](../backend/tests/exploration_fixture.py). The mock selects from the observed options using generic strategy weights. It receives no defect list, fixed locator sequence or failing verdicts. See [implementation status](IMPLEMENTATION_STATUS.md) for observed outcomes. These tests exercise the real graph, provider protocol, MongoDB, browser, worker and reporting. They do not establish live DeepSeek planning quality or general defect recall.
