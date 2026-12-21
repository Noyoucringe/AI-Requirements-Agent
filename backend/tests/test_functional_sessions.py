"""Testing sessions: one action that runs every scenario, with its records, findings and report.

The browser runs are replaced by a stand-in that records what a run would, judged by the same code, so
these cover ordering, permissions, stopping, recovery and reporting exactly and quickly.
test_functional_session_browser.py runs a real session.
"""

import shutil
import time

import pytest
from pymongo import MongoClient

from backend.app.rbac import permissions as p
from backend.functional_testing import (
    coverage,
    diagnostics,
    environment,
    reports,
    router,
    runner,
    service,
    storage,
)
from backend.functional_testing.scenarios import SCENARIOS, SEVERITY, check, verdicts

from .test_functional_reports import pdf_text
from .test_functional_testing import BASE, enabled_world, results  # noqa: F401 (fixture)

ORDER = list(SCENARIOS)
ERROR = ("expect(locator).toBeVisible() failed\n\nLocator: getByRole('alert')\nExpected: visible\n"
         "Received: hidden\nCall log:\n  - waiting for getByRole('alert')")
ALLOWED = {"fail": "analyst_cannot_decide", "events": [
    {"kind": "network", "step_id": "analyst_cannot_decide", "actor": "business_analyst", "method": "POST",
     "path": "/api/requirements/REQ-000001/decision", "status": 200, "duration_ms": 12},
]}
BROKEN = {"fail": "engineer_writes_scenario", "events": [
    {"kind": "network", "step_id": "engineer_writes_scenario", "actor": "quality_engineer", "method": "POST",
     "path": "/api/test-design/scenarios", "status": 500, "detail": "Injected test fault.", "duration_ms": 8},
]}


def stand_in(monkeypatch, outcomes=None, during=None):
    """Replace the browser run. ``outcomes`` says per scenario what to record: nothing for a pass,
    ``hold`` to wait until stopped, ``fail`` a step (with ``events``) or a ``bad_check``."""
    outcomes, ran = outcomes or {}, []

    def execute(store, run_id, uri, timeout, cancel, **extra):
        run = store.get(run_id)
        scenario = SCENARIOS[run["scenario"]]
        ran.append(scenario.scenario_id)
        outcome = outcomes.get(scenario.scenario_id, {})
        if not store.start(run_id, environment.target_name()):
            return store.get(run_id)
        store.describe_run(run_id, scenario_snapshot=scenario.snapshot())
        if during:
            during(scenario.scenario_id)
        if outcome.get("hold"):
            cancel.wait(60)
            by = (store.get(run_id).get("stop_requested_by") or {}).get("name")
            store.finish(run_id, storage.CANCELLED if by else storage.BLOCKED,
                         f"Stopped by {by} before it finished." if by
                         else "The application stopped before this run finished.")
            return store.get(run_id)
        steps = []
        for number, step in enumerate(scenario.steps, 1):
            failed = step.step_id == outcome.get("fail")
            row = {"seq": number, "step_id": step.step_id, "title": step.title, "actor": step.actor,
                   "status": "failed" if failed else "passed", "duration_ms": 10, "observations": [],
                   "screenshots": [], **({"error": ERROR} if failed else {})}
            steps.append(row)
            store.add_step(run_id, row)
            if failed:
                break
        for number, event in enumerate(outcome.get("events", ()), 1):
            kind, why = diagnostics.classify(event, scenario)
            store.add_diagnostic(run_id, number, {**event, "class": kind, "why": why})
        checks = [] if outcome.get("fail") else [
            check(name, name != outcome.get("bad_check"), "nothing")
            for name in dict.fromkeys(n for c in scenario.criteria for n in c.checks)
        ]
        status, summary = runner.judge(scenario, steps, {"status": "passed"}, checks)
        store.finish(run_id, status, summary, [], checks, verdicts(scenario, steps, checks))
        reports.write_both(store, run_id)
        return store.get(run_id)

    monkeypatch.setattr(service, "execute", execute)
    return ran


