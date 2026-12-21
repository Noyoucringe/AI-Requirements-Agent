"""Who may run functional tests on a project: roles, requests, approval, rejection, withdrawal.

Every rule is checked against the server with real sessions for each role. No browser starts and no model is asked.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from backend.functional_testing import access_requests as ar

from .test_functional_testing import BASE, enabled_world

ACCESS = BASE + "/access"
ENV = BASE + "/environments"
EIGHT = ("su", "ou", "po", "qcoe", "qe", "ba", "rev", "mem")
ASKERS = ("ou", "po", "qcoe", "ba", "rev", "mem")  # the six who need the Super User's approval
PA1 = "Project A1"


def state_for(user, project_id):
    rows = user.get(ACCESS + "/status").json()["projects"]
    found = [row for row in rows if row["project_id"] == project_id]
    return found[0] if found else None


def make_environment(world, name="Fixture shop", project="PA1"):
    """An authorized loopback environment, as the Super User would leave it."""
    su = world.user("su")
    made = su.post(ENV, json={"project_id": world.ids[project], "name": name, "type": "local",
                              "base_url": "http://127.0.0.1:9", "start_path": "/", "auth": {"method": "none"},
                              "allowed_writes": [], "confirmed_non_production": True})
    assert made.status_code == 201, made.text
    return made.json()["environment_id"]


@pytest.mark.explicit_scope
def test_each_of_the_eight_roles_has_the_default_or_a_request_and_never_the_organization_wide_permission(provider_server):
    with enabled_world(provider_server[0]) as world:
        assert world.user("su").get(ACCESS + "/status").json()["default"] is True
        # The Quality Engineer holds it for the project they are assigned to, nothing else.
        assert state_for(world.user("qe"), world.ids["PA1"])["state"] == "default"
        for key in ASKERS:
            row = state_for(world.user(key), world.ids["PA1"])
            if row is not None:  # an Organization User may not see the project at all
                assert row["state"] == "none" and row["can_request"] is True, key
        # Nobody but the Super User may start an unrestricted session, whatever they were granted.
        for key in EIGHT[1:]:
            assert world.user(key).post(BASE + "/sessions", json={"strategy": "autonomous"}).status_code in (403, 404), key
            assert world.user(key).post(BASE + "/sessions", json={"strategy": "regression"}).status_code in (403, 404), key


@pytest.mark.explicit_scope
def test_a_request_is_decided_once_and_approval_unlocks_one_project_without_a_new_sign_in(provider_server):
    with enabled_world(provider_server[0]) as world:
        su, mem = world.user("su"), world.user("mem")
        eid = make_environment(world)
        project = world.ids["PA1"]
        assert mem.get(ACCESS + "/environments").json()["environments"] == []
        assert mem.post(BASE + "/sessions", json={"strategy": "environment", "environment_id": eid}).status_code in (403, 404)

        asked = mem.post(ACCESS + "/requests", json={"project_id": project, "reason": "Release check"})
        assert asked.status_code == 201, asked.text
        rid = asked.json()["request_id"]
        assert mem.post(ACCESS + "/requests", json={"project_id": project}).status_code == 409  # duplicate
        assert state_for(mem, project)["state"] == "pending"

        # The Super User is told, through the same kind of notice as every other pending item.
        notice = su.get(ACCESS + "/notifications").json()
        assert notice["unresolved"] == 1 and notice["items"][0]["request_id"] == rid
        assert su.get(ACCESS + "/requests", params={"status": "pending"}).json()["counts"]["pending"] == 1

        # Nobody else decides, and the requester cannot approve themselves.
        for key in ("qe", "rev", "po", "mem"):
            assert world.user(key).post(f"{ACCESS}/requests/{rid}/approve").status_code == 403, key
            assert world.user(key).get(ACCESS + "/requests").status_code == 403, key

        approved = su.post(f"{ACCESS}/requests/{rid}/approve")
        assert approved.status_code == 200 and approved.json()["status"] == "approved"
        assert su.post(f"{ACCESS}/requests/{rid}/approve").status_code == 409  # decided once
        assert su.post(f"{ACCESS}/requests/{rid}/reject").status_code == 409
        assert su.get(ACCESS + "/notifications").json()["unresolved"] == 0

        # Same session, no logout: the next request already sees the grant.
        assert state_for(mem, project)["state"] == "granted"
        mine = mem.get(ACCESS + "/notifications").json()
        assert mine["unread"] == 1 and mine["items"][0]["title"] == "Access granted."
        assert [e["environment_id"] for e in mem.get(ACCESS + "/environments").json()["environments"]] == [eid]
        assert mem.get(BASE + "/sessions").status_code == 200
        # The grant is for tests on that project and nothing else.
        assert mem.post(BASE + "/sessions", json={"strategy": "autonomous"}).status_code == 403
        assert mem.post(ACCESS + "/requests", json={"project_id": project}).status_code == 409
        assert mem.get(ENV).status_code == 403  # settings stay with the Super User
        assert mem.post(ENV, json={}).status_code in (403, 422)
        assert world.user("rev").get(ACCESS + "/environments").json()["environments"] == []
        audits = {row["action"] for row in world.find("audit_logs", {"resource_type": "functional_test_access"})}
        assert {"functional_test_access.requested", "functional_test_access.approved"} <= audits


@pytest.mark.explicit_scope
def test_a_rejection_carries_a_reason_and_a_new_request_waits_a_minute(provider_server):
    with enabled_world(provider_server[0]) as world:
        su, ba = world.user("su"), world.user("ba")
        project = world.ids["PA1"]
        rid = ba.post(ACCESS + "/requests", json={"project_id": project, "reason": "Need it"}).json()["request_id"]
        refused = su.post(f"{ACCESS}/requests/{rid}/reject", json={"reason": "Not this sprint"})
        assert refused.status_code == 200 and refused.json()["decision_reason"] == "Not this sprint"
        row = state_for(ba, project)
        assert row["state"] == "rejected" and row["decision_reason"] == "Not this sprint" and row["can_request"]
        note = ba.get(ACCESS + "/notifications").json()["items"][0]
        assert note["title"] == "Access rejected." and "Not this sprint" in note["message"]
        assert ba.get(BASE + "/sessions").status_code in (403, 404)
        again = ba.post(ACCESS + "/requests", json={"project_id": project})
        assert again.status_code == 409 and "wait" in again.json()["detail"].lower()
        world.client.app.state.functional.access.rows.update_one(
            {"request_id": rid}, {"$set": {"decided_at": datetime.now(UTC) - timedelta(minutes=5)}})
        assert ba.post(ACCESS + "/requests", json={"project_id": project}).status_code == 201


@pytest.mark.explicit_scope
def test_revoking_ends_access_at_once_and_stops_what_the_person_has_running(provider_server):
    with enabled_world(provider_server[0]) as world:
        su, rev = world.user("su"), world.user("rev")
        project = world.ids["PA1"]
        eid = make_environment(world)
        rid = rev.post(ACCESS + "/requests", json={"project_id": project}).json()["request_id"]
        assert su.post(f"{ACCESS}/requests/{rid}/approve").status_code == 200
        agent = world.client.app.state.functional
        running = {"session_id": "FTS-" + "b" * 32, "organization_id": world.org, "project_id": project, "status": "running",
                   "strategy": "autonomous", "environment": {"environment_id": eid, "name": "x", "type": "local"},
                   "requested_by": {"account_id": world.account_id("rev"), "name": "Reviewer"}, "scenarios": [],
                   "requested_at": datetime.now(UTC), "active": True, "summary": "", "finished_at": None, "exploration": None}
        agent.runs.sessions.insert_one(running)
        assert rev.get(f"{BASE}/sessions/{running['session_id']}").status_code == 200
        assert world.user("mem").get(f"{BASE}/sessions/{running['session_id']}").status_code in (403, 404)

        assert rev.post(f"{ACCESS}/requests/{rid}/revoke").status_code == 403  # only the Super User
        revoked = su.post(f"{ACCESS}/requests/{rid}/revoke", json={"reason": "Project paused"})
        assert revoked.status_code == 200 and revoked.json()["stopped_sessions"] == 1
        assert agent.runs.sessions.find_one({"session_id": running["session_id"]})["stop_requested_by"]["account_id"] == world.account_id("su")
        assert rev.get(f"{BASE}/sessions/{running['session_id']}").status_code in (403, 404)
        assert rev.get(BASE + "/sessions").status_code in (403, 404)
        assert rev.post(BASE + "/sessions", json={"strategy": "environment", "environment_id": eid}).status_code in (403, 404)
        titles = [n["title"] for n in rev.get(ACCESS + "/notifications").json()["items"]]
        assert "Access revoked." in titles and "Access granted." in titles
        # A revoked request can be raised again, and a withdrawn one cannot be revoked twice.
        assert su.post(f"{ACCESS}/requests/{rid}/revoke").status_code == 409
        assert rev.post(ACCESS + "/requests", json={"project_id": project}).status_code == 201


@pytest.mark.explicit_scope
def test_a_grant_covers_only_its_project_and_never_skips_the_environments_own_authorization(provider_server):
    with enabled_world(provider_server[0]) as world:
        su, ba = world.user("su"), world.user("ba")
        a, b = make_environment(world, "A shop", "PA1"), make_environment(world, "B shop", "PB1")
        rid = ba.post(ACCESS + "/requests", json={"project_id": world.ids["PA1"]}).json()["request_id"]
        su.post(f"{ACCESS}/requests/{rid}/approve")
        seen = {e["environment_id"]: e for e in ba.get(ACCESS + "/environments").json()["environments"]}
        assert set(seen) == {a} and seen[a]["available"] is False  # not authorized yet: listed, not startable
        assert "credential_ref" not in seen[a]["auth"]
        start = ba.post(BASE + "/sessions", json={"strategy": "environment", "environment_id": a})
        assert start.status_code == 409  # the environment itself is not authorized
        other = ba.post(BASE + "/sessions", json={"strategy": "environment", "environment_id": b})
        assert other.status_code == 404  # another project's environment looks missing
        assert ba.post(ACCESS + "/requests", json={"project_id": world.ids["PB1"]}).status_code in (403, 404)


def test_only_one_of_many_simultaneous_decisions_wins_and_nobody_decides_their_own_request():
    import os
    from uuid import uuid4

    from pymongo import MongoClient
    name = "requirements_studio_test_" + uuid4().hex[:12]
    client = MongoClient(os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017"))
    try:
        store = ar.AccessStore(client[name])
        store.setup()
        project = {"project_id": "P1", "name": "One"}
        me = {"account_id": "ACC-1", "name": "A", "email": "a@x"}
        row = store.request("org", project, me, "Member", "")
        with pytest.raises(ar.Refused):
            store.request("org", project, me, "Member", "")  # one open request per person and project
        boss = {"account_id": "ACC-2", "name": "B"}

        def decide(kind):
            try:
                return store.decide("org", row["request_id"], kind, boss, "")["status"]
            except ar.Refused:
                return None

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(decide, [ar.APPROVED, ar.REJECTED] * 4))
        assert sum(r is not None for r in results) == 1
        with pytest.raises(ar.Refused) as own:
            store.decide("org", row["request_id"], ar.REVOKED, me, "")
        assert own.value.status == 403
    finally:
        assert name.startswith("requirements_studio_test_")
        client.drop_database(name)
        client.close()


def test_the_dry_run_reports_what_would_be_created_and_writes_nothing():
    import os
    from uuid import uuid4

    from pymongo import MongoClient

    from backend import functional_access_plan as plan

    name = "requirements_studio_test_" + uuid4().hex[:12]
    client = MongoClient(os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017"))
    try:
        db = client[name]
        assert plan.plan(db) == [("functional_access_requests", False, 0), ("functional_access_notices", False, 0)]
        assert name not in client.list_database_names(), "looking created nothing"
        ar.AccessStore(db).setup()
        assert [row[1] for row in plan.plan(db)] == [True, True]
    finally:
        assert name.startswith("requirements_studio_test_")
        client.drop_database(name)
        client.close()
