# Autonomous functional testing

The Organization Control Center offers two modes, chosen with two buttons under **Functional testing**.

- **Autonomous AI Testing** reads the current screen, chooses the next action and judges what happened from
  evidence. Nothing about the screens, fields or endpoints of the application is written into it.
- **Regression Testing** runs the six registered scenarios, the same way each time.

Exploration never falls back to a registered scenario.

## Enable it

1. Use the [Windows prerequisites](../README.md#start-on-windows): a local MongoDB service, Microsoft Edge,
   the Python environment and the frontend dependencies.
2. In the private root `.env` (or the server process), keep authentication on (the default) and set:

   ~~~dotenv
   AUTH_REQUIRED=true
   FUNCTIONAL_TESTS_ENABLED=true
   FUNCTIONAL_TESTS_AUTONOMOUS=true
   ~~~

   Demonstration mode must be off: the server refuses to start with both it and functional testing.
   The last flag approves model spending for exploration and is off by default. Exploration uses the
   configured AI provider; hosted inference must be `https://api.deepseek.com` with a priced model
   (for example `LLM_PROVIDER=custom`, `LLM_BASE_URL=https://api.deepseek.com`, `LLM_MODEL=deepseek-flash`).
3. Build the client: `npm.cmd --prefix frontend run build`. The throwaway copy under test serves this build,
   so rebuild after every frontend change.
4. Restart the backend, then sign in as the Organization Super User and select **Run Functional Testing**.
   No prompt, scenario, second account or terminal command is needed during a run.

## What a run does

The LangGraph definition, its conditional edges, state and nodes are in
[graph.py](../backend/functional_testing/exploration/graph.py).

| Nodes | Work and routing |
|---|---|
| initialize → observe | Start counters, sign the synthetic analyst in, read the first page. A page that fails while loading is reported and reloaded once. |
| discover → understand → ground | Add what this page shows to the inventory, drop actions already tried, and ground the approved criteria that concern the page's own controls (see *Requirements and expectations*). |
| select | Finish on a limit, on replay completion, or when no untried safe action remains on any page reached. |
| generate → plan → validate | Take the next routine or already planned step, or ask the model for a short plan of this page. A reply without a usable step is asked for once more, then the run stops. |
| execute → observe_result → verify | Run exactly that action, read the screen, network, console and storage, and let code assign the verdict. |
| investigate → reproduce | Record a failure as suspected. Reload, set the form up again and repeat it. The same symptom confirms it. A defect is reproduced and diagnosed once: when another control or role shows the same symptom, the test joins the defect and costs no further reproduction or request. |
| coverage → discover | Update the inventory and the page frontier, then look again. |
| report | Persist the snapshot. The worker also writes partial results after a stop, a timeout or a browser loss. |

## What is tried first

Every offered action is ranked from the meaning of the control, never from a screen or application name.

| Order | Actions | Model request |
|---|---|---|
| 1 | Direct permission probes and the project scope check | None |
| 2 | Input a form or workflow needs: fields of a form, text on a page with a button that acts, unset pickers | One plan |
| 3 | Submit, and buttons that start with a verb such as create, save, submit, generate or approve | One plan |
| 4 | Opening pages and other buttons | One plan |
| 5 | Delete, remove and similar | One plan |
| 6 | Filters, sorting, search, pickers already set, section headers, links to pages already seen | None, after everything above |
| never | Theme and menu toggles, a button or tile that opens what another already opened, and the same action on another row of a list that one row has already opened | |

One request returns up to six steps for the page in view. They run without another request while the page
stays the same; a failure, an unavailable control or a new page ends the plan. Moving on needs no request
either: the worker dismisses a dialog, returns to the page with the best untried action, or switches role
(at the latest halfway through the action limit).

A view control is one test, whichever value it is set to and on however many pages it appears. A dialog is
the same dialog whichever page opened it. A control of the navigation frame (`nav`, a navigation landmark
or the page banner) is tried once per role, and so is a button that asks for no change and is tied to no
row or form. The live view says for each objective whether the model chose it or it was a routine step.

## Requirements and expectations

Retrieval is scoped to the approved requirements of the project under test and to the reader's
`requirements.read` permission, and uses the application's own ranking: BM25 on terms plus the local
embedding model (when it is installed), combined by reciprocal rank fusion
([grounding.py](../backend/functional_testing/grounding.py)). Ranking alone attaches nothing. A criterion is
attached to a control only when the control's own subject words (interface words such as *new*, *save* or
*close* excluded on both sides) overlap the criterion's, or the embeddings agree closely. Each attachment
keeps the signals that justified it and the requirement revision it came from. One requirement is therefore
not attached to every button of a page because a word such as "new" occurs in both.

