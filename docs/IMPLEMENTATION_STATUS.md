# Implementation status

## Phase 7, real-browser verification of the workspace (21 December 2026)

`backend/tests/test_workspace_visual.py` (script `frontend/tests/workspace-visual.mjs`) drives the production build in
Microsoft Edge against the real API and worker, a login-protected loopback fixture and no model: a Business Analyst requests
access, the Super User approves it, the analyst's workspace unlocks without signing in again, and the Super User imports,
approves and runs a smoke suite and reads the results. Every screen is checked at desktop (1360), tablet (820) and phone (390)
widths in light and dark for sideways scrolling and for content outside the screen; set `STUDIO_UI_SCREENSHOTS` to a folder to
keep a picture of each. **Earlier unit tests had mocked the network by URL suffix and the browser found six defects they had
not**, all fixed and covered:

- Every call of the access flow, the environment list and the applications list sent `/api/api/...` (the client adds `/api`
  itself): a granted or waiting person saw "Access could not be checked: Not Found" and the Super User saw no applications.
- The project defaulted to an empty value when the catalog was still loading (a reload, a deep link), so no application was
  listed until the project was picked again.
- Two siblings in the workspace shared a React key once an application was chosen, so the testing panel was **duplicated again
  on every re-render** (forty copies after a minute).
