# Who may run functional tests, and how a person asks

The AI Functional Testing page is offered to every role. What a person can do there is decided by the server, one request at a time.

| Who | Default | What they can do |
| --- | --- | --- |
| Organization Super User | All projects | Add, validate and authorize applications; run on any authorized application; decide access requests; review and publish defects |
| Quality Engineer | The projects they are assigned to | Run on the authorized applications of those projects, read results, download reports |
| Organization User, Portfolio Owner, QCoE Leader, Business Analyst, Reviewer, Project Member | None | Ask the Super User for one project; run only after approval |

An approval is a record, not a role change. It grants **running tests on one project** and nothing else: no environment settings, no credentials, no other project, no organization-wide `functional_tests.run_all`. It never replaces the authorization of the application itself: an application the Super User has not authorized still cannot be started by anyone.

## The workflow

1. The person opens **Functional Testing**, chooses a project and presses **Request access** (an optional reason, at most 400 characters). The page says: "Your request to access the AI Functional Testing Agent has been sent to the Super User. Please wait for approval."
2. Every active Super User gets a notification in the bell (with a toast) and the request appears under **Access requests** on the same page with its requester, role, project and reason.
3. The Super User approves, or rejects with an optional reason. A request is decided once; a second decision, or a second Super User deciding at the same moment, is refused with the current state.
4. The requester's page changes on its next status read (about five seconds), without signing out: **Access granted.** unlocks the application list; **Access rejected.** shows the reason and allows a new request after a one-minute pause.
5. The Super User may later **revoke**. The requester loses access on their next request, is notified ("Access revoked."), and every session they have running on that project is asked to stop. A session that is mid-step also rechecks the grant before each action and ends with "Access was withdrawn".

## Rules the server enforces

* Only the Super User decides; nobody, including a Super User, decides their own request, and a Super User cannot request.
* One open request per person and project (a database unique index), so two clicks or two tabs make one.
* A request needs the project to be visible to the person; another project's application looks missing (404), not forbidden.
* A person with a grant sees and controls only the sessions they started, on projects where they may still test. They cannot approve a generated test for reuse, review or publish defects, or read the credential reference of an application.
* Every request, approval, rejection and revocation is audited (`functional_test_access.*`) with the project and the reason.

## Storage and migration

Two additive collections in the functional testing results database (`<application database>_ft`, not the application's own database): `functional_access_requests` and `functional_access_notices`. Nothing existing is modified.

```powershell
python -m backend.functional_access_plan            # dry run: reads only, prints what would be created
python -m backend.functional_access_plan --apply    # creates the collections and indexes
```

Starting the server with `FUNCTIONAL_TESTS_ENABLED=true` creates the same collections and indexes, so the dry run is the way to see the change first. This has not been applied to the live database; that needs its own approval and a backup.

## Not built

The dashboard has no separate counter for pending requests: the bell, its unread count and the **Access requests** section on the Functional Testing page carry it.
