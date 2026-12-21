# Presentation walkthrough: the testing agent on applications it has never seen

Status: written 21 December 2026 for the presentation of Phase 7. Every number in this file comes from a run that is
named next to it. Results from the **mock model** are labelled as such and say nothing about how a hosted model
(DeepSeek) performs; no hosted model was called to produce anything below.

## What you are showing

One engine tests web applications it knows nothing about. Requirements Studio is only one of its adapters.

```
Explorer (LangGraph)    rules.py: what an action can prove      driven/: cases from approved requirements
        |                                                       smoke_run.py: cases a person wrote and approved
   Channel ── Browser (a disposable copy of Requirements Studio)
           └─ ExternalBrowser (an authorized testing environment of any application, safety.py)
        |
   explore.mjs (Playwright; devices, diagnostics, evidence)
```

- **Testing Environments**: a person with the Super User role registers an application (address, scope, permitted
  changes, a credential *reference*), validates it and authorizes it. The server checks every request against that
  authorization; production and unauthorized addresses are refused. See [TESTING_ENVIRONMENTS.md](TESTING_ENVIRONMENTS.md).
- **Three ways to test it**: autonomous exploration (the model chooses, code judges), requirement-driven cases (from
  approved requirements), and a **smoke suite** a person wrote in a spreadsheet and approved (no model at all).
- **Eight roles**: only the Super User configures environments; the other roles ask for access to a project and the
  Super User approves, rejects or revokes it. See [FUNCTIONAL_TESTING_ACCESS.md](FUNCTIONAL_TESTING_ACCESS.md).
- **Evidence and reports**: live preview, network/console/elements diagnostics, per-session PDF and Excel, a
  consolidated PDF and Excel across device profiles, and defect review (approve, reject, needs investigation) with
  publishing of an approved defect to Jira (verified against a loopback mock only).

## Before the demonstration

