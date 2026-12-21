# Testing environments and requirement-driven testing of other applications

Status: milestones 1 to 3 of Phase 7 (see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)). What is not built is
listed at the end and is not described anywhere else as available.

## What it is

The autonomous functional tester (LangGraph explorer, Playwright driver, RAG grounding, diagnostics, spending
controls) can run against an **authorized testing environment** of any web application instead of its own disposable
copy of Requirements Studio. The Studio adapter is the original `Browser`; an environment is an `ExternalBrowser`.
Both are `Channel`s, so the explorer, the rules and the report know nothing about either application.

```
Explorer (graph.py)  ──  rules.py (what an action can prove)   driven/ (cases from approved requirements)
        │                                                                  │
   Channel ── Browser (disposable Studio copy)          ExternalBrowser (authorized environment, safety.py)
        │
   explore.mjs (Playwright, one driver for both)
```

## Authorizing an environment

`/api/functional-tests/environments` (all routes check the caller's permission on the environment's project on the
server; a project the caller cannot reach is indistinguishable from a missing one):

| Route | Permission | Notes |
|---|---|---|
| `GET /` | `testing_environments.read` | Never shows which credential is used unless the caller may manage |
| `POST /`, `PUT /{id}`, `DELETE /{id}` | `testing_environments.manage` | Delete archives |
| `POST /{id}/validate` | `testing_environments.validate` | Resolves names only; opens no browser |
| `POST /{id}/authorize`, `/revoke` | `testing_environments.authorize` | Fails closed if any check fails |

Manage, validate and authorize are administrative permissions held by the Super User only; read is held by the
Quality Engineer, Reviewer and QCoE Leader at their projects. See [ROLE_PERMISSION_MATRIX.md](ROLE_PERMISSION_MATRIX.md).

An environment holds: type (`local`, `development`, `test`, `staging`, `sandbox`; production is refused), base URL,
extra allowed origins, a start page, scope paths, authentication (`none`, `form` or `basic`, with a **credential
reference**), permitted changes (method + path expression, matched against whole paths), execution limits (never
above the server's), evidence options (trace, video), reference data (an "as of" date and reference tables) and,
for a host with no sign of being a test copy, an explicit confirmation that it is not production.

An authorization covers exactly the settings it was given: changing an origin, scope, account, permitted change or
evidence option withdraws it; shortening a limit does not.

### Credentials

A credential is a **reference** such as `GOLF_STAGING`. The account is read by the server only, from
`FUNCTIONAL_TESTS_CRED_<REF>_USER` / `_SECRET` in the server environment or the ignored root `.env`. A secret in an
API request is dropped and never stored. The value is given to the browser process, never to the model, a prompt, a
log, the database, a screenshot (password fields are masked) or a report; traces are rewritten without it or
discarded. Signing in happens in a separate browser context before anything is recorded.

### What is refused

Production types; http outside a loopback fixture; credentials or fragments in an address; literal or private
addresses; hosts that resolve to loopback, link-local, private or metadata addresses (checked when authorizing and
again, pinned, when a session starts); this application's own ports; a permitted change that covers every path.
Inside a run the driver aborts any request to another origin, a page outside the scope, and any change that no
permitted-change rule covers. A removal is tried only on a row that holds a value this run created.

## Starting a session

`POST /api/functional-tests/sessions {"strategy": "environment", "environment_id": ...}` (Super User). The session
records the environment's name and its settings fingerprint; it is checked again when it starts. The session reads
the project's approved requirements, plans in batches as before, and is held to the existing request, token and
spending allowances. Nothing about an environment raises a limit.

## Requirement-driven cases

`backend/functional_testing/driven/` reads measurable rules from approved requirements (lengths, character sets,
required fields, formats, numeric ranges, age bands, dates that must not lie on one side of today, dependent fields,
uploads) and builds positive, negative and boundary cases laid over the fields a page has. Each case fixes its
expected outcome before the action, records requirement, revision and clause, and is judged by a deterministic
oracle from what the browser saw. A case passes only when the page showed what the rule says; a click that worked, a
redirect, or HTTP 200 is not that. A refusal that names another field is `unverified` (reason `other_field`), not a
pass. No value, limit, label or message in the code names an application.

## Verification fixtures

`backend/tests/fixtures/sites.py` serves three structurally different applications on loopback (shop, customer
register with sign-in, appointment book) with controlled defects named only by the test harness.
`backend/tests/test_environment_runs.py` runs the real explorer in real Edge against each, healthy and defective,
with a **label-blind mock model**, and measures detection from what the agent reported. The agent receives pages and
approved requirements, never a defect name, a selector or an expected answer.

Last measured run (mock model, local, unpaid):

| Application | Planted | Detected | Missed | False positives | Model requests | Seconds |
|---|---|---|---|---|---|---|
| shop | 5 | 2 | 3 | 0 | 5 | 25 |
| customer register | 5 | 2 | 3 | 0 | 3 | 40 |
| appointment book | 3 | 1 | 2 | 0 | 2 | 28 |

The healthy runs report 0 failures. The misses are defects that need state across several steps (cart total after
two additions, an order appearing in the list, a removal that changes nothing, a search that does not filter, a
duplicate email, double booking, cancellation); the engine does not yet set up preconditions or compare state across
pages. The mock model says nothing about how a real model would explore.

## Not built yet

Stateful and multi-step checks; the defect review lifecycle (approve, reject, needs investigation) and its audit;
Jira (adapter and mock); Excel report; video evidence handling beyond the storage hooks; QA smoke-test import;
self-healing locators; the Testing Environments and defect screens of the client; the QCoE adapter split of the
generic engine into a separate package.