def wait_for_session(person, session_id, until=lambda view: view["finished"], seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        answer = person.get(f"{BASE}/sessions/{session_id}")
        assert answer.status_code == 200, answer.text
        if until(answer.json()):
            return answer.json()
        time.sleep(0.2)
    raise AssertionError("The testing session did not get there in time.")


def start(person, **body):
    answer = person.post(f"{BASE}/sessions", json=body or {"mode": "headless"})
    assert answer.status_code == 202, answer.text
    return answer.json()["session_id"]


def forget(store, *session_ids):
    for session_id in session_ids:
        for run in store.session_runs(session_id):
            shutil.rmtree(runner.EVIDENCE_ROOT / run["run_id"], ignore_errors=True)
            for path in reports.REPORT_ROOT.glob(f"{run['run_id']}-*"):
                path.unlink(missing_ok=True)
        for path in reports.REPORT_ROOT.glob(f"{session_id}-*"):
            path.unlink(missing_ok=True)


@pytest.mark.explicit_scope
def test_one_action_runs_every_scenario_and_reports_what_failed(provider_server, monkeypatch):
    url, state = provider_server
    ran = stand_in(monkeypatch, {"requirement_decisions": ALLOWED, "test_design": BROKEN})
    with enabled_world(url) as world:
        su = world.user("su")
        assert su.get("/api/access/me").json()["features"]["functional_tests"] is True
        ready = su.get(f"{BASE}/sessions").json()
        assert [s["scenario_id"] for s in ready["scenarios"]] == ORDER and ready["sessions"] == []
        assert ready["investigate"] is False
        session_id = start(su)
        view = wait_for_session(su, session_id)
        store = world.client.app.state.functional.runs
        try:
            assert ran == ORDER, "every scenario once, in order"
            assert view["status"] == storage.FAILED, view["summary"]
            assert view["summary"] == "4 passed, 2 failed, 0 blocked of 6 scenarios."
            assert view["totals"]["passed"] == 4 and view["totals"]["failed"] == 2 and view["totals"]["running"] == 0
            assert [s["status"] for s in view["scenarios"]] == [
                "passed", "passed", "passed", "failed", "failed", "passed"]
            assert {r["session_id"] for r in store.session_runs(session_id)} == {session_id}
            assert {r["mode"] for r in store.session_runs(session_id)} == {"headless"}

            first, second = view["bugs"]
            assert (first["bug_id"], first["severity"], first["scenario_id"]) == (
                "BUG-1", "critical", "requirement_decisions")
            assert first["title"].startswith("A request that must be refused was allowed: POST /api/requirements/")
            assert first["expected"] == "A person without decision authority cannot approve or reject."
            assert first["actual"].startswith(
                "The application accepted POST /api/requirements/REQ-000001/decision (answered 200) instead of")
            assert "Expected: visible" in first["actual"] and "Received: hidden" in first["actual"]
            assert "Call log" not in first["actual"]
            assert first["errors"] == [
                "D1: POST /api/requirements/REQ-000001/decision answered 200"]
            assert first["cause"].startswith("The application allowed POST") and first["criteria"] == ["DEC-AC1"]
            assert "403" in first["recommendation"]
            title = SCENARIOS["requirement_decisions"].steps[0].title
            assert first["reproduce"] == [
                f"1. {title} (as Business Analyst)",
                "Requests sent in step 1: POST /api/requirements/REQ-000001/decision answered 200.",
                "To replay: frontend/tests/functional/decisions.mjs, step analyst_cannot_decide."]
            assert view["scenarios"][3]["summary"] == f"Failed at the step: {title}."
            assert (second["severity"], second["title"]) == (
                "high", "Server error 500 on POST /api/test-design/scenarios")
            assert second["errors"][0].endswith("answered 500: Injected test fault.")
            assert second["cause"].startswith("The server failed") and second["cause_evidence"] == ["D1"]
            assert second["model_causes"] == []
            # A scenario that failed early did not exercise what comes after the failure.
            covered = {row["feature"]: row["coverage"] for row in view["coverage"]}
            assert covered["Approval and rejection of requirements"] == "partly_exercised"
            assert covered["Coverage and traceability"] == "not_exercised"
            assert covered["Role-based access control"] == "exercised"
            assert not state["investigations"] and not state["plan_requests"], "no model call without being asked"

            answer = su.get(f"{BASE}/sessions/{session_id}/report.pdf")
            assert answer.status_code == 200 and answer.headers["content-type"] == "application/pdf"
            assert answer.headers["cache-control"] == "no-store"
            text = pdf_text(answer.content)
            for part in ("Functional testing session report", "A. Executive summary", "B. Tested features",
                         "C. Detected bugs", "BUG-1", "Critical", "Steps to reproduce", "D. Network and console",
                         "Injected test fault", "E. Screenshots and evidence", "F. Suspected root causes",
                         "Recommended fix", "G. Untested functionality", "Never covered by these tests",
                         "Real model inference", "Projects, features and releases", "No model was asked"):
                assert part in text, part
            assert all(scenario.title in text for scenario in SCENARIOS.values())

            [listed] = su.get(f"{BASE}/sessions").json()["sessions"]
            assert (listed["session_id"], listed["status"], listed["requested_by"]) == (session_id, "failed", "SU")
            actions = [row["action"] for row in world.find("audit_logs", {"resource_id": session_id})]
            assert sorted(actions) == ["functional_test.report_downloaded", "functional_test.session_requested"]
            # Each run of the session is an ordinary run, with its own page and report.
            run_id = view["scenarios"][3]["run_id"]
            assert su.get(f"{BASE}/runs/{run_id}").json()["session_id"] == session_id
            assert su.get(f"{BASE}/runs/{run_id}/report.pdf").status_code == 200
        finally:
            forget(store, session_id)


@pytest.mark.explicit_scope
def test_only_the_organization_super_user_may_use_it(provider_server, monkeypatch):
    stand_in(monkeypatch)
    holders = [role.role_id for role in p.ROLES.values()
               if "functional_tests.run_all" in frozenset().union(*role.presets.values())]
    assert holders == [p.SUPER_USER] and "functional_tests.run_all" in p.ADMIN_PERMISSIONS
    with enabled_world(provider_server[0]) as world:
        su = world.user("su")
        session_id = start(su)
        store = world.client.app.state.functional.runs
        try:
            wait_for_session(su, session_id)
            addresses = (("get", "/sessions"), ("get", f"/sessions/{session_id}"),
                         ("get", f"/sessions/{session_id}/report.pdf"), ("post", "/sessions"),
                         ("post", f"/sessions/{session_id}/stop"))
            for key in ("ou", "po", "qcoe", "ba", "qe", "rev", "mem", "outsider", "newbie"):
                person = world.user(key)
                for method, address in addresses:
                    answer = getattr(person, method)(BASE + address)
                    if (method, address) == ("get", "/sessions") and answer.status_code == 200:
                        # Someone who may test their own project sees their own sessions only, never this one.
                        assert answer.json()["sessions"] == [] and key == "qe", (key, answer.json())
                        continue
                    # 404: the session exists but is not theirs, which looks the same as a missing one.
                    assert answer.status_code in (403, 404), (key, method, address, answer.status_code)
                    if (method, address) == ("post", "/sessions"):
                        assert answer.status_code == 403
            world.client.cookies.clear()
            for method, address in addresses:
                assert world.client.request(method.upper(), BASE + address).status_code == 401, address
            world.client.cookies.update(su.cookies)
            assert world.client.post(f"{BASE}/sessions", json={}).status_code == 403  # no CSRF token
            assert su.post(f"{BASE}/sessions", json={"scenarios": ["onboarding"]}).status_code == 422
            assert su.get(f"{BASE}/sessions/FTS-{'0' * 32}").status_code == 404
            assert su.get(f"{BASE}/sessions/not-a-session").status_code == 422
            assert su.post(f"{BASE}/sessions/{session_id}/stop").status_code == 409  # already finished
            assert len(su.get(f"{BASE}/sessions").json()["sessions"]) == 1, "nobody else started one"
        finally:
            forget(store, session_id)


@pytest.mark.explicit_scope
def test_nothing_else_runs_during_a_session_and_stopping_stops_all_of_it(provider_server, monkeypatch):
    outcomes = {"portfolio_reassignment": {"hold": True}}
    ran = stand_in(monkeypatch, outcomes)
    with enabled_world(provider_server[0]) as world:
        su, qe = world.user("su"), world.user("qe")
        session_id = start(su)
        store = world.client.app.state.functional.runs
        try:
            view = wait_for_session(
                su, session_id, lambda v: v["scenarios"][1]["status"] == "running" and v["current_run_id"])
            assert view["totals"]["passed"] == 1 and view["totals"]["pending"] == 4
            again = su.post(f"{BASE}/sessions", json={})
            assert again.status_code == 409 and "session is already in progress" in again.json()["detail"]
            plan = qe.post(f"{BASE}/plans", json={"scenario_id": "onboarding", "project_id": world.ids["PA1"]})
            refused = qe.post(f"{BASE}/plans/{plan.json()['plan_id']}/run", json={"mode": "headless"})
            assert refused.status_code == 409 and "testing session" in refused.json()["detail"]
            # Stopping the run in progress stops the session: nothing after it is started.
            assert su.post(f"{BASE}/runs/{view['current_run_id']}/stop").status_code == 202
            view = wait_for_session(su, session_id)
            assert view["status"] == storage.CANCELLED and view["stop_requested_by"] == "SU"
            assert view["summary"] == "Stopped by SU: 1 passed, 0 failed, 0 blocked, 5 not completed of 6 scenarios."
            assert [s["status"] for s in view["scenarios"]] == ["passed", "cancelled", *["not_run"] * 4]
            assert ran == ORDER[:2] and view["bugs"] == []
            assert su.post(f"{BASE}/sessions/{session_id}/stop").status_code == 409
            text = pdf_text(su.get(f"{BASE}/sessions/{session_id}/report.pdf").content)
            assert "Scenarios that did not finish" in text and "not run" in text
            # The slot is free again. That run is held, so it is still going when a session is asked for.
            outcomes["onboarding"] = {"hold": True}
            allowed = qe.post(f"{BASE}/plans/{plan.json()['plan_id']}/run", json={"mode": "headless"})
            assert allowed.status_code == 202, allowed.text
            busy = su.post(f"{BASE}/sessions", json={})
            assert busy.status_code == 409 and "run is already in progress" in busy.json()["detail"]
            assert qe.post(f"{BASE}/runs/{allowed.json()['run_id']}/stop").status_code == 202
        finally:
            forget(store, session_id)


@pytest.mark.explicit_scope
def test_access_is_checked_again_before_every_scenario(provider_server, monkeypatch):
    with enabled_world(provider_server[0]) as world:
        uri, database = world.cfg.mongodb_uri.get_secret_value(), world.cfg.mongodb_database
        su = world.user("su")
        account_id = world.account_id("su")

        def withdraw(scenario_id):
            with MongoClient(uri) as mongo:
                mongo[database].memberships.update_many(
                    {"account_id": account_id, "role_id": p.SUPER_USER}, {"$set": {"current": False}})

        ran = stand_in(monkeypatch, during=withdraw)
        session_id = start(su)
        store = world.client.app.state.functional.runs
        try:
            deadline = time.monotonic() + 60
            while (session := store.get_session(session_id))["status"] not in storage.FINISHED:
                assert time.monotonic() < deadline
                time.sleep(0.2)
            assert session["status"] == storage.BLOCKED
            assert session["summary"].startswith("Access was withdrawn while the tests were running.")
            assert [e["status"] for e in session["scenarios"]] == ["passed", *["not_run"] * 5]
            assert ran == ORDER[:1]
            assert su.get(f"{BASE}/sessions/{session_id}").status_code == 403
        finally:
            forget(store, session_id)


@pytest.mark.explicit_scope
def test_shutting_down_closes_the_session_with_what_it_had(provider_server, monkeypatch):
    ran = stand_in(monkeypatch, {"portfolio_reassignment": {"hold": True}})
    with enabled_world(provider_server[0]) as world:
        su = world.user("su")
        session_id = start(su)
        agent = world.client.app.state.functional
        wait_for_session(su, session_id, lambda v: v["scenarios"][1]["status"] == "running")
        world.client.portal.call(agent.stop)
        store = storage.RunStore(agent.uri, world.cfg.functional_results_database)
        try:
            session = store.get_session(session_id)
            assert session["status"] == storage.BLOCKED
            assert session["summary"].startswith("The application stopped before the tests finished.")
            assert [e["status"] for e in session["scenarios"]] == ["passed", "blocked", *["not_run"] * 4]
            assert ran == ORDER[:2]
        finally:
            forget(store, session_id)
            store.close()


def test_a_session_left_open_by_a_stopped_process_is_closed_at_start_up(results):  # noqa: F811
    store, uri = results
    who = {"account_id": None, "name": "test"}
    titles = [(s.scenario_id, s.title) for s in SCENARIOS.values()]
    session = store.create_session("org", titles, who, "headless")
    with pytest.raises(storage.Busy):
        store.create_session("org", titles, who)
    with pytest.raises(storage.Busy):
        store.create("org", "onboarding", who)  # a run outside the session
    store.start_session(session["session_id"])
    run = store.create("org", "onboarding", who, session_id=session["session_id"])
    store.start(run["run_id"], environment.target_name())
    try:
        service.recover(store, uri, "org")
        closed = store.get_session(session["session_id"])
        assert closed["status"] == storage.BLOCKED and "stopped before they finished" in closed["summary"]
        assert [e["status"] for e in closed["scenarios"]] == ["blocked", *["not_run"] * 5]
        assert closed["scenarios"][0]["run_id"] == run["run_id"]
        assert list(reports.REPORT_ROOT.glob(f"{session['session_id']}-full-*.pdf"))
        another = store.create_session("org", titles, who)
        assert store.request_session_stop(another["session_id"], who)
        assert store.finish_session(another["session_id"], storage.CANCELLED, "x", only=(storage.QUEUED,))
        assert {e["status"] for e in store.get_session(another["session_id"])["scenarios"]} == {"not_run"}
        assert not store.request_session_stop(another["session_id"], who)
    finally:
        forget(store, session["session_id"])


@pytest.mark.explicit_scope
def test_the_model_is_asked_about_failures_only_when_configured(provider_server, monkeypatch):
    url, state = provider_server
    stand_in(monkeypatch, {"requirement_decisions": ALLOWED, "test_design": BROKEN})
    with enabled_world(url, functional_tests_auto_investigate=True) as world:
        su = world.user("su")
        assert su.get(f"{BASE}/sessions").json()["investigate"] is True
        session_id = start(su)
        store = world.client.app.state.functional.runs
        try:
            view = wait_for_session(su, session_id)
            assert len(state["investigations"]) == 2, "one request per failed scenario"
            assert all(bug["model_causes"] and "unverified" in bug["model_causes"][0] for bug in view["bugs"])
            assert view["status"] == storage.FAILED, "a suggestion changes no verdict"
            text = pdf_text(su.get(f"{BASE}/sessions/{session_id}/report.pdf").content)
            assert "Model: " in text and "A model was asked about 2 failed scenarios" in text
            recorded = world.find("llm_requests", {"kind": service.ANALYSIS_KIND})
            assert len(recorded) == 2 and {row["account_id"] for row in recorded} == {world.account_id("su")}
        finally:
            forget(store, session_id)


@pytest.mark.explicit_scope
def test_a_stop_does_not_wait_for_a_model_to_answer(provider_server, monkeypatch):
    import asyncio

    stand_in(monkeypatch, {"onboarding": {"fail": "super_user_signs_in"}})
    asked = []

    async def slow(self, who, run):
        asked.append(run["run_id"])
        await asyncio.sleep(60)

    monkeypatch.setattr(service.FunctionalTests, "investigate", slow)
    with enabled_world(provider_server[0], functional_tests_auto_investigate=True) as world:
        su = world.user("su")
        session_id = start(su)
        store = world.client.app.state.functional.runs
        try:
            deadline = time.monotonic() + 30
            while not asked:
                assert time.monotonic() < deadline
                time.sleep(0.1)
            started = time.monotonic()
            assert su.post(f"{BASE}/sessions/{session_id}/stop").status_code == 202
            view = wait_for_session(su, session_id, seconds=20)
            assert time.monotonic() - started < 15
            assert view["status"] == storage.CANCELLED
            assert [s["status"] for s in view["scenarios"]] == ["failed", *["not_run"] * 5]
        finally:
            forget(store, session_id)


def test_stopping_a_run_of_a_session_needs_the_session_permission():
    class Caller:
        def __init__(self, *held):
            self.held = held

        def allows(self, permission, scope):
            return permission in self.held

    assert router.may_stop(Caller("functional_tests.run"), {}, None)
    assert not router.may_stop(Caller("functional_tests.run"), {"session_id": "FTS-1"}, None)
    assert router.may_stop(Caller("functional_tests.run_all"), {"session_id": "FTS-1"}, None)


def test_every_scenario_is_in_the_coverage_catalogue_and_severities_name_real_criteria():
    listed = {scenario for _, scenarios, _, _ in coverage.FEATURES for scenario in scenarios}
    assert listed == set(SCENARIOS)
    criteria = {c.criterion_id: c.text for s in SCENARIOS.values() for c in s.criteria}
    assert set(SEVERITY) <= set(criteria), set(SEVERITY) - set(criteria)
    for feature, scenarios, named, _ in coverage.FEATURES:
        own = {c.criterion_id for s in scenarios for c in SCENARIOS[s].criteria}
        assert set(named) <= own and bool(named) == bool(scenarios), feature
    # Every criterion shows some feature, except the ones about cost.
    unnamed = set(criteria) - {c for _, _, named, _ in coverage.FEATURES for c in named}
    assert all("calls no model" in criteria[c] for c in unnamed), unnamed
    nothing = coverage.rows({})
    assert {row["coverage"] for row in nothing} == {"no_scenario", "not_exercised"}