1. Prerequisites and install: [README](../README.md#start-on-windows) (`scripts\setup.ps1`). MongoDB must be running.
2. In the private root `.env` (never committed) or the server environment:

   ```dotenv
   AUTH_REQUIRED=true
   FUNCTIONAL_TESTS_ENABLED=true
   FUNCTIONAL_TESTS_AUTONOMOUS=true
   FUNCTIONAL_TESTS_CRED_CLIENTELE_USER=tester
   FUNCTIONAL_TESTS_CRED_CLIENTELE_SECRET=demo-fixture-secret
   ```

   The two `CRED_CLIENTELE` lines are the synthetic sign-in of the demonstration customer register. They are read by the
   server only; the application is registered with the reference `CLIENTELE` and no password is ever typed in the browser.
   Autonomous exploration (steps 3 and 4 of the script) calls the configured model provider and spends within the cap shown
   in its status line (see [AUTONOMOUS_TESTING.md](AUTONOMOUS_TESTING.md)). The access flow, applications, reports, defect
   review and the smoke suite call no model. **No hosted model was called while this was built**, so run the script once
   beforehand, steps 3 and 4 above all, and expect results that differ from the mock figures below.
3. Build and start (two terminals):

   ```powershell
   npm.cmd --prefix frontend run build
   powershell -ExecutionPolicy Bypass -File .\scripts\backend.ps1
   ```

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\frontend.ps1
   ```
4. Start the three demonstration applications, each in its own terminal. They are synthetic, serve on loopback only
   and know nothing about Requirements Studio. `--planted` serves one with its controlled defects; leave it off for a
   healthy copy.

   ```powershell
   .\.venv\Scripts\python.exe -m backend.tests.fixtures.serve shop --planted
   ```

   ```powershell
   .\.venv\Scripts\python.exe -m backend.tests.fixtures.serve register --planted
   ```

   ```powershell
   .\.venv\Scripts\python.exe -m backend.tests.fixtures.serve appointments --planted
   ```

| Application | Address | What it is | Sign-in | Permitted changes to register |
|---|---|---|---|---|
| Fieldhouse Outfitters (shop) | `http://127.0.0.1:8101` | Catalog, cart with quantities, checkout form, order history | none | `POST /cart/(add\|remove)`, `POST /checkout` |
| Clientele (customer register) | `http://127.0.0.1:8102` | Sign-in, paged customer list with search, registration form, deletion | form, reference `CLIENTELE` | `POST /customers`, `POST /customers/[0-9]+/delete` |
| Appointment book | `http://127.0.0.1:8103` | Booking form with selects and a date, appointment list, cancellation | none | `POST /book`, `POST /appointments/[0-9]+/cancel` |

They differ in structure on purpose: the shop is a multi-step purchase with arithmetic and a persisted order, the
register is a sign-in protected master list with pagination, search, validation and deletion, and the appointment book
is built from selects and dates with a time slot that can be taken. The agent is given none of this; it sees the pages.

## Demonstration script (about twelve minutes)

1. **Access (2 min).** Sign in as a Business Analyst: *Functional Testing* says access has not been granted and offers
   *Request access* with an optional reason. Sign in as the Super User in a second window: *Access requests* shows the
   request; *Approve*. The analyst's page unlocks within seconds without signing in again and a notification appears. The
   analyst can be revoked at any time, which also stops anything that person has running.
2. **Register the shop (2 min).** *Add an application*: name, `http://127.0.0.1:8101`, type `local`, scope `/`, the two
   permitted changes above. *Validate Connection* (checks names and reachability, opens nothing), then *Authorize this
   application*. Point out what is refused: a production type, plain `http://` outside loopback, an address that carries
   credentials, private or metadata addresses (the full list is in [TESTING_ENVIRONMENTS.md](TESTING_ENVIRONMENTS.md)).
   Changing the scope or a permitted change later withdraws the authorization.
3. **Autonomous run on the shop (3 min).** *Run Functional Testing*. Show the live preview, the status line (actions,
   model requests, spending cap) and *Diagnostics* (Network, Console, Elements, Failure analysis). When it ends, show
   *Results*: each finding says what was expected, what happened, the steps to reproduce and a screenshot. A finding is
   *confirmed* when the same symptom happened again after a reload and *suspected* when it was seen once or rests on the
   model's choice of criterion; a person still decides each one in *Defect review*. The agent never reports what it did
   not check, and *Discovery inventory and coverage gaps* lists the features it did not reach.
4. **A phone (1 min).** Choose *Android phone (Pixel 7 emulation)* in *Testing configuration* and run again. The
   shop's fixed-width page is reported as a layout defect on the phone profile and not on the desktop. The note above the
   selector is deliberate: browser emulation is not native mobile application testing.
5. **Review and reports (2 min).** In *Defect review* approve one finding, reject one with a reason and mark one *Needs
   investigation*; *Download PDF Report* and *Download Excel Report* for the session; *Consolidated PDF/Excel* combines
   the latest finished session of each device profile (cover, sanitized address, device profiles, findings by severity,
   evidence, untested features, usage and cost; Excel sheets Summary, Test cases, Defects, Device comparison, Requirement
   traceability, Coverage). *Publish to Jira* works only for an approved defect and only when the server has
   `FUNCTIONAL_TESTS_JIRA_URL`, `_PROJECT` and `_CREDENTIAL` set; otherwise it says so. Leave them unset for the
   demonstration: nothing is sent anywhere.
6. **Smoke suite (2 min).** Register the customer register with credential reference `CLIENTELE`, authorize it, then
   in *Smoke suite* choose the *Download a template*, edit or use your own sheet, *Approve exactly these cases* and
   *Run smoke suite*. Cases run exactly as approved with no model; a failed expectation is a defect, a control that
   cannot be found is *unverified* for a person to decide, and a control that is plainly the same but renamed is used
   *for that run only* and reported (the approved step is never rewritten).

## Defects found, with evidence

The table below is from the run command in the next section. **The model was the repository's label-blind mock policy,
not DeepSeek.** The mock sees the same controls a real model would see but has no knowledge of the defects; it cannot
read the planted-defect names, which exist only in the fixture and the harness table that attributes findings.

**Run:** 21 December 2026, `backend/tests/test_environment_runs.py` with `ENV_RUN_VERBOSE=1 -s`; all six sessions (each
application healthy and with its defects) took 174 seconds in total. Autonomous mode plus the approved requirement texts the
harness supplies for each application (what the application *should* do, as for a real project; never which behaviour is
broken). Headless Edge, loopback fixtures, **mock label-blind model**. The harness allows 60 browser actions and 100 model
requests per session (the product defaults are 40 and 48); no session came near either (18 to 35 recorded steps and 2 to 6
model requests), so the higher allowance did not change the result.

| Application | Planted behavioural defects | Found | Not found | False alarms on its healthy copy | Planted copy: checks passed / failed / unverified | Model requests | Time |
|---|---|---|---|---|---|---|---|
| Fieldhouse Outfitters (shop) | 5 | 4 | an order that is confirmed on screen but never appears in the order history | 0 (11 / 0 / 1) | 7 / 5 / 2 | 6 | 25 s |
| Clientele (customer register) | 5 | 2 | a search that ignores what was typed; a deletion that leaves the customer listed; a duplicate e-mail address accepted | 0 (14 / 0 / 3) | 12 / 2 / 3 | 3 | 35 s |
| Appointment book | 3 | 2 | a time slot that can be booked twice | 0 (6 / 0 / 1) | 5 / 2 / 1 | 2 | 25 s |
| **Total** | **13** | **8 (62%)** | **5** | **0 across the three healthy copies** | | | |

The shop also carries a fixed-width layout defect that exists only on a narrow screen. It is not in the table because a
desktop session cannot see it; `backend/tests/test_device_profiles.py` shows the same application reported on the Android
phone profile (412 px wide) and **not** on the tablet or desktop profile, and a responsive copy clean on an iPhone profile.

What was found, as the agent reported it (all eight stayed **suspected**: none reached *confirmed*, which needs the same
symptom to recur after a reload within the run's limits, so a person decides each one in Defect review):

| Application | Where | Expected, and what the agent saw |
|---|---|---|
| Shop | Quantity | Requirement REQ-S1 AC-1 refuses "11"; the form accepted it and moved on. |
| Shop | Cart total | The two lines add up to 245; the page shows a total of 80. |
| Shop | Remove | The page said "Item removed." but the row "Water bottle x 11 = $165" is still listed. |
| Shop | Checkout, Full name | Requirement REQ-S2 AC-1 refuses an empty name; the form accepted it and moved on. |
| Register | New customer, Age | Requirement REQ-C1 AC-1 refuses "17"; the form accepted it and moved on. |
| Register | New customer, First name | Requirement REQ-C1 AC-1 refuses an empty name; the form accepted it and moved on. |
| Appointments | Date | Requirement REQ-A1 AC-1 refuses a past date ("2026-12-20", the fixture's today being 2026-12-21); the form accepted it. |
| Appointments | Cancel appointment | The page said "Appointment cancelled." but the row for 2026-12-20 11:00 is still listed. |

In the product each finding also carries its reproduction steps, a screenshot and the network and console evidence of the
step. The three findings that are not about a requirement (the total, and the two "removed" or "cancelled" but still listed
cases) come from rules that hold for any application, not from anything specific to these three.

Why the five were missed (for the presenter, if asked): none of the sessions chose the delete action, and the other four
need a sequence (place an order and then read the order history; register the same address twice; search and then compare the
results with what was typed; book the same slot twice) that the mock policy did not follow within its limits. This was read
from the run's log, not investigated further.

**Before and after** (same harness, same mock model, measured during development before and after the stateful
multi-step work): 5 of the 13 planted defects before, 8 of 13 after, and no false alarm on any healthy copy after.

**These numbers describe the mock policy, not DeepSeek or any hosted model.** The mock chooses among the controls it is
shown by their labels and types and knows nothing about the defects; it does not try everything within its limits. It is
also a development benchmark: these three fixtures were used while the explorer was built, so the 8 of 13 is
a regression measure, not a held-out evaluation. The honest test of generality is an application the engine has never seen,
which is what the live demonstration with a fresh fixture shows.

## Reproduce every claim

All of these run on loopback against a scratch MongoDB, use no hosted model and create and remove their own
`requirements_studio_test_` databases.

```powershell
$env:MONGODB_URI = "mongodb://127.0.0.1:27018"   # a scratch MongoDB, never the live database
.\.venv\Scripts\python.exe -m pytest backend\tests\test_environment_runs.py -s            # the three-application benchmark
.\.venv\Scripts\python.exe -m pytest backend\tests\test_smoke_run.py                       # smoke suite and self-healing
.\.venv\Scripts\python.exe -m pytest backend\tests\test_device_profiles.py                 # device profiles
.\.venv\Scripts\python.exe -m pytest backend\tests\test_consolidated_report.py             # consolidated PDF and Excel
```

```powershell
$env:STUDIO_UI_SCREENSHOTS = "E:\scratch\shots"    # keep a picture of every screen, three widths, light and dark
.\.venv\Scripts\python.exe -m pytest backend\tests\test_workspace_visual.py
```

The last test drives the production build in Microsoft Edge: a Business Analyst requests access, the Super User approves,
the analyst's workspace unlocks, and the Super User imports, approves and runs a smoke suite. Every screen is checked at
desktop, tablet and phone widths in both themes for sideways scrolling and for controls outside the screen.

## Limits, stated plainly

- **Mock versus hosted model.** The measured detection rates above are for the mock policy. A hosted model will choose
  differently; this repository has not measured it, and the live-provider check is left to you (it spends money).
- **Some planted defects are not found** by the engine today (listed in the results). They are reported as misses, not
  hidden, and the benchmark asserts only a floor (4, 2 and 2 for the three applications) and no false alarm on a healthy copy.
- **The benchmark is a development set.** The explorer was improved while these three fixtures were in view, so the rate is
  a regression guard. A new application is the real test; the fixture server makes it easy to add one.
- **Emulation is not a device.** Device profiles are Playwright browser emulation (viewport, user agent, touch). They
  find layout and responsive-behaviour defects; they are not native Android or iOS application testing.
- **Dev Tunnels.** *Validate Connection* reports a tunnel that asks for a sign-in, shows a warning page or has expired, and
  says what to change; it is never bypassed. Human-assisted sign-in (a person signs in in a visible browser and the agent continues) is **not built**.
- **No real Jira.** The Jira adapter was verified against a loopback mock only. A real project's field names and issue
  type are untested, and creating real issues needs separate approval and credentials.
- **PDF reports** were verified by extracting their text and checking their structure; no renderer was available here,
  so the page layout has not been inspected visually.
- **Brand images** (`frontend/public/brand`) are supplied locally and are not in the repository, so a fresh clone
  shows the application without its logos.
- The engine's boundary with Requirements Studio is a code boundary (`exploration/` and `external/` on one side, the
  Studio adapter in `exploration/browser.py` on the other), not a separate package.