- A person granted access was shown the Run button disabled ("Autonomous testing is for the signed-in Organization Super
  User") because the client ignored the server's `environment_unavailable`, which is the answer for an authorized application.
- A smoke run was refused when the autonomous switch (model spending) was off, though it asks no model.
- On a phone the top bar showed a clipped role name instead of the page name.

A smoke session now has its own results panel ("Smoke suite results": cases run, failed cases, the self-healed controls and
"no model was used"), not the autonomous wording about discovered features and model usage. `backend/tests/fixtures/serve.py`
serves a fixture application on loopback for a live demonstration. The walkthrough, demonstration script and measured results are
in [PRESENTATION_WALKTHROUGH.md](PRESENTATION_WALKTHROUGH.md).

**Wide regression run.** The 221 functional-testing, access, RBAC and workspace tests were run in two pieces (the first was cut
by a time limit at its first browser test; the second picked up from there): 136 passed in the first, and in the second 81
passed and 4 failed. One failure was real: `frontend/tests/functional-ui.mjs` (the Quality Engineer, Reviewer and QCoE Leader
walk-through of the plans-and-results screen) still clicked menu entries named before the roles shared one "Functional Testing"
entry, and the plans and results now sit in a collapsed section of the workspace; the script now uses the sidebar entry, opens
that section and passes. The other three (`test_functional_visual.py`, visible mode and lost or cancelled browser) failed
because an Edge renderer left behind by a test run I had interrupted was still alive; with it stopped, all seven tests in that
file pass. That file's tests check that no browser process is left behind and would catch a real leak the same way.

**Fresh checkout (21 December 2026).** A clone of `origin/main` at `675ee52` in an empty folder, set up only with the documented
`scripts\setup.ps1` (319 seconds; a copy of `.env.example` pointed at a scratch MongoDB on a spare port), started its API with
`scripts\backend.ps1` (health check answered), and passed `npm run build`, `npm run lint`, 189 client tests, `ruff check backend`
and 12 backend browser tests (smoke import and run, the workspace visual test, device profiles, the three-application
benchmark). The primary MongoDB and the live database were not touched.

Not verified here: the layout of the PDF reports as rendered pages (text and structure only), a screen reader, a real
phone, and any hosted model. The brand logos are not in the repository (`frontend/public/brand` is git-ignored), so every
logo request returns 404 in a fresh checkout.

## Phase 7, P6 (part 1): smoke-suite execution and self-healing (21 December 2026)

An approved smoke suite (spreadsheet in the fixed grammar, imported and approved by a person as before) now runs on an
authorized application: `POST /api/functional-tests/sessions` with `{"strategy": "smoke", "environment_id", "suite_id", "device"}`.
`backend/functional_testing/exploration/smoke_run.py` carries each case out in the same browser, one step at a time, finding
every control by the label the sheet gives. **No model is used** (zero requests, no spending allowance needed); the environment's
authorization, scope, permitted writes and limits apply exactly as for the explorer. The workspace has a "Smoke suite" panel
(import, approve exactly what was imported, run).

- A case whose steps and expectations hold is `passed`; a failed expectation is `failed` and becomes a defect (rule `smoke`,
  severity from the case's priority); a control that cannot be found, or an option that is missing, is `unverified` with the
  reason; an action the page refused is `blocked`.
- **Self-healing** (`heal.py`, now wired): when a label is not found, a control is accepted only if it is plainly the same
  (same role, nearly the same words) and the only such candidate; where several controls share the label, the one in the form
  last filled is used. The repair applies to that run only, is written in the case result and `exploration.healed`, and the
  approved step is never rewritten. Anything less certain is reported as unverified for a person to decide.
- Results use the autonomous result shape, so the per-session and consolidated reports, Excel and defect review work on them.

Verified (`backend/tests/test_smoke_run.py`, real browser, login-protected register fixture): five cases give 3 passed
(one through a healed label), 1 failed (an expectation that does not hold, reported as a defect), 1 unverified (a control that
is not there); zero model requests; the two registrations really exist in the application; an unapproved suite is refused (409).

Not built in P6: **human-assisted Dev Tunnel sign-in** (a person signs in in a visible browser and the agent continues with that
session). The workspace still diagnoses a tunnel that asks for sign-in and stops; it never bypasses it. The QCoE / generic engine
split is a boundary in the code (`exploration` and `external` know nothing of Requirements Studio's data; the Studio adapter is
`exploration/browser.py` and `environment.py`), not a separate package.

## Phase 7, P5: consolidated PDF and Excel reports (21 December 2026)

`backend/functional_testing/consolidated.py` builds one report over one application and one to four device profiles (one
finished session per profile), served by `GET /api/functional-tests/reports/consolidated.pdf|.xlsx?sessions=FTS-...&sessions=...`
(same permission and ownership rule as the per-session report; sessions of two applications or two sessions of one device are
refused; audited). The workspace shows both links once finished sessions exist on the chosen application.

- **PDF**: cover page (application, sanitized address, device profiles with the emulation note, requester, date, sessions);
  A executive summary per device; B defects grouped by severity, each with the devices it was found on / not found on, steps,
  expected/actual, network and console evidence, screenshots; C device comparison; D requirement traceability; E untested
  functionality; F AI usage and cost per device; G limitations.
- **Excel**: Summary; Test cases; Defects; Device comparison (a device that was not tested says "Not tested", never "passed");
  Requirement traceability; Coverage. Every cell that came from the application or a model is text, never a formula.
- The address is reduced to scheme, host, port and path: credentials, query and fragment (tokens) never reach a report.
- The per-session Excel download and the per-session PDF now also name the application, the address and the device profile.

Verified: 5 tests in `backend/tests/test_consolidated_report.py` (builders on synthetic two-device sessions, PDF text extracted
and checked for every section, no secret in the PDF, workbook sheets and comparison cells, HTTP: same-application rule,
permission, audit). The PDF was verified by extracting its text, not by looking at rendered pages.

Found and fixed on the way: a session started on an authorized application was stored with strategy `environment`, which the
results panel, the owner check and the approval of generated tests do not recognise (they know `autonomous` with an
environment). It is now stored as `autonomous`; sessions already stored as `environment` are not migrated.

## Phase 7, P4: device profiles (21 December 2026)

A session can run as Desktop, Android phone (Pixel 7), iPhone (iPhone 14) or Tablet (iPad), chosen in "B. Testing
configuration". **This is browser emulation, not native mobile application testing**: the same browser engine with the device's
screen, pixel ratio, touch input and user-agent (Playwright device descriptors, `backend/functional_testing/devices.py`,
`frontend/tests/functional/explore.mjs`). It finds layout and responsiveness problems at that screen. It does not exercise
a real device's operating system, keyboard or browser engine, and the UI, the audit record and the results say so.

- `POST /api/functional-tests/sessions` takes `device` (default `desktop`; anything else is refused). It is stored on the
  session, passed to the browser process, written into the exploration result, and shown on the results panel.
- New generic check, `layout`: the page is wider than the screen the browser measured (`scrollWidth` against the layout
  width, more than 8 px), reported as "Page width (<page>)" with the screen width in the text.
- Verified (real browser, mock model, loopback shop fixture with a fixed 700 px layout available on request): the same
  application is reported on an Android phone (412 px) and not on a tablet (810 px) or a desktop; a responsive shop on an
  iPhone gives no layout finding and no false positive (`backend/tests/test_device_profiles.py`, 3 tests).
- Not built: running several devices in one request (start one session per device), tap-target size findings (the count of
  controls under 24 px is measured but not reported), device comparison in the report (P5).

## Phase 7, P3: multi-step, stateful autonomous testing (21 December 2026)

The autonomous explorer now remembers what it saw and typed, and judges an action against the pages before it. The code is
`backend/functional_testing/exploration/workflow.py`, hooked into the explorer's `verify` and `select` nodes; the driver
(`frontend/tests/functional/explore.mjs`) now reports the rows of every visible list and table. Nothing in it names an
application, a page, a field or a planted defect. It reads rows and totals, the words a control and a message use, and
which list a message names.

What it checks:

- **Totals** (`arithmetic`): a "total" that is not the sum of the amounts on the lines of the list above it.
- **Removal** (`removal`): a row whose Remove/Delete/Cancel control reported success but is still listed. It is only tried on
  rows this run created (existing rule for authorized applications).
- **Claims** (`unsaved`): when a page says a record was kept ("Order placed."), the agent goes to the earlier-seen list whose
  title shares a word with the message and fails if that list is exactly what it was. Lists with paging controls are skipped,
  because a new record may be on another page. Refusal messages and "Added to cart" style messages are not claims on an
  unrelated list.
- A plain text field whose label asks for an e-mail address, phone number or website is now given a value of that kind
  (before, "Email" typed as plain text produced a refused checkout, so no valid order was ever placed).

Benchmark, three structurally different local fixture apps, mock label-blind model (these are **mock-model** results, not
DeepSeek performance), planted defects kept out of the agent's inputs, `ENV_RUN_VERBOSE=1 pytest backend/tests/test_environment_runs.py`:

| | before P3 | after P3 |
|---|---|---|
| shop (5 planted) | 2 | 4 (adds cart total, remove does nothing) |
| register (5 planted) | 2 | 2 |
| appointments (3 planted) | 1 | 2 (adds cancel does nothing) |
| **total** | **5 of 13** | **8 of 13** |
| false positives on the three healthy variants | 0 | 0 |

Still missed, honestly: the placed order not stored (the blank-name probe places the order and empties the cart, so the later
valid checkout and its list check never happen), a record deleted from a paged list, a duplicate e-mail accepted twice, a
search that ignores its term, and a double booking. None of them is detected by a generic check yet. `FLOOR` in the
benchmark is raised to the demonstrated 4 / 2 / 2.

Also fixed: the browser test for the one-click panel (`functional-session.mjs`) still looked for it on the dashboard; it now
opens the Functional Testing workspace (passes: 2). New unit tests: `backend/tests/test_workflow_checks.py` (5).

## Phase 7, P2: access to functional testing for all eight roles (21 December 2026)

**Added.** The Super User runs everywhere; a Quality Engineer runs on the projects they are assigned to; Organization User, Portfolio Owner, QCoE Leader, Business Analyst, Reviewer and Project Member ask the Super User for one project at a time. Requests, approval, rejection with an optional reason, controlled re-request (one minute), revocation that stops running sessions, notices through the existing bell and toast, and a management section on the Functional Testing page. Details and rules: [FUNCTIONAL_TESTING_ACCESS.md](FUNCTIONAL_TESTING_ACCESS.md). Two additive collections in the results database, with a read-only dry run (`python -m backend.functional_access_plan`); nothing was applied to a live database.

**Verified (scratch MongoDB on port 27018, no model, no browser):** 7 backend tests with a real session for each of the eight roles (default or request state per role, duplicate and self-approval refusal, one winner among eight simultaneous decisions, approval unlocking the same signed-in session, rejection reason and cooldown, revocation stopping a running session and removing access, cross-project and unauthorized-environment refusal, audit trail, dry run writes nothing); the existing session, autonomous, RBAC and workspace tests were adjusted only where they assumed a Super-User-only 403; 185 client tests including the request, waiting, automatic unlock and decision flows; type-check, lint and ruff clean.

**Not claimed:** the full flow was not yet driven in a real browser against a running backend; the dashboard shows no separate pending counter.

## Phase 7, P1: the AI Functional Testing workspace and connection validation (21 December 2026)

**Added.** `POST /api/functional-tests/environments/{id}/connect` reads the start page of an authorized environment from the testing server (address checked and pinned like a run, no redirect followed) and explains the outcome: reachable, sign-in required, backend down, not found, timeout, unreachable, TLS or network error, redirect to another site, and for `*.devtunnels.ms` hosts the tunnel sign-in page, the tunnel warning page and an expired or missing tunnel. The tunnel's sign-in and warning pages are reported, never bypassed. The client has a dedicated *Functional Testing* page for every role (sidebar entry and a prominent dashboard button): A. application configuration (project, application, Validate Connection, authorize, add an application with URL, scope, credential reference, permitted changes), B. testing configuration, then the existing live execution, diagnostics, results, PDF and Excel download, and the Regression history of Requirements Studio. A person without execution access sees the results they may read and an honest explanation.

**Verified:** 14 connection tests (classification of every state, a real loopback read, forbidden address never contacted, route RBAC and audit); 184 client tests, type-check, lint and production build pass; the page was rendered in a real browser at desktop and 375 px widths against stubbed responses (layout and design language checked; not yet against a running backend).

**Not built / not claimed:** a person-assisted sign-in for a tunnel that requires one (the page says so); mobile and tablet device profiles (listed as unavailable); running on a specific page only; optional requirement upload and free-text instructions (not offered, because nothing consumes them yet); the access request workflow, so a role without execution access cannot yet ask for it.

## Phase 7, milestone 6: client screens (21 December 2026, `feature/requirement-driven-testing`, not pushed)

**Added** to the Organization Control Center, in the existing design language and components: a *Testing environments* panel (list per project, add an environment with a credential **name** and permitted changes, Validate, Authorize, Revoke, and *Start testing* only for an authorization that is current) shown to roles holding `testing_environments.read`, with management shown only to those who hold `.manage`; and a *Defect review* section in the autonomous session results (approve, reject or ask for investigation with a note, publish an approved defect to Jira, download the Excel report). The client never receives or sends a password. The server remains the authority: every button's route is checked there.

**Verified:** type-check, lint, and 33 client tests (3 new) pass. Not checked in a browser by a person in this milestone; the screens were not screenshotted against the Thought Frameworks palette and need that review.

**Still not built:** executing approved smoke suites, wiring healing into a running session, video evidence handling, the QCoE package split, a client screen for smoke import, and a measured benchmark with a real model.

## Phase 7, milestone 5: smoke-test import and a locator-healing policy (21 December 2026, `feature/requirement-driven-testing`, not pushed)

**Added.** `/api/functional-tests/smoke`: upload an `.xlsx` or `.csv` (2 MiB, 500 rows, 30 columns), preview it with a suggested column mapping, save it as a pending suite, and approve exactly what was imported (a suite with a case that has a problem, or one that changed since it was read, cannot be approved; one file is imported once per project). The sheet is data: steps are lines of a fixed grammar (`open /path`, `click "Label"`, `fill "Label" with "value"`, `select "Label" option "value"`, `expect text "…"`, `expect page /path`); an address of another site, a secret field or value, a formula-looking line, or a case that checks nothing is reported against its row and never interpreted. Super User only. A CSV template can be downloaded. New collection `functional_test_smoke_suites` (additive, one unique index). `heal.py` is the policy for a control that is no longer found: the same role and nearly the same words, and no close rival, is used **for that run only**; anything else is refused with the closest name; nothing is picked silently and nothing changes a recorded step.

**Verified:** 4 tests (preview/mapping/grammar, Excel and limits, the API with RBAC, audit and approval rules, healing decisions) with synthetic sheets only.

**Not built, and so not claimed:** *executing* an approved suite in a browser and downloading its results, and wiring the healing policy into a running session. Both need a step executor in the driver; the approved suites and the policy are ready for it.

## Phase 7, milestone 4: defect review, mock-verified Jira publishing, Excel report (21 December 2026, `feature/requirement-driven-testing`, not pushed)

**Added.** A defect an autonomous session reports is a suspicion until a person decides. `GET /api/functional-tests/sessions/{id}/defects` lists them with review state and history; `POST .../defects/{id}/review` records `approved`, `rejected` or `needs_investigation` (a note is required for the last two) guarded by a version so two reviewers cannot both win, with approval and rejection final; every decision is audited. `POST .../defects/{id}/publish` creates a Jira issue only for an approved defect, only for the Super User (new administrative permission `functional_tests.publish`, matrix regenerated, 83 permissions), through the REST adapter in `jira.py`: the address passes the same destination rules as environments, the account is a credential reference read on the server, an issue is found by a label derived from organization, session and defect before one is created, so a repeat or a retry after a lost answer never makes a second issue, and an error never carries a credential or a response body. `GET .../report.xlsx` returns Summary, Test execution, Defects and Coverage sheets; no cell is a formula (values that start with `=`, `+`, `-` or `@` are written as text with a leading apostrophe). Evidence stays on the server; the sheet names it. Settings: `FUNCTIONAL_TESTS_JIRA_URL`, `_PROJECT`, `_CREDENTIAL`, `_ALLOW_LOOPBACK` (off by default; nothing is contacted until set). The new collection `functional_test_defect_reviews` is additive (one unique index, created at start-up); no existing document changes.

**Verified** against a mock Jira on loopback only (`backend/tests/fixtures/jira_mock.py`): idempotent publish, wrong account and 503 without leaking the secret, refusal of metadata and non-allowed loopback addresses, nothing sent before approval, audit trail, workbook with no formula cell, version conflicts. No real Jira exists in this verification, so the field names and issue type ("Bug") of a real project are untested. 44 tests across RBAC, access, environments and defect review passed.

**Not built:** the client screens for review/publish, the PDF carrying the review state, video evidence handling, smoke import, self-healing locators.

## Phase 7, milestones 2 and 3: sessions on authorized environments, three fixture applications, a measured benchmark (21 December 2026, `feature/requirement-driven-testing`, not pushed)

**Added.** `strategy: "environment"` starts an autonomous session on an authorized environment of any web application: the same explorer, rules, grounding, diagnostics and allowances, with `ExternalBrowser` in place of the disposable Studio copy and the origin allow-list, scope, permitted changes, credential reference, video/trace options and per-environment limits enforced server side and in the driver. See [TESTING_ENVIRONMENTS.md](TESTING_ENVIRONMENTS.md). `backend/tests/fixtures/sites.py` serves three structurally different loopback applications (shop, customer register with sign-in, appointment book) with controlled defects known only to the test harness; `test_environment_runs.py` runs the real explorer in real Edge against each, healthy and defective.

**Faults the measurement exposed and this milestone fixed** (each has a unit or browser test): a quoted confirmation was expected as the message of a refused value; a redirect after a form post was counted as a refusal, and later as an acceptance; a third-party script from another origin made a case unverified; a repeated message was not seen as new after a page was rebuilt; a refusal that named another field was accepted as proof; a sentence naming several fields bound every rule to every field and kept only the longest label; names such as Date and Time were dropped as interface noise; other fields were left empty when a case was sent, so an empty neighbour caused the refusal; a navigation link to sign out was followed; a removal could touch data that was already there; permitted-change expressions were not anchored to whole paths; the PDF report failed on a quote without a quote field.

**Measured** (label-blind mock model, local fixtures, no paid call): healthy runs, 0 failures and 0 false positives in all three applications; defective runs, 5 of 13 planted defects found with 0 false positives (shop 2/5, register 2/5, appointments 1/3), 2 to 5 model requests, 25 to 40 s per session. The eight misses need state across steps (a total after two additions, an order appearing, a removal, a search filter, a duplicate email, double booking, cancellation). This says nothing about a real model. 66 tests across the autonomous, driven, grounding, environment, RBAC and access suites passed; `ruff check backend` passed.

**Not built:** stateful multi-step checks, defect review lifecycle, Jira adapter and mock, Excel report, video post-processing beyond the storage hooks, smoke-test import, self-healing locators, the client screens, the QCoE package split of the generic engine.

## Phase 7, milestone 1: testing environments, permissions and validation (21 December 2026, `feature/requirement-driven-testing`, not pushed)

**Added.** Permissions `testing_environments.read` (Quality Engineer, Reviewer, QCoE Leader at their projects), `.manage`, `.validate` and `.authorize` (administrative, Super User only): 82 permissions, 38 administrative and 44 content; the role matrix was regenerated. `/api/functional-tests/environments` lists, creates, changes and archives an environment of a project, validates it and authorizes or revokes it, each checked on the server against the environment's project and audited. An environment holds origins, scope paths, permitted changes, limits and a credential reference; a secret in a request is dropped, never stored, and the reference is shown only to those who manage. An authorization covers the settings it was given: changing an origin, scope, account, permitted change or evidence option withdraws it; shortening a limit does not. Refused on the server: production types, http outside a local fixture, credentials or fragments in an address, literal or internal addresses, hosts with no sign of being a test copy (unless an administrator confirms), names that resolve to metadata, link-local or private addresses, this application's own ports, and a permitted change that covers every path. Validation resolves names only; it opens no browser and sends no request to the application.

**Checks.** 2 new tests (API with a stand-in resolver and a configuration test), 33 RBAC, access and workspace tests, matrix test, `ruff check backend`.

**Not built yet:** starting a session on an environment, the generic engine split, fixture applications and the benchmark, defect review, Jira mock, Excel, video, smoke import, self-healing and every screen of the client.

## Phase 7 foundation: requirement-derived input cases and external-environment safety (21 December 2026, `feature/requirement-driven-testing`)

**Added, not yet a finished Phase 7.** `driven/` turns the rules approved requirements state (length limits, character sets, mandatory fields, formats, age bands, dependent fields, uploads) into positive, negative and boundary cases laid over the fields a page has; values come from the approved revision, never from the code. Each case fixes its expected outcome before the action, and a deterministic oracle judges it from what the browser saw (a page that merely accepted a click is not a pass). The explorer takes these cases without a model request and records requirement, revision, criterion and authority on each test and defect; it counts a value that is typed and then sent as two actions of the unchanged limit. `external/safety.py` and `external/config.py` hold the authorization policy for client test applications (https only except local fixtures, origin allow-list, address classification, no production, permitted changes, credential references read only from the server); the browser driver gained `try`, `upload`, `open`, scope, trace and external-origin handling.

**Checks.** `ruff check backend`; 33 unit tests (cases, oracle, grounding, offered actions); the 20 autonomous tests including real Edge runs of planted-defect and healthy generated applications passed on this code.

**Not done / not verified:** the external environment is not yet wired into sessions, the API or the client; no run against a loopback fixture site; defect review, Jira (with a mock endpoint), Excel report, video evidence, smoke import and self-healing locators are not built. Requirement-driven cases have unit coverage only.

## Autonomous testing: requirements matched by relevance, outcomes fixed before the action, refused actions reported (18 December 2026, `feature/requirement-driven-testing`, not published)

**Cause, from one recorded DeepSeek session** (`FTS-c2bd…`: 407 features found, 100 browser actions, 44 behaviour checks, 9 passed, 0 failed, 35 unverified, 1 suspected defect, 67,158 tokens).

1. *Wrong requirement on a control.* BUG-1 applied a loan renewal criterion to a Save button: any approved criterion that shared one word with the control (the word "new") was attached, and a quotation was only checked against the criterion, never against the control it was said to describe.
2. *Verdict not tied to the objective.* T094 passed under an objective written by the model, while the verdict came from a generic persistence check.
3. *Unverified with no reason.* Nothing said what would have settled a test.
4. *Offered but refused (T024, T041).* The client showed "New project" to roles without `projects.create`, and the requirement review page showed Approve, Reject, Rewrite, Reevaluate and Delete to roles without those permissions; the server answered 403.
5. *Effort.* Navigation and unrelated controls were tried before the workflows a page exists for.

**Changed.** Approved requirements are matched to a control by relevance (`grounding.py`): the words that name the control must be shared with the criterion's subject, semantic similarity counts only above fixed thresholds, and a generic interface word, a boilerplate word or one shared word attaches nothing. Retrieval uses the existing hybrid index (the project's approved revisions, the local embedder where it is cached, BM25 otherwise) and respects `requirements.read`. The outcomes a criterion states are read from it before the action; a quotation is accepted only if it belongs to a criterion grounded for that control. A test's objective is what its check establishes, and the model's wording is kept as its intent. A test the code can judge with a stated outcome passes only if that exact text appeared because of the action. Every unverified test records a reason (refused, no expectation, input not kept, no acceptance signal, inconclusive). A new rule, *Offered action*, reports any write the page sent that the server refused with HTTP 403, naming the missing permission when the route declares one, unless a requirement documents the refusal text and it appeared. The client now offers project creation, requirement approval, rejection, rewrite, reevaluation and deletion only to roles that hold the permission the server checks. Limits, spending and the disposable test copy are unchanged, and no limit was raised.

**Measured** with real Edge on the disposable test copy, 100 actions and the loopback stand-in model, so no paid request (`python -m backend.tests.benchmark.efficiency`): 12 passed, 0 failed, 19 unverified (each with a reason), 26 pages reached, 39 model requests, about 50,400 estimated input tokens. The same run before the offered-action rule reached 10 passed and 20 unverified, three of them refused saves, and reported no defect; with the rule and the old client it found the three refused saves as suspected defects.

**Checks.** The functional testing and role-permission suites against a scratch MongoDB: 121 passed (17 minutes). 18 new unit tests (relevance, outcomes, objectives, verdict gating, offered actions); the browser tests with planted defects, a healthy application and a bad model (3 passed). Frontend: 17 tests for creation and review actions, `tsc`, ESLint and the production build. `ruff check backend` passed.

**Not verified:** any real model, so the effect on planning quality and cost with DeepSeek is unknown; the full backend suite and `scripts/check.ps1`.

## Autonomous exploration: budget spent on testable behaviour (18 December 2026, `feature/autonomous-functional-testing`, not published)

**Cause, from two recorded runs on this workspace** (sessions `FTS-33bd…` and `FTS-e850…`). Every browser action cost one model request of about 2,560 input tokens (40 requests, 102,843 input tokens, stopped at the action limit; 45 requests, 116,455 of 120,000 tokens, stopped at the token limit). 36 of 40 and 39 of 45 actions set a filter, a sort box or a picker, and the pickers of one screen counted as new again on each of the four addresses that show it. Buttons with "register" or "submit" in their names ranked as changes although they only open pages. The generate workflow and the Super User role were never reached, and the permission checks were never chosen. Choosing from a list is a step, not a check, so both runs ended with 0 passed, 0 failed and 1 unverified.

**Changed.** Actions are ranked by what they can prove. Permission checks, trips back to pages with work left, closing dialogs, view checks and a switch of role at halfway need no model request. One request returns a plan of up to six steps. A view control, a dialog, a button that only opens something and the same action on another row of a list are tested once rather than once per page, value or row; section headers and theme toggles are not treated as experiments; boundary values follow the valid submit. A defect is reproduced and diagnosed once: when another control or role shows the same symptom, the test joins the defect. Spending limits, the disposable test copy and the rules that decide verdicts are unchanged, and no limit was raised.

**Measured** on the product's disposable test copy with 100 actions, real Edge and loopback stand-in models that follow the offered order (no paid request). Tokens are estimated from the request text at 4.05 characters per token, calibrated on a recorded request. `python -m backend.tests.benchmark.efficiency` repeats it.

| | before (`bb5e84f`) | one step per reply | up to six steps per reply |
|---|---:|---:|---:|
| Model requests | 100 | 86 | 48 |
| Estimated input tokens | 198,780 | 108,277 | 59,621 |
| Pages reached | 10, one role | 16, both roles | 18, both roles |
| Behaviour checks passed | 5 | 11 | 10 |

The generated applications of the benchmark, with the mock policy, found 12 of 12 planted defects before and after, 11 of them confirmed, with no false positives, on 284 and then 143 model requests. An intermediate run missed one defect (11 of 12): a defect that was already confirmed was reproduced again, up to six actions each time, each time another control showed it, which used 28 of 80 actions in one application and left the section with the permission defect unvisited. That is fixed in the figures above.

**Checks.** `ruff check backend` passed. Run alone on a scratch MongoDB: 26 passed (all autonomous tests, including both generated-application runs, the bad-model, recovery and disabled cases and the new unit tests; the prompt registry; the autonomous one-click browser test). Not run: the full backend suite and `scripts/check.ps1` (the last full run was on `bb5e84f`); the React client is unchanged, only the browser driver `explore.mjs` changed.

**Not verified:** any real model, so planning quality, cost and verdicts with DeepSeek are unknown until an approved live run. The stand-in takes the first offered controls, so the figures show what the worker does with a model that exercises no judgement. A form whose submit button stays disabled until its fields are filled still costs two requests. The Business Analyst is offered "Create New Project" but refused by the server, so such saves stay unverified; that is a product defect, not a testing one.

## Autonomous functional testing: reviewed and reworked (17 December 2026, `feature/autonomous-functional-testing`, not published)

[How it works, what counts as a defect, limits and the benchmark](AUTONOMOUS_TESTING.md).

**Review of commit `6976477`.** The LangGraph loop, the path from the dashboard to the PDF, the disposable copy, the role checks and the spending limits were real. Its result of four planted defects and no false positives did not show discovery: the mock ranked the rules that detected the planted defects first, the fixture's defect depended on the agent's own typed prefix and there was no healthy control. The model could only pick an identifier among about twelve fixed rules, stored values were checked on four hard-coded endpoints, an invalid submission could not fail on the real application, exploration stopped at the first page without options, requirements were never used as evidence, actions were not recorded as run steps and usage rows carried a session identifier meant for analyses.

**Changed.** Verdicts come from declared permissions, project memberships, stored documents, write requests, page constraints and browser errors, without any screen or endpoint written into them. The model may quote an approved criterion; code checks the quote and the screen, and such a finding stays suspected. Exploration returns to earlier pages with untried actions and tries navigation once per role. Failures are reproduced after a reload before they are confirmed. Both modes are separate buttons, and the report states what was not tested. The scripted fixture was replaced by generated applications the explorer has not seen.

**Verified** with real Edge, disposable MongoDB databases and loopback mock inference.

**Benchmark.** Four generated applications with random names, paths and order: three with four planted defects each, one healthy. 143 features discovered, 262 objectives generated, 284 mock requests, 302 seconds. All 12 planted defects were reported and 11 confirmed by reproduction; the twelfth, a wrong state change, rests on a quoted requirement and stays suspected. There were no false positives. An intermediate run during this review missed two defects and reported one that was not there: untried links were forgotten on pages without the full menu, and a known server error was reported again as a missing outcome. Both were fixed before the run above. The explorer was developed against this generator and its defect kinds, so these figures are not an independent measure of detection.

**One click.** Checked by hand during the review on the production build, signed in as a synthetic Super User: both modes, the live browser with its cursor, network and console panels, the current page, feature, objective, action, expected and observed result, Stop Testing during a run and the PDF download. The automated Edge test repeated this on the final code except opening the console panel and pressing Stop; stopping is covered by the API test. On the product's own test copy, with a 10-request budget, it passed one check, left six unverified, reported no defects and stated that 49 of 59 discovered features were not tested.

**Checks.** Full backend suite against a scratch MongoDB with the live-provider test excluded: 518 passed, 1 deselected, 32 minutes. It started before the last small fixes (duplicate counting, test reruns and the spending-limit check); the 15 autonomous tests and the autonomous one-click browser test then passed on the final code. Frontend: 157 tests in 16 files, TypeScript, ESLint and the production build passed. Ruff, the role-permission matrix check and `pip check` passed. No paid model call was made and the workspace database was not used.

**Not verified:** any real model, so discovery quality, cost and recall with DeepSeek are unknown; the live benchmark awaits an approved budget; the feature has not been enabled on the workspace database. The mock chooses by kind of control, so these results show that the machinery finds what it reaches, not that a model explores well.

## Projects page: a portfolio for New project, and Edit and Delete only where the server allows them (21 December 2026, branch claude/festive-proskuriakova-223b74, not published)

Fixed the two client defects the previous entry left open, found by reading the code. Client only: the server, the permission matrix and the 403 are unchanged.

1. **New project could not succeed for anyone who holds `projects.create` only inside a portfolio** (an Organization User, a Portfolio Owner). The form posted no `portfolio_id`, so the server checked `projects.create` at organization scope, where only the Super User holds it, and answered 403 "You do not have permission to create projects there." The New project form (the Projects page and the context picker) now has a Portfolio chooser limited to the portfolios in the person's access answer (`capabilities.portfolios`) whose permissions include `projects.create`, and sends the choice as `portfolio_id`. Someone who may create only inside a portfolio must choose one (a single portfolio is already selected). Someone who holds `projects.create` at organization scope (the Super User) also sees the chooser, with "No portfolio (unassigned)" selected, and sends the same request as before unless they choose a portfolio. With no portfolio to choose from, and in local mode, the form is unchanged.
2. **Edit and Delete were offered to everyone who could open the Projects page**, while the server needs `projects.update` (PUT) and `projects.delete` (DELETE) on the project. Edit project, the Edit buttons of the Features and Releases tables and of the context picker now follow `projects.update`. Delete (the project row, both tables, and the Delete inside the edit form) follows `projects.delete`. The Organization User and the Portfolio Owner hold `projects.update` but not `projects.delete`, so they now see Edit without Delete. A table with no action left drops its empty column.

Both use what `main.tsx` already holds from `GET /api/access/me`: the `can` check of the previous entry, and `projectHomes(me)` for the chooser. There is no second permission mechanism, and nothing changes for a role that holds the permissions except the optional chooser for the Super User.

Verified: 12 new frontend tests (`frontend/src/projectRights.test.tsx`: the chooser lists only portfolios where `projects.create` is held, the POST carries `portfolio_id`, the Super User's request is unchanged when left unassigned, no chooser where none applies; Edit and Delete absent for a Project Member and present for the Super User, Edit without Delete for a Portfolio Owner, the picker's Edit and the Delete inside the edit form), 8 of which fail against the previous `Projects.tsx`; then all 174 frontend tests, `tsc --noEmit`, eslint and the production build pass. Not verified: a browser run against the real application, and the backend suite (no server change).

Known limits. `can` is the person's permissions across all their memberships of the role, so it cannot tell two projects apart: someone who was given `projects.delete` on one project only (the legacy-owner migration can store it that way) is offered Delete on every project they can open, and the server still refuses it on the others. The chooser is exact per portfolio. The server does not check a portfolio's status when creating a project, so an archived portfolio where `projects.create` is held is offered and accepted.

## Project, feature and release creation is offered only where the server allows it (18 December 2026, branch claude/funny-kepler-f46813, not published)

Fixed a product defect the functional testing explorer found: a Business Analyst was offered Create New Project (Generate page) and New project, New feature and New release (the context picker), could fill in the form and press Save, and only then received HTTP 403. The role holds neither `projects.create` nor `projects.update`. The client now offers each of these only when the person's role holds the permission the server checks: `projects.create` for a project, `projects.update` for a feature or release (the server saves those as an update of their project). It covers the Generate page, the context picker, the Projects page (header, empty state, Features and Releases tabs) and the Control Center (quick action and empty state), using the role's permissions the client already holds (`permissionsOf`), as the Projects page already did for requirement content. Without a workspace (local mode) everything is still offered. The server, the permission matrix and the refusal are unchanged, and nothing changes for a role that holds the permission.

Verified: 9 new frontend tests (offered to a Super User; absent for a Business Analyst and a Project Member; a project administrator offered features and releases but not projects; local mode unchanged; the six that expect a control to be absent fail when the check is disabled), then 162 frontend tests, tsc, eslint and the production build. Not verified: a browser run against the real application, and the backend suite (no server change). Seen in the code, not run: the New project form never sends a portfolio, so a person who holds `projects.create` only inside a portfolio (an Organization User or a Portfolio Owner) would still be refused by the server when saving a project from it.

## Functional testing agent: one-click testing sessions for the Super User (17 December 2026, same branch, not published)

Implemented: **Run Functional Testing** on the Organization Control Center runs all six scenarios in one testing session with no plan, prompt or second sign-in, each on its own throwaway copy; live preview, diagnostics, progress, counts and Stop; findings with severity, expected and actual, related errors, a suspected cause only where rules support one, reproduction steps, fix and screenshots; one PDF for the whole session including what was not tested; the permission `functional_tests.run_all`, held by the Super User only; `FUNCTIONAL_TESTS_AUTO_INVESTIGATE` (off) to have the model asked about failures. Fixed on the way: with `AUTH_REQUIRED=false`, every run had been blocked as "Access was withdrawn".

Verified with the loopback mock model and isolated databases on a scratch MongoDB server. The full backend suite (live-provider test excluded) ran 504 passed and 1 failed: an existing planner test still called the permission re-check with its previous signature. The signature was restored and the list of untested functionality corrected, so that a feature counts as exercised only when its acceptance criteria were judged; every functional testing test file was then rerun on the final code, 100 passed. Those include one journey in real Edge against the production build: one click, all six scenarios with two faults injected into the throwaway copy (a Business Analyst allowed to approve, a server error when creating a test scenario), live preview and diagnostics, both faults reported as findings, the PDF downloaded, a second session stopped, history and a 390 px viewport. Afterwards the application's records matched what was there before apart from sign-in and audit records, no throwaway database was left and no model had been called. The screens and the PDF were checked by eye. 153 frontend tests, tsc, eslint, ruff, pip check, the production build and the permission matrix check passed (78 permissions: 35 administrative, 43 content). Not verified: any real model, so automatic investigation has only been exercised with the mock; the feature enabled on the workspace database.

## Functional testing agent: developer-tools diagnostics and failure analysis (16 December 2026, same branch, not published)

Implemented: network requests with status and timing, console errors, uncaught exceptions and a screen outline per step, captured through the Chrome DevTools Protocol and tied to steps; expected refusals declared per scenario and told apart from defects; Network, Console, Elements and Failure analysis panels on the page; suspected causes by rule, and by the configured model on request through a second LangGraph graph with evidence checking, under the planning limits and allowances; both in the full PDF report. A step's verdict is unaffected.

Verified with the loopback mock model and isolated databases: all six scenarios passing with no event classed unexpected; a server fault and a wrongly granted permission injected into the throwaway copy and named by the findings; a model suggestion without evidence discarded; the report-only summary free of diagnostics; capture in real Edge of a page with a 500, a request that never answers, an uncaught error, a foreign script and secrets; the panels and a failed run's PDF checked by eye. Not verified: any real model, so the quality of its suggestions is unknown; the feature enabled on the workspace database.

## Functional testing agent: watching runs and PDF reports (16 December 2026, same branch, not published)

Implemented: a visible browser window mode and a live preview on the page (screencast frames, real cursor position and element, step and action, participant), secret fields blanked in the page, blocked results for a closed or crashed browser, a PDF report for every finished run with a full and a summary variant, its download endpoint and retention, longer evidence retention for failed runs. New dependencies: reportlab 4.5.1 (with pillow 13.0.0 and charset-normalizer 3.5.3) and, for tests, pypdf 6.21.4.

Verified with the loopback mock model and isolated databases: the functional testing tests (execution, planner, scenarios, visual and report files), 149 frontend tests, tsc, eslint, ruff, pip check and the build; a headed Edge window confirmed by process and window title and captured during a run; the preview and PDF download used in a real browser; a failed run's PDF opened and read. Not verified: the feature enabled on the workspace database; viewing the window from another account or machine; a real model.

## Functional testing agent: scenario expansion, selection and retention (16 December 2026, same branch, not published)

Implemented: five more registered scenarios (portfolio reassignment, requirement creation, editing and revision history, approval and rejection, test design, access restrictions for all eight roles), a scenario selector on the page that plans without a model, evidence retention by age and count, and cleanup of interrupted runs. Two product defects found by the scenarios were fixed: test design forms opened before their lists loaded could not be saved, and a long dialog's Save button was off screen.

Verified with the loopback mock model and isolated databases on a scratch MongoDB server: the full backend suite except the live-provider test, 473 passed and 1 failed on an assertion that still expected one scenario; corrected, and that test rerun passed. This includes the six-input browser, processor, schema, template and catalog tests. Each new scenario passed and failed when deliberately broken. 147 frontend tests, tsc, eslint, ruff, pip check, the build and the permission matrix check passed. Not verified: a real model; the workspace database.

## Functional testing agent: page, approval, roles and evidence (16 December 2026, same branch, not published)

Implemented: a Functional testing page (project and testing environment, instruction, plan preview, run, stop, live progress, history filtered by Passed, Failed, Blocked and Cancelled, screenshots, traces, logs, review, quality report). A run starts only from a plan its requester confirmed: `POST /api/functional-tests/runs` was removed. Planning is held against its own cumulative allowance (`FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD`, 1.00) as well as the application's, and every request is recorded, including cancelled ones. Credentials are removed from traces and logs before they are kept. New permissions `functional_tests.review` (Super User, Reviewer) and `functional_tests.report` (Super User, QCoE Leader); the Reviewer also gained `functional_tests.read` (77 permissions: 34 administrative, 43 content). Run statuses `error` and `interrupted` were replaced by `blocked` and `cancelled`. See [FUNCTIONAL_TESTING.md](FUNCTIONAL_TESTING.md).

Verified with the loopback mock model and isolated databases on a scratch MongoDB server: 395 backend tests (functional testing, permissions, accounts, migration, test design, spending guard and inference; 1 live-provider test excluded), 144 frontend tests, tsc, eslint, ruff, pip check and the production build. One real-browser journey covered plan, preview, a passing run, a deliberately failing run, a stopped run, a refused instruction, history, a review and the QCoE Leader report; separate tests cover cross-project access to results and evidence, and check kept traces for passwords, cookies and CSRF tokens. A redacted trace was opened in Playwright's viewer.

Not verified: the six-input browser smoke test, processor, schema, template and catalog tests were not run; no real model was called in this round; the feature has not been enabled on the workspace database.

## Functional testing agent: planner, Run screen and Quality Engineer access (16 December 2026, same branch, not published)

Implemented: a LangGraph planner that turns a testing instruction into a plan for review or a Blocked answer, with per-plan request, token, cost and time limits and tracing off; declared acceptance criteria per scenario with a passed, failed or not-verified verdict per run; a Run screen (project, instruction, plan preview, start, stop, live step progress, evidence report, history) in the Super User and Quality Engineer workspaces, shown only when the feature is on; stop for queued, starting and running runs. `functional_tests.read` and `functional_tests.run` are now scoped working permissions: a Quality Engineer holds them on their assigned project (still 75 permissions; 34 administrative, 41 content). New dependency: `langgraph` 1.3.3 (pinned in `requirements-windows.lock.txt`; 17 packages added, none changed). See [FUNCTIONAL_TESTING.md](FUNCTIONAL_TESTING.md).

Verified on a scratch MongoDB with a mocked planning model: planner tests (match, unsupported, partial, ambiguous, out-of-registry answers, retries, budget, deadline, tracing, scope), API tests for scoped access, stop and stale or expired plans, one Edge run of the Run screen as a Quality Engineer from instruction to evidence report including a blocked instruction and a 390 px viewport, the command line, 141 frontend tests, ruff, eslint, tsc and build. Not run: the full backend suite.

Real model check (same day, on request; DeepSeek `deepseek-flash`, the configured provider, synthetic instructions and no project data; 14 requests, about $0.005, made by a script so not in the application's spend ledger): of six instructions (match, small-screen match, unsupported, partly covered, ambiguous, live-database attempt), five behaved as intended on the first round. The small-screen one was wrongly Blocked because the model wrote `ONB-10` for `ONB-AC10` twice. Fixed in prompt `plan_tests` 1.1 and in the retry message, which now names the bad value and lists the registered ones; after the fix all six behaved as intended and the small-screen one did so twice. The new retry message itself was exercised only with the mock. This is a small sample against one scenario, not a measure of accuracy. Not verified: the feature enabled in the live application.

## Functional testing agent: foundation (16 December 2026, branch `feature/functional-testing-agent`, not published)

Implemented: an isolated environment per run (own loopback application and database, mock inference, synthetic identities), a multi-user onboarding scenario with screenshots and database checks, run and step records in a separate database, a command line, an opt-in worker and API guarded by two new administrative permissions (`functional_tests.read`, `functional_tests.run`; the Super User now holds 75 permissions). No planner and no frontend yet. See [FUNCTIONAL_TESTING.md](FUNCTIONAL_TESTING.md).

Verified on a scratch MongoDB with mocked inference: 20 new tests, including a full run through the API, a deliberately broken application that must fail, and cancellation and timeout; 12 consecutive command-line runs passed; 130 existing tests for roles, permissions, sign-in, onboarding, portfolio board and gateway passed; ruff, eslint, tsc and build clean. One earlier run failed because the script read the role list before it loaded; fixed with retrying assertions. Not run: the full backend suite. Not verified: the feature enabled in the live application.

## Portfolio board: create portfolios and move projects (16 December 2026)

Implemented: a Portfolio board (create portfolio with optional customer, business unit and owner; Unassigned tray; drag and drop or Move button between the tray and portfolios), a hardened `POST /api/catalog/projects/{id}/portfolio` (mandatory `expected_portfolio_id`, one conditional update, 409 on a stale view, idempotent with no second audit entry, audit with before/after) and `GET …/portfolio-move` (read-only preview of whose portfolio-level access starts or ends). Ownership, requirements, revisions, evidence and memberships are untouched. No schema change; nothing needs applying to the live database. The running app must be restarted to serve it, and the client rebuilt (`npm run build`).

Verified on isolated databases: 10 backend tests (permissions, cross-scope refusal, nothing else changes, audit, idempotence, stale view, unassign, preview), 10 frontend tests (render, empty states, gating, drag and drop, Move menu, refusal, owner failure), ruff, tsc, eslint, build, and one Edge session with real mouse drag and drop, the keyboard path, unassign, creation and a narrow viewport. Not verified: the live database; touch hardware (HTML5 drag does not fire on touch, which is why Move exists); Portfolio Owners cannot unassign a project, and the board is not in their workspace.

## Organization Super User: every permission, only working controls (16 December 2026)

**Authority.** The Organization Super User role now holds all 73 registered permissions (administrative and working) at organization scope, so it can do everything every other role can do in every portfolio and project. Every other role's preset is unchanged, one primary role per account still holds, and the Super User still cannot be assigned through onboarding. Consequence to be aware of: this one account can both author and approve requirements, so there is no separation of duties for it. No data changed; permissions resolve from the role preset and the `roles` catalogue is reseeded at startup.

**Interface.** The Super User workspace lists only pages that open a working screen: administration (structure, pending users, users and roles, portfolios and projects, audit, AI settings) and the full requirement and test-design workflow (sources and generation, history, register, approved, rejected, scenarios, cases, acceptance criteria, coverage, traceability, test review). The planned Enterprise integrations and Governance settings entries and their tiles are gone, and the Customers and units duplicate of Organization structure is removed. The Add buttons on Organization structure are always clickable and say "Enter a name first" instead of silently being disabled, and a planned page lists its planned actions as text tagged Planned instead of dead "Soon" buttons (this applies to every role).

**Verified** (isolated database, synthetic people, stub provider): backend 395 passed plus the Edge smoke test; ruff clean; frontend 127 tests, tsc, eslint and build clean; a browser tour of all 19 Super User pages found no planned or locked navigation item and no disabled control other than forms that are waiting for a project or a change. **Not verified:** the live database with this change (the app was not restarted by this change), Approve/Reject/"New project" controls still appear for roles that lack the permission (the server returns 403), which is unchanged for other roles by request.

## Real user onboarding, exclusive roles and remote demonstration (15 December 2026)

Implemented: one approved primary role per account and no role switching anywhere; new Google registrations land in a role-less pending state; persistent, idempotent administrator notifications (bell, badge, toast once, about 3 s polling, reconciliation); a Pending Users page and Assign Role dialog for exactly seven roles; recoverable assignment on standalone MongoDB; automatic activation of the waiting browser; Control Center Pending users metric; Super User Projects page limited to metadata. Opt-in demonstration mode with a same-origin loopback gateway (`backend/gateway.py`) and `scripts/demo-start.ps1`, `demo-stop.ps1`, `demo-health.ps1`; operator guide in [DEMO_OPERATIONS.md](DEMO_OPERATIONS.md). Schema version 10 adds the `notifications` collection. `backend/migrate_onboarding.py` is the operator tool for the live transition (read-only preview by default).

Verified against isolated databases only: new backend tests for onboarding (23), gateway (29) and the transition tool (5); 14 new frontend tests (124 in all); tsc, eslint and build clean. A two-browser run (`frontend/tests/onboarding.mjs`, since moved to `frontend/tests/functional/`, two cookie jars, a real API and MongoDB test database, a stubbed Firebase token check) observed: the waiting page, no navigation or data, the notification within the polling interval, the Assign Role dialog with seven roles, activation of the waiting browser without re-login, single-project visibility and a clean sign-out and sign-in. Finding fixed on the way: the gateway's HTTP client kept a cookie jar and replayed one visitor's session to the next (commit 9d6070c and its regression test).

Not verified: a real Google sign-in popup, any forwarded HTTPS address, Firebase authorized domains, a separate physical device, the live database transition (preview only; nothing applied). `backend/tests/test_browser.py::test_browser_six_inputs` is rewritten for the role-based architecture and passes: a Super User (administration, no authoring), a Business Analyst (six kinds of input, rewrite) and a Reviewer (reject with reason, approve), each signing in on their own with one role. Known UI gap found while writing it: Approve, Reject and New project controls are shown to roles whose server permission is missing (the server refuses them with 403); the pages should hide or disable them.


## Role dashboards and account switching (15 December 2026)

The Super User's old Control Center page (single-administrator text, Soon tiles, Generate and Review Requirements buttons, requirement counts taken from a separate Business Analyst membership) is replaced by the Organization Control Center, and each of the other roles has its own dashboard layout. Figures follow the active workspace's permissions and scope only; unavailable figures are dashes with a reason. Tiles open the working administration pages; previews of planned modules are tagged Planned. The Business Analyst's five figures no longer strand a tile on a second row. A different account signing in on the same browser no longer inherits the previous account's address or project. Frontend only: no API, database or permission change. Checks: 110 frontend tests, tsc, eslint, build; all eight workspaces were opened in a browser against an isolated synthetic database with mocked inference, including one account holding both Super User and Business Analyst. See [WORKSPACES.md](WORKSPACES.md).

## Phase E: template 2.0 and test design (15 December 2026)

**Template 2.0.** A requirement can be upgraded, by an explicit action, from template 1.0 to 2.0, which adds a separate `sections` document beside `template` for sections 6 to 12 (business and validation rules, exception and boundary scenarios, non-functional requirements, data/integration/permissions, dependencies/risks/open questions, QA and testability notes, review sign-off record). Upgrading creates a new version-guarded revision with every new field blank, returns the requirement to pending and clears its alignment score; the existing content, requirement ID and history are untouched. Approved requirements are not upgraded (they are frozen), legacy requirements with no template are refused rather than given invented content, and a 1.0 requirement can never receive sections through an ordinary revision. Nothing in sections 6 to 12 is generated by a model; sign-offs are a record and do not approve anything. Section 13 remains the existing quality evaluation and section 14, the authoring and quality checklist, is computed from what is recorded (`GET /api/requirements/{id}/checklist`), with "unknown" wherever a person has to judge.

**Test design.** Quality Engineers write test scenarios (`TS-000001`) and test cases (`TC-000001`) by hand against approved requirements and map them to acceptance-criterion references. Items move draft, in review, approved or rejected; "return" needs the review permission, approve and reject need the approve permission, a case cannot be approved before its scenario, and approved items are frozen. Coverage and traceability are computed on request and never stored, withheld without requirements read permission, and the traceability CSV export needs `reports.export` and neutralizes spreadsheet formulas. Schema version 9 adds the two collections with validators and indexes and the optional `sections` property; it is additive. Deleting a requirement also deletes its test design.

**Interface.** The requirement detail shows the checklist, and the sections of a requirement that already has them. The upgrade action was removed from the interface on 16 December 2026 at the user's request; `POST /api/requirements/{id}/upgrade` still exists and nothing was changed in stored records. The Quality Engineer workspace has working scenarios, cases, acceptance-criteria mapping, coverage, traceability and submit pages; the Reviewer, QCoE Leader and Project Member workspaces open the same views limited by their permissions.

**Not built, still planned:** model generation of scenarios, cases or template sections; a multi-approver workflow; automation and defect linkage; saved reports and scheduled exports; Ask Your Project; access requests; integrations; governance and escalation pages; version comparison; portfolio and QCoE roll-up reports beyond coverage and traceability. Tests: new backend suites for template sections and test design plus the broader RBAC, isolation, schema and workflow suites; 97 frontend tests, tsc, eslint and build. The live database was not touched; the next API startup against it would stamp schema version 9.

## Phase D: administration pages on existing APIs (15 December 2026)

Users and roles, access, portfolio and project users, organization structure (customers, business units, portfolios) and the audit trail are now working pages in the Super User, Organization User and Portfolio Owner workspaces, backed by `GET /api/access/users`, `/access/roles`, `/access/audit` and `/organization/structure` and the existing grant, revoke, restore, remove and create endpoints. A control appears only when the server marks it allowed and the server checks again; failures and refusals are shown, not hidden. Workspace figures now count only the projects the active role reaches. The new shell was exercised in a browser against an isolated synthetic database with mocked inference as Business Analyst, Reviewer, Organization User and Super User. Still planned: integrations, governance, access requests, escalation, role editing beyond the role preset, and the Phase E pages. 85 frontend tests, tsc, eslint, build.

## Phase C: eight role workspaces (15 December 2026)

Each supported role has its own workspace definition (navigation, pages, actions, permissions, dashboard) under `frontend/src/workspaces/`, selected from `GET /api/access/me` (`workspaces`, `workspace_role`) with a switcher for people holding several roles; `PUT /api/access/workspace` accepts `role_id`. Addresses are requests only: unheld workspaces and pages without permission fall back to the person's home with a notice. Unbuilt pages are marked planned and show no figures; withheld figures are dashes. See [WORKSPACES.md](WORKSPACES.md). Not yet done: wiring administration pages to their APIs (Phase D) and the planned pages (Phase E). Checks: 76 frontend tests, tsc, eslint, build; 50 focused backend tests, ruff. The shell integration (`main.tsx`) was not exercised in a browser.

## Phase B: eight-role structure (15 December 2026)

QE Lead is retired; the supported roles are Organization Super User, Organization User, Portfolio Owner, QCoE Leader, Business Analyst, Quality Engineer, Reviewer and Project Member. A stored QE Lead membership is never dropped silently: `migration.retired_qe_lead_memberships` lists them and `migration.convert_qe_lead` converts each to Quality Engineer plus the five explicit permissions QE Lead added, so no authority is lost or gained (not mapped to Reviewer, which would transfer approval authority). The live database holds no memberships, so none exist there. Registry, presets, generated matrix, documents and tests updated; 58 focused backend tests and ruff passed.

## Milestone 1.2: restoring workspace access (15 December 2026)

**Root cause.** The live `requirements_agent` database is at schema 8 but holds no memberships: starting the API created the role structure, and the explicit migration (`backend/migrate_rbac.py --apply`) was never run. Every account therefore signed in with `pending_access` and `migration_required`; catalog lists returned 200 with `[]`, `/api/settings` returned 403, and the dashboard read the empty answers as zero projects. Projects, requirements, revisions, analyses and embeddings were intact (2 projects, 43 requirements, 53 revisions, 11 analyses, 30 embeddings).

| Change | Detail |
| --- | --- |
| Dashboard error handling | A rejected or failed catalog request now shows an error with Retry and dashes, never "No projects yet" or zero |
| No-access state | An account with no memberships is told so, with wording specific to a pending migration |
| Metadata access does not leak statistics | Requirement counts need `requirements.read` on the project, analysis counts need `discovery.read`; withheld figures are absent and flagged in `restricted_counts` |

Repair of the live database is not part of this commit: it needs a verified backup and an approved plan (`python -m backend.migrate_rbac` dry run, then `--apply --confirm requirements_agent --backup-dir ...`). Checks: 61 backend tests (RBAC, catalog, isolation, migration, invitations, docs), 54 frontend tests, ruff, tsc, eslint and production build passed.

## Role-based enterprise architecture, Milestone 1.1: security hardening (15 December 2026)

Resolves the findings of the review of Milestone 1. No schema version change (invitations gain an `invalid` status and two optional fields inside the unreleased version 8). Details: [RBAC_ARCHITECTURE.md](RBAC_ARCHITECTURE.md).

| Finding | Resolution |
| --- | --- |
| Memberships combined into an escalation | `assignable_roles` and `delegable_permissions` read only memberships that hold the needed family permission at the scope; the roles listing uses the same rule |
| Route-guard test skipped included routers | `tests/route_audit.py` expands nested routers; public and session-only endpoints are listed and documented; a stray unguarded route is shown to fail the test |
| `GET /api/catalog/migration` open to any member | Requires `organization.manage_structure` |
| Dry run wrote the `roles` collection | `migration.apply` performs no write before its dry-run return; a test compares every collection, index, validator and document |
| Invitations | Re-validated at redemption (issuer active and authorized, role, permissions, scope); invalid ones are marked `invalid`, never `redeemed`; issuer revocation, deactivation and project deletion invalidate at once; redemption needs a verified linked identity; existing accounts can redeem; allowlist bypass is the opt-in `AUTH_INVITATIONS_BYPASS_ALLOWLIST` |
| Delegation policy | Reviewer preset no longer contains `actions.approve`; delegation is separate from exercising content; documented |
| Legacy access | Any owner (administrator or member) keeps owned projects through project-scoped memberships; the designated Super User holds every permission through its role (`--grant-content` is no longer needed); the dry run lists what each account keeps, gains and loses |
| Integrity | Portfolio owner pointer follows the membership and account status; project lifecycle has a transition table (no return to setup); the prototype's demo password is gone from the docs; `request_changes` deferral and the approved-requirement deletion limitation are documented |
| Background jobs | `Jobs.authorize` re-checks the submitter before extraction, before generation and before saving; principal propagation remains Milestone 3 |

| Check (isolated `requirements_studio_test_` databases, mocked provider, no paid calls) | Actual result |
| --- | --- |
| RBAC, migration, invitations, docs, catalog, isolation, accounts, auth, schema, federated, workflow, run together | 145 passed |
| Migration and docs files re-run after a final wording change | 10 passed |
| Ruff | Passed |

Not run: the full regression suite, the browser smoke test and `scripts/check.ps1`. The live `requirements_agent` database (schema 7) has not been migrated.

## Role-based enterprise architecture, Milestone 1 (15 December 2026)

Authorization foundation. Schema version 8 (additive). Nine roles, 73 registered permissions, memberships at organization, portfolio and project scope, centralized fail-closed guards on every API route, delegation rules, audit, an explicit idempotent migration and the first-Super-User bootstrap. See [RBAC_ARCHITECTURE.md](RBAC_ARCHITECTURE.md), [ROLE_PERMISSION_MATRIX.md](ROLE_PERMISSION_MATRIX.md), [ROLE_WORKFLOW_SPECIFICATION.md](ROLE_WORKFLOW_SPECIFICATION.md), [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) and [DATABASE_OPERATIONS.md](DATABASE_OPERATIONS.md#role-based-access-migration).

| Check | Actual result |
| --- | --- |
| RBAC cases (`test_rbac.py`): spec cases 1-13, 16, 17 (listing scope) and 18, plus a route-guard audit | 19 passed |
| Migration (`test_rbac_migration.py`) and generated-matrix check (`test_rbac_docs.py`), covering spec case 15 | 7 passed |
| Existing suites adapted to memberships: accounts, auth, federated, schema, catalog, isolation, workflow | 118 passed together with the RBAC files above |
| Remaining backend suites (evaluation, template, quality, rag, engine, providers, prompt registry, processors) | Passed in an earlier run, one file re-run after a schema-version assertion fix and the speech test re-run; not re-run in full after the last migration edit |
| Ruff, TypeScript, ESLint | Passed |
| Vitest | 51 passed |
| Production frontend build | Passed |
| Browser smoke test (Edge), `scripts/check.ps1` as a whole | Not run |

Cases 9 (assigned review), 14 (cross-project RAG) and 17 (dashboard counts) need Milestone 2 or 3 features; Milestone 1 tests only the parts that exist now (a Reviewer has no direct decision right, and project listings and counts are scoped).

### Defects found and fixed during verification

* The migration's last-Super-User guard ran after memberships were written, so a refused run left rows behind. It now refuses before any write.
* `POST /api/analyses` had no route-level guard; it relied on a check inside the handler. A guard was added, and a test fails if any `/api` route lacks one.
* The Portfolio Owner's delegable set contained an administrative permission. It is now limited to content permissions.

### Not done and known limits

* The live `requirements_agent` database (schema 7) has **not** been migrated. Migrate only after a verified backup and the owner's agreement.
* No role-specific interface yet. The frontend only drops the removed `role` field; a user with no access or limited access sees the existing screens with empty or refused data until Milestone 2.
* Audit is append-only in application code, not database-immutable. Invitations are redeemed only through Google self-registration and send no email.
* Business rules awaiting confirmation: presets for QE Lead, Reviewer and Project Member; Organization User reach; that a Portfolio Owner cannot create another Portfolio Owner. See section 9 of the workflow specification.
* Tests ran on a temporary MongoDB on port 27018 (the volume holding the native instance was short of the 500 MB MongoDB requires).

## DPT-49: local retrieval and token control (10 December 2026)

Added DeepSeek thinking control, per-operation and cumulative spending limits, local all-MiniLM-L6-v2 embeddings in MongoDB, hybrid retrieval for evaluation and rewriting, a similarity shortlist for consolidation, compact evaluation batches and usage reporting. Schema version 7. See `RAG_ARCHITECTURE.md`, `TOKEN_OPTIMIZATION.md` and `RAG_BENCHMARK.md`.

| Check | Actual result |
| --- | --- |
| Pytest, excluding `live` and `media` | 250 passed, 6 deselected |
| Vitest | 51 passed |
| TypeScript, ESLint and Ruff | Passed |
| Media tests, browser smoke test, production build | Not run for this change |
| Live provider | Not run. Token savings and answer quality are unmeasured |

Commit `fd66402` had broken 11 backend tests (the test provider matched the old evaluation prompt wording); this change fixes the match.

### Follow-up fixes (10 December 2026)

Both requests of the settings connection test are now reserved in the spending ledger and recorded in `llm_requests`. Obligations of different requirement types no longer merge. The type comes from the template's `requirement_type`; the earlier guard used the category field removed in `fd66402`.

| Check | Actual result |
| --- | --- |
| Pytest, excluding `live` and `media` | 253 passed, 6 deselected |
| After a last timeout message edit | `test_rag.py` and `test_providers.py`: 51 passed |
| Ruff | Passed |
| Static benchmark | Rerun: same request counts and percentage reductions |
| Frontend | Unchanged, not rerun |
| Live provider | Not run |

Extraction prompt 3.3 then asked for a type on every requirement.

| Check | Actual result |
| --- | --- |
| Pytest, excluding `live` and `media` | 254 passed, 6 deselected |
| Ruff | Passed |
| Static benchmark | Rerun: same request counts; characters sent are now 26% to 49% below the baseline |
| Live provider | Not run. Whether the model keeps to the type list is unchecked |

The MongoDB service stopped unexpectedly during a first run (cause not found), so these results come from a temporary local MongoDB 8.3 instance.

Verified on 4 December 2026 on Windows 11 with Python 3.13.9, Node 22.18.0, native MongoDB, FFmpeg, FFprobe and the existing cached Whisper Small model.

## Delivered

- Generate, Review, Approved requirements and Settings with dark and light themes.
- One analysis can combine text, microphone capture, audio, DOCX, spreadsheets and video. The queue supports upload, recording playback, removal, optional text context and real stages.
- Local ordered DOCX extraction, XLSX/XLS/CSV parsing and FFprobe/FFmpeg media normalization. Whisper reuses its CPU INT8 model and returns timestamps and language.
- Shared OpenAI-compatible inference, strict schemas, bounded malformed-output retries, configurable chunking, multi-source consolidation and locally verified evidence. Gemini 3.5 Flash is the configured default.
- Search, category and status filters, decisions, manual edits, AI proposals, explicit revision confirmation, source evidence and ordered history.
- Native async MongoDB persistence, unique IDs, atomic status changes, concurrency guards and startup recovery. Upload and processing limits, local origin restrictions and temporary-file cleanup are enabled.

## Verification results

| Check | Actual result |
| --- | --- |
| Full Windows check script | Passed. Separate build and speech phases completed on the 16 GB host |
| Pytest | 20 passed, 1 skipped in 54.50 seconds |
| Vitest | 3 passed |
| TypeScript, ESLint and Ruff | Passed |
| Production Vite build | Passed, 1,675 modules transformed |
| Python dependency check | Passed |
| Native MongoDB | Production health ping succeeded. Test records, atomic approvals, competing revisions, history mirroring and persistence across application restarts verified in disposable databases |
| Real speech inference | Cached Whisper Small transcribed synthetic WAV, browser WebM and MP4. The library video produced English segments at 0.00–4.52 and 4.52–7.72 seconds. Silent video returned an explicit failure |
| Office and tabular processing | Synthetic DOCX list/table order, multiple XLSX sheets, legacy XLS, quoted CSV and empty cells verified |
| Provider protocol | Actual SDK calls to a synthetic OpenAI-compatible HTTP fixture exercised structured extraction, malformed replies, retries, authentication, model and quota errors |
| Browser smoke test | Edge submitted all six input types in one session. A synthetic microphone exercised MediaRecorder and playback availability. The test rejected a record, proposed and manually edited a rewrite, confirmed it, approved it, reloaded and retrieved its history. Theme persistence and a 375 px mobile viewport also passed |
| Live Gemini | Skipped. A private server-side credential is still required |

The browser smoke test uses a synthetic provider response. The API, multipart queue, document readers, browser recording, media conversion, Whisper and MongoDB all execute normally during that test. Test databases are removed after verification.

## Remaining prerequisites and limits

Set the private LLM_API_KEY in the ignored root .env, restart the backend, then run the live test or use Settings to test the connection. Gemini model access and quota must be available to that credential. Cloud tests use synthetic content only. Real user microphone hardware and other provider accounts were not exercised.

MongoDB initially declined test index creation because the service volume had less than 500 MiB free. Project installation cache entries were relocated to the ignored .studio/npm-cache directory on E:. The final run succeeded. New setup runs use checkout-local package caches. Keep sufficient free space on the MongoDB data volume for index creation and stored records.

A terminated analysis is marked failed and can be resubmitted with its original sources. Inputs are limited to the documented formats and limits in the README. Cross-chunk comparisons can increase inference time and provider usage for long sessions.

Session and requirement deletion added. Confirmed operations clean dependent MongoDB records, serialize review mutations, and retain recovery jobs until cleanup completes. Focused verification passed six backend workflow tests, three frontend tests, TypeScript and the production build.

## Phase 1 lifecycle update, 7 December 2026

Approved requirements reject manual and AI rewrites and transitions away from approval. UI shows Frozen and global requirement_id throughout existing views. Deletion remains available. Existing IDs, session_number and the counter are preserved without migration. Verification passed 18 focused backend tests across two runs, four frontend tests, TypeScript and the production build. Live inference and media tests were excluded for this change. Existing local Truststore edits were preserved outside the Phase 1 commit.

## Phase 2 project management, 7 December 2026

Implemented reusable project, feature and release metadata, ownership validation, required generation context, context filters, metadata editing and database-derived statistics. Session and requirement references persist across restarts and ordinary review changes.

Local migration created one legacy project, feature and release. All 18 sessions and 108 requirements retained their records, with zero unresolved context mappings. Existing identifiers and global counters were preserved.

Focused tests passed 20 backend cases and six frontend cases. TypeScript and the production build passed. Provider tests used a local synthetic HTTP fixture. The existing local Truststore changes remain outside the Phase 2 commit.

The additional full six-input Edge smoke test encountered a stopped media worker under host memory pressure (about 400 MB free physical memory and 330 MB virtual-memory headroom). The complete media browser workflow remains unverified for this Phase 2 run. The currently running backend needs restarting to load the catalog API.

A retry with OPENBLAS_NUM_THREADS=1 and OMP_NUM_THREADS=1 reached a cached Whisper initialization failure. The waiting browser test was stopped after its analysis had failed. The full media smoke test therefore remains a verification blocker. Restarting the existing backend process was attempted and Windows returned Access is denied; restart it from its owning terminal to load Phase 2.

## Phase 3 context alignment, assumptions and usage tracking, 7 December 2026

### Implemented

A dedicated evaluation stage runs after extraction and consolidation and before requirement persistence, reusing the existing Provider abstraction, strict Pydantic schemas, analyzed source segments and locally verified quotations. Requirements are evaluated in bounded batches that carry only the cited segments, never whole documents, and candidate indices are validated for completeness, uniqueness and range before any evaluation is associated with a requirement.

The evaluator reports four rubric components and the server computes the total: source grounding 0-40, semantic faithfulness 0-30, specificity and completeness 0-20, independence from unsupported assumptions 0-10. Bands are 90-100 Strongly supported, 70-89 Mostly supported, 40-69 Requires clarification and 0-39 Weakly supported. The score is labelled a heuristic Context Alignment Score throughout and never approves a requirement or changes review status.

Deterministic ceilings are applied server-side after component validation, lowest applicable ceiling first: 39 without verified source evidence, because grounding cannot be confirmed at all; 89 when unsupported claims remain, a quotation failed verification or sources conflict, because a material gap prevents a strong rating; 99 when AI assumptions or open clarification questions remain, because unresolved review questions prevent a perfect score. Suggested acceptance criteria are not treated as unsupported claims, and an unsupported claim restating a suggested criterion is discarded before scoring. Invalid, incomplete or missing evaluator responses never become scores.

Extraction and evaluation prompts separate explicit requirements, inferred implementation details, AI assumptions, ambiguity, missing information, conflicting stakeholder statements, unsupported claims and suggested criteria. Extraction records the non-explicit kinds as prefixed clarification notes and keeps assumptions out of requirement text. Exact quotations, segment references and the existing prompt-injection protections are preserved.

Evaluation failure keeps the application usable: extracted requirements are preserved, the evaluation records failed or unavailable with a sanitized reason, the interface shows Not evaluated instead of a number, only the affected batch is marked, and a scoring failure never fails an otherwise successful extraction. Nothing retries indefinitely beyond the provider's existing bounded retries.

Server-managed evaluation fields are stored separately from editable requirement content and record the exact content_version they apply to. Confirming a rewrite preserves the superseded evaluation in revision history, invalidates the current score and marks the new version as requiring evaluation. POST /api/requirements/{id}/reevaluation takes the same version, sequence and expected_status guard as a review action and rechecks it immediately before persisting. Approved requirements and their evaluations stay frozen and expose no Rewrite or Reevaluate control. No destructive migration was introduced.

Review and Approved requirements show the global requirement ID and version, project, feature and release, the score with restrained green, amber, red and neutral indicators always paired with the band name in text, evaluation status, justification, assumptions, unsupported claims, clarification questions, verified source evidence and a short disclaimer. Alignment filtering and four sort orders prioritize records needing manual review. Light and dark themes are preserved and no enterprise redesign was attempted.

The provider request lifecycle records provider, model, input, output and total tokens, duration, outcome, stage, retry count, timestamp and session, including tokens consumed by schema-validation retries. Tracking is session-scoped, with rewrite proposals and reevaluations attributed to their requirement. Unreported token counts stay null with an explicit unavailable state. Analysis duration is tracked separately from inference duration. Per-request rows live in llm_requests, the aggregate on the analysis session, and both are removed with the session. No keys, headers, prompts, payloads or raw provider error bodies are recorded.

backend/benchmark.py is an opt-in developer utility that drives the real pipeline over synthetic input with configurable repeated runs, reporting requirement counts, overlap between runs, alignment distributions, token consumption, response times and optional precision, recall and F1 against a reference list. Matching is normalized token-set Jaccard with greedy one-to-one pairing; the module, the README and the report state that lexical similarity is not proof of semantic equivalence. No embedding models or heavyweight evaluation dependencies were added, nothing schedules it, and automated tests exercise it with mocked inference only.

### Verification results

| Check | Actual result |
| --- | --- |
| Backend tests, excluding media and live markers | 37 passed, 6 deselected |
| New evaluation and benchmark tests | 17 passed |
| Existing workflow and catalog tests | 9 passed, unchanged behaviour |
| Frontend tests | 13 passed across three files |
| ESLint, TypeScript and Ruff | Passed |
| Production Vite build | Passed, 1,676 modules transformed |
| Python dependency check | No broken requirements found |
| Provider protocol | Loopback synthetic HTTP fixture only. It exercises evaluation batches, malformed and failing evaluation responses, reported and absent token usage, and schema-validation retries |
| Benchmark utility | Exercised with mocked inference. Argument validation checked from the command line. No live inference was run |
| Live provider inference | Not run for this phase |

New focused coverage: evaluation association by index, invalid, duplicated and incomplete indices, component range rejection, every deterministic ceiling, suggested criteria excluded from unsupported claims, batch failure preserving other batches, end-to-end evaluation and token aggregation, absent provider usage with retry accounting, failed and malformed evaluation without extraction loss, rewrite invalidation with the old evaluation retained in history, reevaluation of pending and rejected records, stale guard rejection at persistence, approved immutability, legacy records without evaluation fields, and frontend score display, filtering, sorting, unavailable states and control visibility.

### Outstanding runtime verification and blockers

The full six-input Edge media smoke test and the three real speech tests remain blocked by the pre-existing Whisper and OpenBLAS memory allocation failure on this host, which this phase was instructed not to address. Those four tests fail with "Whisper model unavailable" and "OpenBLAS error: Memory allocation still failed after 10 retries"; the fault is in local model loading under host memory pressure, not in Phase 3 code, and no file involved in media processing was modified. Setting OPENBLAS_NUM_THREADS=1 and OMP_NUM_THREADS=1 made the remaining analysis-driven tests pass reliably. The complete browser workflow therefore remains unverified for this phase, as it did for Phase 2.

Note that frontend/tests/browser.mjs asserts one button per record in the review list while each record has carried both a select and a delete control since before Phase 1. That assertion was not reached in this phase and was left unchanged.

No live provider evaluation was exercised: real alignment scores from Gemini, Groq or a local model, their score distributions and their token accounting still need a manual run with private credentials, followed by a benchmark run. Restart the backend to load the evaluation stage, the reevaluation endpoint and the usage aggregate. Scores on existing records appear only after an explicit reevaluation, since the 108 historical requirements are deliberately not evaluated automatically. Cross-requirement evaluation adds inference requests and provider usage per analysis.

The existing local Truststore SSL changes in backend/app/ai.py and backend/requirements.txt remain outside the Phase 3 commit.

## Phase 4 multiple providers, local inference and reliability, 7 December 2026

### Implemented

Groq, Google Gemini, OpenAI, OpenRouter, LM Studio, Ollama and the existing custom entry are configured through the one existing OpenAI-compatible Provider abstraction. No agent framework, alternative client or parallel pipeline was introduced. Provider profiles hold the canonical endpoints; per-provider credentials, models, base URLs and output modes are read from server configuration only, and a provider's credential is never used for another provider. The legacy LLM_* variables still configure the provider they select, and a custom entry pointing at a canonical endpoint is recognized as that provider, so the existing Groq configuration continues to work without regenerating credentials.

Settings lists every provider with its endpoint, cloud or local indicator, credential availability and remembered model. Model discovery uses the provider's own listing and degrades to validated manual entry. The connection test reports connectivity and structured-output compatibility separately. Providers can be switched without editing .env or restarting the backend, and preference documents written before multi-provider support still load. Secrets never appear in API responses, frontend state, browser storage, preference documents, session records, error messages or usage rows.

Each analysis stores an immutable credential-free provider snapshot and runs from that snapshot, so queued work is never retargeted. Raw provider error body logging was removed; logs carry sanitized categories, status, provider and model only. A thirteen-category error taxonomy drives bounded exponential backoff with jitter and Retry-After support within explicit retry and time budgets. Authentication, permission, model availability and quota exhaustion fail immediately, and no automatic failover between providers exists. Oversized requests split within a bounded depth while preserving segment identifiers and exact quotations. The Truststore system trust-store integration is now permanent; TLS verification is never disabled and no user-supplied certificate is trusted automatically. The Phase 3 reliability findings were corrected: the evaluation deadline is bounded and absorbs only its own timeout while finished batches are retained, evaluation coverage shown in the interface is counted from current records, usage accounting separates logical operations from API attempts and retries, and token totals report complete, partial or unavailable coverage explicitly.

### Verification results

| Check | Actual result |
| --- | --- |
| Backend tests, excluding media and live markers | 63 passed, 6 deselected |
| New provider and reliability tests | 27 passed |
| Existing Phase 1 to Phase 3 tests | 36 passed, unchanged behaviour |
| Frontend tests | 19 passed across four files |
| ESLint, TypeScript and Ruff | Passed |
| Production Vite build | Passed |
| Provider protocol | Loopback synthetic HTTP fixture and mocked doubles only. No live quota was consumed |
| Live provider inference | Not run for this phase |

New focused coverage: canonical endpoints and profiles, legacy variable compatibility, the existing Groq custom configuration, cross-provider credential isolation, credential-free local inference, rejected unsafe endpoints, loopback HTTP acceptance, model identifier validation, credential-free snapshots surviving settings changes, snapshot fallback for older sessions, TLS verification settings, secret-free settings responses, provider persistence and switching without restart, discovery success and manual fallback, connectivity versus structured-output testing, immutable session snapshots and secret-free records, queued analyses keeping their provider, live evaluation coverage after deletion, bounded transient retries and exhaustion, quota versus rate-limit classification, bounded request splitting, partial and unavailable token reporting, target immutability, and an evaluation deadline retaining finished batches. Frontend coverage adds provider listing, unconfigured providers, cloud and local indicators, discovery and manual model entry, local switching, blocked saving without a credential, and connection test reporting.

### Outstanding runtime verification and blockers

The six-input Edge media smoke test and the three real speech tests remain blocked by the pre-existing Whisper and OpenBLAS memory allocation failure, which this phase was instructed to leave for Phase 6. Vitest needed --no-file-parallelism on this host because parallel workers exhausted available memory. No live provider was exercised: real Groq, Gemini, OpenAI, OpenRouter, LM Studio and Ollama calls, their discovery responses and their structured-output support still need a manual run with private credentials. Neither LM Studio nor Ollama is installed on this host and no model was downloaded. Restart the backend to load the provider API.

## Phase 5 QCOE enterprise workspace and authentication, 7 December 2026

### Phase 4 corrections (committed separately in cc425bf)

A named provider no longer inherits another provider's endpoint from the legacy `LLM_BASE_URL` default, and a named provider configured with another provider's canonical endpoint is rejected. Local profiles accept loopback addresses only. The evaluation stage receives only the time that remains before the analysis deadline after the persistence reserve; with less than one second left it is skipped with an explicit notice and the requirements are kept without scores. Token totals sum only reported fields, and each field reports complete, partial or unavailable coverage.

### Implemented

| Area | Status |
| --- | --- |
| Sign-in | Functional. Split-screen login, server-enforced sessions, CSRF, throttling, sign-out. One local account created with `python -m backend.account` |
| Application shell | Functional. Sidebar with collapse and mobile drawer, breadcrumbs, workspace context, light and dark themes, profile menu |
| Control Center | Functional from live catalog counts. Users & access and the four lower panels are labelled previews |
| Projects | Functional. Search, sort, create and edit projects, features and releases, overview, requirements and analysis tabs. Documents, Project Briefs, Architecture and Release Plans tabs are previews |
| AI-Assisted Setup | Functional. Context gating, drag-and-drop upload with server limits and kind detection, written context and stakeholder notes, real MediaRecorder recording with level meter that survives navigation, source queue, server-reported processing stages, clarifications from generated records. Connected-system imports and AI recommended setup are previews |
| Review | Functional master-detail with filters, sorting, evidence, rubric components, flags, rewrite drawer, history drawer, confirmed deletion, mobile list/detail switching |
| Approved | Functional table with read-only detail drawer |
| Analysis History | Functional. Current versus originally generated counts, coverage, provider, model, token coverage, duration, detail drawer, confirmed deletion |
| AI Settings | Functional. Grouped providers, credential availability without values, discovery or validated manual model entry, local reachability, Test Connection without saving, Save Configuration for new analyses, speech preferences |
| Administration modules | Previews only: Organization Structure, Users & Roles, Enterprise Integrations, Governance & AI Policies, Security & Audit |

Authorization is enforced by an ASGI middleware on every `/api` route except sign-in, session status and health, including catalog, requirements, analyses and provider settings. Sessions are random tokens stored as SHA-256 digests with an expiry and TTL index; the cookie is HttpOnly and SameSite=Strict. State-changing requests require the per-session CSRF token header, which the browser keeps in memory only. Failed sign-ins are throttled per client and email in a bounded table. Passwords are scrypt hashes. Credentials and provider keys never reach the frontend.

Brand: fonts are served locally from Fontsource (SIL Open Font License). The Thought Frameworks logo PNGs from the design handover are used unaltered from `frontend/public/brand/`, which git ignores because the assets are not authorized for publication; a text wordmark replaces them when absent. Handover screenshots, prototype data and demo passwords were not imported.

### Verification results

| Check | Actual result |
| --- | --- |
| Frontend tests (Vitest, `--no-file-parallelism`) | 29 passed across five files, including new login, CSRF, Control Center, History, module preview, processing-stage and deletion-confirmation tests |
| ESLint, TypeScript | Passed |
| Production Vite build | Passed |
| Ruff check | Passed |
| Backend tests, full suite including media and Edge browser tests (live provider excluded) | 95 passed in 114 s |
| New authentication tests | 11 passed |
| Edge browser smoke test (`test_browser_six_inputs`) | Passed with sign-in enforced: synthetic account, wrong-password rejection, provider test, project creation, Word, Excel, audio, video, text and a synthetic-microphone recording kept across navigation, local transcription, review, AI rewrite, approval, approved table, history, overflow checks at 1440, 1024 and 390 px, sign-out invalidation |
| Visual inspection | Performed in the built-in browser against a disposable test database and the loopback provider fixture: Login, Control Center, Projects, AI-Assisted Setup, completed processing view with clarifications, Review, Rewrite drawer, Approved, Analysis History and AI Settings at 1366×768 in light mode; Settings and AI-Assisted Setup in dark mode; Control Center at 390 px. Fixes made from it: sidebar label truncation, History table width at 1366 px, approved ID wrapping, provider radio rendering, pluralization |
| Live provider inference | Not run. No live quota was consumed |

### Limitations and blockers

- One account only; no registration, roles, single sign-on or password reset. The throttle table is in memory and resets on restart. The cookie is not Secure because the service is HTTP on loopback; HTTPS is required before network exposure.
- The in-progress processing stages were exercised by the Edge run and unit tests; in visual inspection the loopback fixture completed too fast to capture the running state on screen.
- Dark mode was not inspected on every screen, and 1920 and 1024 px were checked only by the automated overflow assertions.
- Live Groq inference, local LM Studio and Ollama inference, the dependency vulnerability review, the technical architecture document and the installation guide remain open from the demonstration blocker list.

## Phase 5.1 MongoDB schema and workspace initialization, 7 December 2026

Schema version 2 is documented in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) and [DATABASE_OPERATIONS.md](DATABASE_OPERATIONS.md).

### Changes

| Area | Change |
| --- | --- |
| Organization | One workspace organization created at startup from `WORKSPACE_NAME`; `organization_id` assigned by the server to accounts, projects, features, releases, analyses and requirements; the sidebar reads `GET /api/workspace` instead of a hardcoded name |
| Ownership | Catalog listings, lookups, edits and analysis submission are scoped to the organization; feature and release must belong to the selected project |
| Validation | `$jsonSchema` validators (moderate level) on 13 collections for identifiers, statuses, categories, versions and timestamps; Pydantic remains the API boundary |
| Indexes | Named, declared indexes from query patterns; organization-scoped project names; compound context indexes with status and creation date; superseded version 1 indexes replaced |
| Analyses | `generated_count` and `completed_at`; deleting a requirement no longer overwrites the generated count; `created_by` recorded |
| Review history | Reevaluations are recorded events that advance the sequence; decisions snapshot content and evaluation; events carry review status and actor; `approved_by`; embedded history bounded to 50 events with `requirement_revisions` as the complete history, repaired on read and at startup |
| Dashboard counts | One aggregation per listing, restricted to requirements of completed analyses |
| Legacy migration | Additive and idempotent: organization, generated counts, completion time, and an "evaluation required" block for requirements created before evaluation existed |
| Operations | `backend.check_database` integrity report; `backend.reset_workspace` with dry run, verified backup, restore, new-database and in-place modes |

### Audit of the existing workspace (read-only)

The configured `requirements_agent` database was inspected without changes: 2 projects (one legacy), 2 features, 3 releases, 20 analyses, 21 sources, 225 segments, 118 requirements, 125 revisions, 4 LLM usage records, no accounts. Under schema 1 it had no organization, validators or declared indexes, and 113 requirements predating alignment evaluation had no evaluation block. A server-side copy in a disposable test database was migrated twice and then passed the integrity check with no orphans, invalid contexts or validation failures; the copy was dropped. The real records have not been reset.

### Verification results

| Check | Actual result |
| --- | --- |
| Backend suite including media and the Edge browser test | 107 passed |
| New schema tests (`test_schema.py`) | 10 passed: idempotent initialization, superseded indexes, organization and hierarchy ownership, validator rejection, completed-only dashboard counts, history with actor and bounded embedding, approved freezing, evaluation version consistency, orphan detection, reset dry run and refusals, apply with verified backup and restore, new-database workspace, legacy migration |
| Frontend tests, ESLint, TypeScript, production build | 32 passed; passed |
| Ruff check | Passed |
| Live provider inference | Not run |

### Limitations

- Cross-collection references are checked by the application and the integrity report, not by MongoDB.
- Validators use the moderate level, so documents from earlier versions that still fail validation can be updated without it; the integrity check reports them.
- Generated counts of analyses that lost requirements before schema 2 are not recoverable.
- The reset utility does not schedule backups and supports loopback MongoDB only.

## Project-level data isolation correction, 7 December 2026

### Root cause

`GET /api/requirements` and `GET /api/analyses` treated `project_id` as an optional filter, so a request without it returned records from every project. The per-record routes (requirement detail, history, decision, proposal, revision, reevaluation, deletion, and analysis detail and deletion) looked records up by identifier alone and never checked the project. In the client, Review and Approved defaulted to "All projects", and Analysis History kept its own context separate from the rest of the application. Reevaluation read evidence segments by identifier without restricting them to the requirement's analysis. The stored data was consistent: the integrity check on the existing workspace found no cross-project associations. The leak was in querying and display.

### Changes

- **Backend.**
  - Every requirement and analysis route requires `project_id`: a missing one returns 422, an unknown project 404.
  - Feature and release filters must belong to the project (422). Sessions and requirements of another project return 404 and are never read or changed.
  - Reevaluation evidence is restricted to the requirement's own analysis.
  - Generated requirements still inherit context only from the validated analysis.
- **Frontend.**
  - One active project in the shell, kept across reloads as an identifier only and dropped if it no longer exists. Review, Approved, Analysis History, AI-Assisted Setup and the drawers all use it.
  - The project picker has no "All projects" option, and a page without a project asks for one.
  - Switching projects remounts the project pages, clears the selected analysis, requirement, filters and panels, and discards late responses.
  - Running analyses poll their own project; unsent sources and recordings are kept.
- **Organization-wide totals** remain the aggregated counts of `GET /api/catalog/projects`.

### Verification results

| Check | Actual result |
| --- | --- |
| Backend isolation tests (`test_isolation.py`, two synthetic projects with same-named features) | 5 passed: listings, approved and history isolation; missing and mismatched context; review operations on another project's requirement refused with records unchanged; evidence within its analysis; deleting one project's analysis leaves the other's records and counts |
| Frontend isolation tests | 2 passed: a late response for the previous project is discarded after switching; project-specific pages request a project and send no unscoped requests |
| Backend suite including media and the Edge browser test | 113 tests: 112 passed in the full run and the Edge test failed on the reload step; after persisting the active project it passed on rerun |
| Frontend tests, ESLint, TypeScript, production build | 34 passed; passed |
| Ruff check | Passed |
| Integrity check on the existing workspace | Passed: no mismatched project associations or orphans |

Tests written before project scoping address a single project; a test-only fixture supplies that project's identifier when a request omits it. The isolation tests disable it and always send the project.

### Not done

- The development workspace has not been reset. The commands are in DATABASE_OPERATIONS.md under "Full development reset" and must be run by the operator with the backend stopped.
- There is no project deletion feature.

## Phase 6 verification and handover, 7–8 December 2026

See [the detailed handover](PHASE6_HANDOVER.md) for runtime, live inference, dependency advisories, security limitations, demo and troubleshooting.

- Isolated baseline plus Phase 6 changes: 99 backend tests passed, one opt-in live test deselected; 32 frontend tests passed. TypeScript, ESLint, Ruff, pip check and production build passed. Real cached Whisper audio/voice/video, silent-video rejection, Office parsing and authenticated Edge six-input workflow passed.
- Live Groq connection succeeded; five synthetic library requirements persisted. Four evaluations succeeded; the fifth hit `quota_exhausted`. Reported session tokens: 6,997 (partial); total duration: 10.172 seconds. Review/freeze and restart persistence passed. No further live calls or benchmark runs after quota failure.
- Named local servers were unavailable; discovery failure handling passed, local inference was not live-verified. Python vulnerability auditing was unavailable because pip-audit was not installed.
- Vitest 4.1.12 removes vulnerable Tinypool and patches mocker advisories; npm audit reports zero known vulnerabilities. Ordinary npm ci dry-run succeeded. No application dependencies or models were upgraded.
- Fixed malformed cookie/CSRF handling, password provisioning limits, partial/legacy token coverage, stale-version scores, theme-logo recovery and conservative cached Whisper initialization. Visual checks found and fixed mobile table-label overflow and a stretched login logo.
- Screenshots remain local and ignored. Both workspace themes were exercised at desktop and mobile sizes. Login intentionally keeps its fixed light sign-in panel. No external Word document was supplied or regenerated.
- On 8 December the shared database was found empty; the previously retained live analysis is absent. A full interactive demonstration needs a new authorized synthetic run or operator-approved restoration; private live-result evidence remains available. Formal distribution still requires security review and Python dependency auditing; no public deployment was performed.


### Final integrated verification, 8 December 2026

Phase 6 was rebased onto `1f591b6`, preserving the schema-v2 and project-isolation changes.

| Check | Actual final result |
| --- | --- |
| Combined backend suite | 113 passed, 1 failed, 1 live test deselected in 300.30 s. The sole failure was the reset test's backup inside the repository, caused by the check script's TEMP override. The script now uses LocalApplicationData/RequirementsStudio/test-temp. The failed test passed on focused rerun in 15.59 s: all 114 non-live cases have passed across these runs. The entire suite was not repeated after this path-only correction. |
| Frontend Vitest | 34 passed across six files |
| TypeScript, ESLint, production Vite build | Passed |
| Ruff and Python pip check | Passed |
| npm dependency audit | Zero known vulnerabilities after the focused Vitest upgrade |
| Final Edge workflow | Passed in the combined run against the production build with real cached six-input media, authenticated API and fixture inference; 54 local screenshots captured |
| Visual inspection | Login logo aspect ratio corrected and browser-asserted; mobile table overflow corrected and asserted; desktop and mobile workspace views inspected in light/dark themes. Wide tables scroll within their containers. Login keeps its fixed light panel. |

No real workspace reset, restoration, extra cloud call, model download or public deployment was performed by Phase 6. The external workspace is now empty; see the handover for demo prerequisites. The original checkout was left for concurrent work; final verification and publication use the attached Phase 6 worktree.

## Google authentication through Firebase, 8 December 2026

Implemented on top of `2252fcb`. Google sign-in only; Microsoft is modelled in configuration,
storage and the interface but refused by the server and shown as *Coming soon*. See
[Firebase authentication](FIREBASE_AUTHENTICATION.md).

### Implemented

- **Verification.** `backend/app/federated.py` verifies a Firebase ID token with the Admin SDK:
  signature, project audience, issuer, expiry, revocation and the user's disabled state, then the
  provider claim, the provider subject, a verified email address and `auth_time` freshness
  (`FEDERATED_MAX_AUTH_AGE_MINUTES`, 5 minutes of negative skew allowed). The provider comes from
  `firebase.sign_in_provider`, never from the request. Only `google.com` and `microsoft.com` are
  recognized, and Microsoft is refused even when enabled.
- **No automatic registration.** `POST /api/auth/federated` looks up `accounts.identities.key` and
  answers 403 when no account has linked that identity. Matching email addresses link nothing and
  no account is ever created or merged.
- **Explicit linking.** `GET/POST /api/auth/identities` and
  `POST /api/auth/identities/{provider}/unlink` require a session, the CSRF token and a fresh
  password confirmation (throttled like a sign-in). Unlinking deletes only that provider's
  sessions; password sessions and password sign-in are untouched.
- **One session mechanism.** Password and federated sign-in both end in the same issuance, and
  record `last_login_provider`, `last_login_at` and the issuing `provider` on the session.
- **Schema version 3.** Additive `identities`, `last_login_provider` and `last_login_at` on
  accounts, `provider` on sign-in sessions, a unique partial index on `identities.key`, an
  `(email, provider)` index, and an idempotent migration that only fills the new fields. The
  integrity check reports shared identities, duplicate providers and malformed entries. **No
  database was reset and no existing record was rewritten.**
- **Client.** The Firebase SDK is imported on demand, uses in-memory persistence and signs out of
  Firebase as soon as the ID token is read; the token is posted once and never stored. The Google
  button appears only when the server reports the provider available and the build carries the web
  configuration, with a loading state, silent popup cancellation and sanitized errors.
  `auth/account-exists-with-different-credential` directs the user to the original method instead
  of merging. A new *Account & Security* page lists every method, the linked address, the link date
  and the last successful sign-in method.
- **Secrets.** The service-account file stays outside the repository, `frontend/.env.local` is
  git-ignored, and no credential, token or Firebase subject appears in any API response or log;
  logs record exception type names only.

### Verification results

| Check | Actual result |
| --- | --- |
| Full backend suite including real cached media and the Edge browser test | 142 passed, 1 opt-in live test deselected, in 244.51 s |
| New federated tests (`test_federated.py`) | 28 passed: provider advertisement; unlinked identities refused; matching email linking nothing; password-confirmed linking and CSRF; duplicate links; cross-account reassignment refused; unlinking with session invalidation; password sessions surviving; unsupported, unknown and disabled providers; unverified email; missing subject; stale and future `auth_time`; malformed tokens never reaching Firebase; throttling; a disabled provider keeping an unusable link; password sign-in with Firebase switched off |
| Frontend tests | 39 passed across 7 files, including 5 new federated and Account & Security cases |
| TypeScript, ESLint, production Vite build | Passed |
| Ruff check and `pip check` | Passed |
| npm audit (with and without dev dependencies) | 0 vulnerabilities; `@grpc/grpc-js` is pinned by an override because `@firebase/firestore` pulls a vulnerable transitive version |
| Live end-to-end Google sign-in | **Not performed.** It needs the operator's browser and a real Google account. No Firebase project was contacted and no service-account key was read during verification. |

### Limitations

- Microsoft sign-in is not implemented. It needs a single-tenant Entra registration, a client
  secret in Firebase and an explicit decision on which Microsoft claims count as identity
  evidence; the refusal is covered by a test.
- Official Google and Microsoft brand marks are not redistributed. Place `google.svg` in
  `frontend/public/brand/` to meet Google's button branding requirement; a monogram is shown
  until then.
- Loopback HTTP only; the session cookie is still not marked Secure.

## Firebase identity binding and session authorization hardening, 8 December 2026

Focused security correction on `1d5f092` from independent source review. No new feature, no
schema change, no stored record altered.

### Corrections

1. **Linking is bound to the account address.** `POST /api/auth/identities` refuses unless the
   verified provider email equals the account's own email, both normalized to lower case. The
   address can only refuse a link; it still never creates one, so nothing is linked by email
   alone.
2. **Sign-in verifies the whole binding.** After the `identities.key` lookup, federated sign-in
   confirms provider, key, Firebase UID **and** the provider's own subject against the stored
   row. A reused UID or a row rewritten outside the linking route is refused.
3. **Rejections are throttled; outages are not.** A rejected token or rejected identity counts
   against the bounded per-client federated throttle. A 503 — Firebase unreachable or
   unconfigured — is excluded, so an outage cannot lock the workspace out of its own sign-in.
4. **The unlink race is closed from both sides.** `current()` revalidates every federated
   session on every request against the account's current links and deletes it when the link is
   gone; session issuance re-confirms the exact identity after the session row exists and rolls
   it back otherwise. Password sessions are not revalidated this way and are unaffected.
5. **The credential project must match.** A service-account key whose own project differs from
   `FIREBASE_PROJECT_ID` is refused with a sanitized 503 naming neither project nor the path.
6. **Raced duplicate links answer 409.** A `DuplicateKeyError` from the unique
   `identities.key` index becomes the same controlled 409 as the ownership check, not a 500.

### Verification results

| Check | Actual result |
| --- | --- |
| Full backend suite including real cached media and the Edge browser test | 154 passed, 1 opt-in live test deselected, in 238.01 s |
| Federated tests | 40 passed (12 new): address binding and its case/space normalization; subject mismatch; rewritten stored row; a Google session dying on unlink; a session issued during a concurrent unlink rolled back; password sessions not revalidated; rejected tokens consuming the throttle; a Firebase outage not consuming it; raced duplicate link answering 409; credential project mismatch refused and a broken credentials file reported without detail |
| Frontend tests | 40 passed across 7 files (1 new: mismatched provider address reported, nothing linked) |
| TypeScript, ESLint, production Vite build | Passed |
| Ruff check | Passed |
| Live end-to-end Google sign-in | **Still not performed.** No Firebase project was contacted and no service-account key was read by any test. |

The credential-project guard is exercised directly against the credential object, because
reaching it through the API would require a syntactically complete service-account key, which no
test may hold. The sanitized API answer for any credential failure is covered separately.

### Preserved

Password authentication, existing workspace data, schema version 3 and its documents, UI styling
and all previously delivered behaviour. Microsoft remains unimplemented; no database was reset.

## Google self-registration and user-scoped workspace access, 8 December 2026

Built on `5530ff2`. Schema version 4, additive only; no database was reset and no stored record
was removed or had an existing value replaced.

### Implemented

- **Self-registration**, off unless `AUTH_GOOGLE_SELF_REGISTRATION_ENABLED=true`. A verified
  Google identity nobody has linked creates an ordinary **member** account with no password
  hash, no administrative rights and an empty workspace, then receives the ordinary session.
  Everything is taken from the verified token; the request carries no email, name or role. An
  optional `AUTH_REGISTRATION_ALLOWLIST` of addresses or domains narrows who may register.
  Registration is not restricted to one company domain.
- **No takeover, no duplicates.** A Google address that already belongs to a workspace account
  answers 409 and directs the owner to link it with their password. Concurrent registrations of
  one identity or address are decided by the unique indexes, and the loser uses what the winner
  created.
- **Google-only accounts.** Password login refuses an account with no hash on exactly the same
  path and with the same message as an unknown address. *Account & Security* reports the real
  method, never asks for a password that does not exist, and refuses to unlink the last way in.
- **Schema v4.** Accounts gain `account_id`, `role`, `status`, `email_verified`,
  `registration_method` and `identity_generation`; `password_hash` becomes optional. Projects
  gain `owner_account_id`. New unique partial index on `account_id` and an owner index on
  projects. Migrations give existing accounts a stable id and the administrator role, and assign
  existing projects to `AUTH_MIGRATION_OWNER_EMAIL` or the single administrator — never to a
  newly registered user; with several administrators and no configured owner they stay unowned,
  which keeps them administrator-only.
- **User-level authorization.** A context variable publishes the authenticated account, and
  every project resolution adds an ownership filter, so a member reaches only their own
  projects and everything beneath them. Requirement, analysis, evidence, history, decision,
  rewrite, reevaluation, feature, release and deletion routes all pass through it; an
  unauthorized identifier is simply not found. Shared provider configuration and the connection
  test are administrator-only, refused before the request body is parsed.
- **Session binding.** Sessions record `account_id` and the linking generation. A suspended or
  deleted account, an unlinked provider, or a relink after an unlink all invalidate them.
- **Interface.** A Create an account link, a dedicated registration panel with Sign up with
  Google, back-navigation to sign-in, loading states, sanitized errors, and first-time
  registration messaging on the login button. Switching accounts clears the stored project and
  remounts the workspace, so one account's state cannot survive into another's.

### Verification results

| Check | Actual result |
| --- | --- |
| Full backend suite including real cached media and the Edge browser test | 169 passed, 1 opt-in live test deselected, in 306.65 s |
| New `test_accounts.py` | 15 passed: first registration, direct re-sign-in, registration disabled, allowlist, password-account collision, simultaneous registration, Google-only password rejection, last-method protection, revoked and unverified tokens registering nothing, suspended account losing its session, empty new workspace, cross-user project/requirement/analysis/feature/rename/delete attempts refused, administrator settings refused to members, administrator keeping the workspace, legacy project migration, logout |
| Frontend tests | 42 passed across 7 files (2 new: registration gating and the Google-only Account & Security view) |
| TypeScript, ESLint, production Vite build | Passed |
| Ruff check, `pip check`, npm audit | Passed; 0 vulnerabilities |
| Live Google registration with real accounts | **Not verified.** It needs the operator's browser and two real Google accounts. |

### Limitations

- Per-account inference and upload quotas are **not** implemented. Define them before opening
  registration beyond controlled internal testing.
- There is no administrator interface for roles, suspension or quotas; those fields are set in
  MongoDB by an operator.
- Organization multi-tenancy is deliberately not implemented; ownership is per project within
  the single workspace.
- Microsoft remains unimplemented and marked *Coming soon*.

## Stage 2, Phase 1: requirement template standardization, 8 December 2026

Built on `ff40505`. Schema version 5, additive only; no database was reset, no stored record was
removed and no existing value was replaced. Template version **1.0 — provisional**: it covers the
sections of the stakeholder template supplied on 8 December 2026 and claims no approval of
sections that were not provided. See [REQUIREMENT_TEMPLATE.md](REQUIREMENT_TEMPLATE.md) and
[REQUIREMENT_TEMPLATE_SCHEMA.json](REQUIREMENT_TEMPLATE_SCHEMA.json).

### Implemented

- **One canonical definition.** `backend/app/requirement_template.py` holds the template, its
  version and the rendering helpers. Identification and metadata, business context, the
  structured user story, atomic functional behaviours, numbered workflow steps, Given–When–Then
  acceptance criteria with provenance, and clarifications.
- **Typed missing information.** Every single-value field is an `Entry` of `{value, state, note}`
  with the states `stated`, `inferred`, `suggested`, `tbd` and `not_applicable`. A TBD carries the
  clarification question, an N/A carries the reason, and placeholder strings are normalized out of
  values rather than written into every field. The server fills no business fact itself; the
  prompts forbid inventing owners, analysts, authors, dependencies, priorities, policies, limits
  and regulatory constraints.
- **Additive storage.** The one `requirements` collection gains a `template` subdocument; the five
  existing content fields are unchanged, and the flat `acceptance_criteria` and
  `clarification_notes` are *derived* from the template by the server, so evaluation, search,
  export and every existing reader keep working. No collection per section, no second identifier
  system: IDs, timestamps, status, version, sequence, ownership and associations stay
  server-controlled.
- **Schema v5 migration.** `_migrate_template` sets `template: null` where the field is absent.
  Idempotent, fabricates nothing, and rewrites no approved record and no historical revision.
  Legacy and standardized requirements coexist; legacy sections display as unrecorded.
- **Pipeline.** Minimal prompt additions to `extract.txt` and `rewrite.txt` state the template
  rules. Strict Pydantic validation applies to every provider, and the `json_schema`,
  `json_object` and prompt-only structured-output modes are preserved. Every section must be
  present: an invalid or partial response is retried, naming the failing places, and then fails
  the analysis with an error. Nulls, capitalization of fixed choices and a numeric next step are
  accepted. The schema is sent without titles, descriptions or defaults to save request budget.
- **Traceability.** Source references on behaviours and criteria are kept only when they name a
  known segment. Unverified-quotation and conflict notes are stored in the template, so deriving
  the flat fields keeps them. A reviewer's edit, or a rewrite the reviewer accepts, can still
  remove one, which lifts its score cap at the next reevaluation; earlier revisions keep it.
  Consolidating duplicates unites their templates and records disagreements.
- **Lifecycle.** A standardized requirement cannot lose its template, an incomplete rewrite is
  refused and rewriting a legacy record creates no template. Pending requirements are edited section by section; a confirmed revision
  increments the version, returns the record to pending, replaces the evaluation with a `required`
  one for the new version and preserves source evidence and system metadata. Approved requirements
  stay frozen. Revision snapshots carry their own template version. Project-level and user-level
  authorization is unchanged, and the structured payload grants no access across projects.
- **Review interface.** Twelve numbered collapsible sections with state chips that distinguish
  source-stated, inferred, suggested, TBD and N/A, built from the existing design system,
  branding, themes and responsive layout. History and the rewrite comparison show the template
  sections too. Unrelated screens were not redesigned.

### Review before commit

A read-only adversarial review of the change confirmed defects that the first test run had not
caught. Fixed, each with a test unless noted:

- merging duplicates reported paraphrases and different document names as source conflicts, which
  capped the alignment score; it could also exceed the note limit and fail the analysis, and it
  dropped the duplicate's workflow, behaviour priority, notes and criterion question;
- a rewrite that omitted fields inside a section erased them;
- nulls, "Must have" and a numeric next step rejected a whole extraction;
- an extractor could mark its own assumptions validated, and a criterion stayed source-stated
  after its only citation was removed;
- the editor stored a different state from the one chosen for TBD and N/A, renumbered workflow
  steps under their "next step" references and reused removed references;
- history showed no template content; the legacy notice called pending content approved (no new
  test).

### Verification results

| Check | Actual result |
| --- | --- |
| New `test_template.py` | 38 passed: template validation and gap reporting, server-owned version, typed unknowns with standard questions, provenance, note prefixes and limits, retention of evidence-check notes, duplicate consolidation, unknown source references, the three structured-output modes, invalid and partial responses failing openly, structured revision with evaluation invalidation, revision history, approved immutability, template protection on rewrite and revision, legacy compatibility, idempotent migration, the note limit under repeated merges, accepted provider variations and rewrites that omit fields |
| New `template.test.tsx` | 6 passed: twelve sections with TBD, N/A and provenance indicators, legacy sections unrecorded, structured editing sent as the revision, state, step and reference handling in the editor, template snapshots in history, field and story rendering |
| Full backend suite including real cached media and the Edge browser test | 207 passed, 1 opt-in live test deselected, in 257.04 s |
| Frontend tests | 48 passed across 8 files |
| TypeScript, ESLint, production Vite build | Passed |
| Ruff check, `pip check` | Passed |
| Live provider extraction with the new template | **Not performed.** All inference in these checks is the loopback fixture. |

The Edge browser test failed twice during development with `Whisper initialization failed` while
about 1.7 GB of memory was free, and passed once more was available.

### Limitations

- Template version 1.0 is provisional: only the supplied first-page sections are represented.
- Phase 1 deferred the quality rubric to Phase 2. Prompt optimization, retrieval augmentation
  and multi-model comparison remain outside both phases.
- Source references are shown with behaviours and criteria but are not editable.
- At the Phase 1 baseline, alignment covered the flat requirement fields. Phase 2 extends
  alignment to the canonical template.
- Lists, priorities, behaviours and workflow steps have no stated/inferred/suggested label.
- A requirement filled to every template limit is far larger than before, and its embedded history
  would reach MongoDB's document size limit after fewer revisions.
- Extraction is considerably larger than before: at `CHUNK_CHARACTERS=10000` each request now
  carries 2,000 characters of source text instead of 6,278, and each requirement uses several times
  the output tokens. See *Request size and cost* in [REQUIREMENT_TEMPLATE.md](REQUIREMENT_TEMPLATE.md).
- Legacy requirements are not backfilled into the template, by design.

## Stage 2, Phase 2 — requirement quality and full-template alignment, 8 December 2026

Generation and reevaluation share one bounded provider request per standardized batch. Quality rubric 1.0 grades eight dimensions. Alignment v2 examines claims throughout the template against source evidence. Schema v6 stores the assessments independently with their content versions. Review shows the scores, evidence findings, component explanations and score limits. Confirmed rewrites invalidate both assessments and retain the previous results in revision history.

### Final review

A focused review covered score caps, full-template grounding, partial failure recovery, content-version and sequence guards, approved-record immutability, the additive migration from schema v4, user-level authorization and credential exposure. It confirmed five defects, each fixed with a regression test that failed before the fix:

1. A renumbered evaluator answer could attach a quality judgment to another requirement in its batch. Judgments now count only when the batch's indices are trusted and each requirement is named once.
2. Approving a record while its assessment still waited for that content left the assessment `required` permanently. Approval now closes it as `unavailable`, with the reason "Approved before this content was assessed."
3. An absent judgment did not cap the score unless its matching defect was also listed. Each absent judgment now carries its defect's ceiling.
4. Placeholder wording such as "TBC", "TBD." or "To be confirmed" counted as a behaviour or a criterion. It is now treated as absent.
5. A blank list line, or more than 20 assumptions, unsupported claims or questions, discarded the whole alignment. Those lists are now cleaned or cut instead.

The review found no defect in score calculation, full-template grounding, partial failure recovery, the version and sequence guards, approved-record immutability, the migration or user-level authorization.

### Verification

| Check | Result |
| --- | --- |
| Full backend suite, `-m "not live"`, including the 11-example benchmark | 241 passed, 1 opt-in live test deselected |
| Full regression run before the final fixes | Lint, typecheck, 233 backend tests (1 deselected), 51 frontend tests in 8 files, production build and Ruff passed |
| Frontend changes since that run | None. Its frontend suite started after the last frontend edit |
| Targeted regression tests | Seven new cases that failed before the fixes and pass after them |
| Migration from a schema v4 shape, disposable database | Template null, quality block legacy, existing values unchanged, rerun idempotent |
| Live provider measurement | Not performed. All inference was mocked or a loopback fixture |

### Workspace database

The API process started at 20:56 IST upgraded the workspace database from schema 4 to schema 6. The migration is additive: it adds quality blocks and replaces no existing value. That process loaded the code before the final fixes, so it must be restarted to use them.

### Evaluation batching (deferred to Stage 2 Phase 4)

Before Phase 2, at `CHUNK_CHARACTERS=10000`, about eight small requirements shared one evaluator request. A small standardized requirement (3,155 characters) now exceeds the 3,001 characters left, so about one is sent per request; two fit at 16,000. Call count, latency and tokens per requirement are higher, and no live measurement shows whether result quality changes. Optimization, such as a more compact schema or a larger chunk size set against measured output limits, belongs to Stage 2 Phase 4.

### Limitations

- The complete stakeholder login example, empirical provider accuracy and representative production latency remain open. The benchmark uses mocked judgments.
- Rubric weights, caps and bands are provisional engineering proposals. Only the Excellent band is anchored by the supplied example.
- One invalid or missing alignment item fails alignment for its whole batch. An unrecognized claim status does the same, because dropping one claim could hide a contradiction. Invalid halves are not requested again automatically; use Reevaluate.
- Segment excerpts are bounded at 4,000 characters.
- The combined response is subject to `LLM_TOKEN_BUDGET`. A low value can truncate it, which fails both assessments for that request. Token use is not split per assessment.

### Roadmap

Stage 2 has seven phases. Retrieval augmentation is deferred.

[Assessment rules](QUALITY_ASSESSMENT.md) · [Benchmark results](QUALITY_BENCHMARK.md)

## Stage 2, Phase 3 — prompt engineering and generation control

The generation pipeline now uses five versioned prompts. Extraction includes classification.
Consolidation compares obligation details and retains unique evidence and criteria. The existing
rewrite and assessment operations share the same registry and untrusted-data boundary.
Request records capture prompt provenance, inference settings and validation failures.

The controlled library example retained its one expected obligation and both fixture scores.
Extraction message content fell from 9,033 to 7,804 characters. At a 10,000-character budget,
eight standardized evaluation inputs still occupied eight batches. Phase 4 can use these
measurements to evaluate batching changes. Live model accuracy and token usage remain unmeasured.

[Generation controls](PROMPT_ENGINEERING.md) · [Before-and-after measurements](GENERATION_BASELINE.md)

Release verification passed 245 backend tests, including the six-input Edge workflow, and 51
frontend tests. One live provider test was deselected. A subsequent focused check of the final
request-recording and consolidation changes passed all seven tests, including the additional
exhausted-retry regression. TypeScript, ESLint, Ruff, pip check and the production build passed.