Before a control is used, the exact texts its criteria say the screen shows (the quoted phrases of the
"then" clause) are recorded on the test as its expected outcomes. After the action they are compared with
the screen. A text that was not there before and now is makes an otherwise unverified test **passed** by
requirement. A text that is absent decides nothing by itself.

A model may still quote a criterion, but only one that was grounded for the control it used. A test's
*objective* is what its check establishes; the model's own words are kept apart as its *intent*, so a
verdict is never reported against an objective that nothing checked.

Every unverified test says why: no expected outcome exists for the control, the server refused the action
for the account, the input was not kept, or the evidence is inconclusive. These are reasons, not passes.

## Who decides what

The model receives the page's text and field names, the actions worth choosing between (at most 24), the
last three results, the criteria and the remaining actions and requests. It returns offered identifiers with
their exact tools, a short objective for each and optionally a verbatim quote from a criterion saying what
should appear. It cannot supply code, URLs, selectors, field values or database queries, and it never
decides a verdict. Typed values are generated by the worker and are unique to each step, so they can be
found again in storage.

## What counts as a defect

| Finding | Evidence required |
|---|---|
| Uncaught exception, server error, broken link | A browser exception, a 5xx response or a 404/410 document during the action |
| Permission not enforced | A successful request to a route whose declared permission the account does not hold |
| Records of another project | A response record whose project the account is not a member of |
| Offered action refused | A write the page itself sent was refused with HTTP 403 for the signed-in account, unless an applying approved criterion documents that refusal and its text is shown |
| Wrong data returned | A name or title in a response differs from the stored record it identifies. Records listed inside another record are not compared |
| Saved but not stored | The change was acknowledged and no stored record holds the typed value |
| Duplicate records | One submission created two or more records holding its value |
| Invalid input accepted | A constraint the page declares was broken and the write was accepted |
| Success that did not happen | A success message although nothing was sent, or although the server refused |
| Approved outcome missing | The quoted text of an approved criterion did not appear on a page read in full (always **suspected**) |

- **Confirmed**: the same symptom happened again after a reload.
- **Suspected**: seen once, or resting on the model's choice of criterion.
- **Offered action refused** (minor): the page offered an account something the server then refused, so the page and the server disagree about what the role may do.
- **Expected refusal**: a 401/403/validation response the rules expect. Listed under errors, not as a defect.
- **Unverified**: nothing independent says what should happen. This is undocumented behaviour, not a pass.

Typing into a field and opening a page are recorded as steps ("entered", "visited"), not as passed checks.
A run that stops at a limit, or that left checks unverified, is not shown as passed. Causes stay unknown
unless a diagnostic event supports a lead, which is marked unverified.

## Limits

| Server setting | Default | Effect |
|---|---:|---|
| FUNCTIONAL_TESTS_MAX_ACTIONS | 40 (≤100) | Browser actions, reproductions included |
| FUNCTIONAL_TESTS_AGENT_REQUESTS | 48 (≤150) | Planning and diagnosis requests |
| FUNCTIONAL_TESTS_AGENT_TOKENS | 120000 | Input and output tokens together |
| FUNCTIONAL_TESTS_AGENT_COST_USD | 0.10 (≤2) | Estimated maximum spend per run |
| FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD | 1.00 | Cumulative, shared with planning and investigation |
| LLM_SPEND_ALLOWANCE_USD | unset | Cumulative for the whole application; applies as well when set |
| FUNCTIONAL_TESTS_TIMEOUT_SECONDS | 300 | Run deadline, test copy setup included |
| FUNCTIONAL_TESTS_MAX_DEPTH | 8 | How far controls are followed into deeper states |
| FUNCTIONAL_TESTS_MAX_REPEATS | 2 | Retries of an unavailable action; 1 disables reproduction |

With the defaults a run covers only part of the application. The report states how much was not tested.
Raise the action, request and time limits together for wider coverage. Automatic provider retries are off.

## Isolation

Each run starts a second copy of the application on a random loopback port with a random disposable
database, synthetic accounts, mock inference and no private settings or keys, and removes it afterwards.
The browser may reach only that origin. Other origins are aborted, WebSockets and service workers are
blocked, and routes that act outside the copy (functional testing, integrations, provider tests and
sign-in) answer 403. Controls that would disable or delete the run's own accounts, and download, upload,
password and API key controls, are skipped. Secret fields are masked and diagnostics redacted. One session
runs at a time, only the Organization Super User can start, read or stop it, and access is checked again
before every action. The live workspace is used only to sign in, authorize and record model usage.
Page text and model output are untrusted. These boundaries limit what prompt injection could do; they do
not make the model immune to it.

## Reviewing and reusing a test

Under **Generated tests**, review the assertion, references, build and ordered actions of a finished test.
**Approve for reuse** allows **Rerun approved test**, which replays those actions in a fresh copy without
the model. A rebuilt web client (a changed build) or a missing control blocks the replay. A server-side
change does not, so a server fix can be checked by rerunning. A failure from the very first page load has
no actions to replay: every run checks that load again. **Earlier sessions** keeps past runs.

## Benchmark

[backend/tests/benchmark](../backend/tests/benchmark) generates applications the explorer has never seen:
random names, paths and order, features that work and features with one of twelve planted defects. Which
section is broken is known only to the harness. The pages and their approved requirements are all the
explorer gets. Four applications are run (three with four defects each, one without any), and the harness
reports discovery, tests, detections, misses, false positives, precision, recall, requests, tokens, cost and
time.

~~~powershell
.\.venv\Scripts\python.exe -m backend.tests.benchmark.run --policy mock --out .studio\benchmark-mock
~~~

A live run calls DeepSeek and costs money. The benchmark has **not** been run live. It refuses to start
without the owner's budget, has a hard ceiling of USD 2.00 and divides the budget equally between the
applications. USD 0.50 is the recommended budget.

~~~powershell
.\.venv\Scripts\python.exe -m backend.tests.benchmark.run --policy live --env-file .env --approved-usd 0.50 --out .studio\benchmark-live
~~~

Every section has a requirement, working or not. The mock policy chooses by kind of control only and copies
the quoted outcome from a requirement that names the chosen button, using the generator's wording. It shows
that discovery and the checks work without a script, not how well a real model explores or reads
requirements; the wrong-state defect in particular shows only that a quoted outcome is checked. A restricted
section's requirement says what a refusal shows, so a page that does not refuse is reported both as an
access defect and against that requirement.

### Where a run's actions and requests go

The benchmark says what the explorer finds. This says what it spends. It explores the product's own test
copy for the given number of actions with a stand-in that answers every request with the first offered
controls, so it shows what the worker does with a model that exercises no judgement. It is free and needs
Edge. The report lists every action, who took it (the model, its plan or the worker), the pages reached,
the requests and an estimate of their input tokens.

~~~powershell
.\.venv\Scripts\python.exe -m backend.tests.benchmark.efficiency --out .studio\efficiency --max-actions 100 --plan 6
~~~

`--plan` is the number of steps in each reply. A form's submit button is often disabled until its fields
are filled, so a plan can fill the form but cannot yet include the submit: such a form costs two requests.

## Limitations

- Coverage is partial and there is no claim of finding every defect.
- The product's test copy holds one synthetic approved requirement. Real requirements are never copied into
  it or sent to the model, so requirement checks mainly apply where such requirements are seeded.
- Wrong state changes are caught only when an approved criterion quotes the expected outcome.
- Criteria are ranked by keyword; the test copy does not use embeddings.
- Workflows that need several pages of setup, real third parties, delayed side effects, custom widgets,
  file uploads or downloads are largely untested, and date and time inputs are not filled.
- The benchmark's defect kinds were written together with the checks that detect them. It measures whether
  the explorer reaches and checks them, not how it does on a defect nobody anticipated.

## Verification

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q backend/tests/test_autonomous.py backend/tests/test_functional_session_browser.py
powershell.exe -ExecutionPolicy Bypass -File .\scripts\check.ps1
~~~

See [implementation status](IMPLEMENTATION_STATUS.md) for observed results.
