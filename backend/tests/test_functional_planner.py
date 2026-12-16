"""Planning a test from an instruction, and who may plan, run, watch and stop it.

The model is the loopback mock throughout: each test says what it answers. No run here starts a
browser; the runner is replaced by a stand-in where a run is queued.
"""

import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from langsmith import utils as langsmith_utils
from langsmith.run_helpers import get_tracing_context
from pymongo import MongoClient

from backend.app import ai
from backend.app.ai import Provider
from backend.app.budget import Ledger
from backend.functional_testing import planner as planning
from backend.functional_testing import service, storage
from backend.functional_testing.scenarios import SCENARIOS

from .rbac_world import analyze, context, settings
from .test_functional_testing import BASE, enabled_world
from .test_testdesign import approve_requirement

ONBOARD = "Check that a new colleague can register and is only let in after a role is assigned"
PREFERENCES = {"provider": "lmstudio", "models": {}}
MATCH = {"decision": "match", "scenario_ids": ["onboarding"], "explanation": "Onboarding covers it."}
CRITERION = {"ref": "AC-1", "title": "Waiting colleague", "given": "a colleague registered without a role",
             "when": "they sign in", "then": "they are not let in until a role is assigned"}
REQUIREMENTS = [
    {"requirement_id": "REQ-1", "version": 2, "title": "New colleagues wait for a role",
     "template": {"criteria": [CRITERION]}},
    {"requirement_id": "REQ-2", "version": 1, "title": "Export invoices",
     "acceptance_criteria": [{"description": "Invoices download as a spreadsheet.", "origin": "explicit"}]},
]


@pytest.fixture(autouse=True)
def runnable(monkeypatch):
    """These tests are about planning, so they do not depend on a built client or Node."""
    monkeypatch.setattr(planning, "unavailable", lambda scenario: "")


def make_plan(cfg, instruction=ONBOARD, *, permitted=True, requirements=(), before=None):
    async def go():
        provider = Provider(cfg)
        planner = planning.Planner(provider, cfg)
        if before:
            before(provider)
        try:
            result, usage = await planner.plan(
                instruction, permitted=permitted, requirements=list(requirements), preferences=PREFERENCES
            )
            return result, usage
        finally:
            await provider.close()

    return asyncio.run(go())


def reason(result):
    return (result.get("blocked") or {}).get("reason")


# --- the graph ----------------------------------------------------------------------------------


def test_a_matching_instruction_gives_a_plan_to_review(provider_server):
    url, state = provider_server
    state["plan"] = dict(MATCH, criterion_ids=["ONB-AC3"])
    result, usage = make_plan(settings(url), requirements=REQUIREMENTS)
    plan = result["plan"]
    assert "blocked" not in result and plan["scenario"]["scenario_id"] == "onboarding"
    assert plan["scenario"]["version"] == SCENARIOS["onboarding"].version
    assert [s["step_id"] for s in plan["scenario"]["steps"]] == list(SCENARIOS["onboarding"].step_ids)
    assert [c["criterion_id"] for c in plan["criteria"] if c["requested"]] == ["ONB-AC3"]
    assert len(plan["criteria"]) == len(SCENARIOS["onboarding"].criteria)  # the scenario runs whole
    # Related register criteria are ranked for the reader and unrelated ones left out.
    assert [(r["requirement_id"], r["ref"]) for r in plan["reference_criteria"]] == [("REQ-1", "AC-1")]
    assert usage.budget.requests == 1 and len(state["plan_requests"]) == 1
    # Asking for the scenario as a whole singles nothing out.
    state["plan"] = MATCH
    whole, _ = make_plan(settings(url))
    assert not [c for c in whole["plan"]["criteria"] if c["requested"]]
    state["plan_requests"] = state["plan_requests"][:1]
    # The model saw the registered scenarios and the instruction, and no project content.
    sent = json.dumps(state["plan_requests"][0])
    assert ONBOARD in sent and "ONB-AC1" in sent and "REQ-1" not in sent and "Export invoices" not in sent


@pytest.mark.parametrize(
    "answer, expected",
    [
        ({"decision": "unsupported", "unsupported_requests": ["payment refunds"]}, planning.UNSUPPORTED),
        # Part of the request is not covered: the whole plan is blocked, never partly run.
        (dict(MATCH, unsupported_requests=["load testing"]), planning.UNSUPPORTED),
        ({"decision": "ambiguous", "question": "Which part of sign-in?"}, planning.AMBIGUOUS),
    ],
)
def test_unsupported_and_ambiguous_instructions_are_blocked(provider_server, answer, expected):
    url, state = provider_server
    state["plan"] = answer
    result, _ = make_plan(settings(url))
    assert reason(result) == expected and "plan" not in result
    assert result["blocked"]["unsupported"] == answer.get("unsupported_requests", [])
    assert result["blocked"]["question"] == answer.get("question", "")


@pytest.mark.parametrize(
    "wrong",
    [
        {"decision": "match", "scenario_ids": ["delete_everything"]},
        {"decision": "match", "scenario_ids": []},
        dict(MATCH, criterion_ids=["ONB-AC99"]),
    ],
)
def test_an_answer_outside_the_registry_is_asked_again_once_then_blocked(provider_server, wrong):
    url, state = provider_server
    state["plan"] = [wrong, MATCH]
    result, usage = make_plan(settings(url))
    assert result["plan"]["scenario"]["scenario_id"] == "onboarding" and usage.budget.requests == 2
    # The retry says which value was wrong and which ones exist, so the model can correct itself.
    told = state["plan_requests"][1]["previous_answer_problem"]
    assert "ONB-AC10" in told and "onboarding" in told
    for invented in wrong["scenario_ids"] + wrong.get("criterion_ids", []):
        assert invented in told

    state["plan"], state["plan_requests"] = wrong, []
    result, _ = make_plan(settings(url))
    assert reason(result) == planning.INVALID_RESPONSE and len(state["plan_requests"]) == planning.ATTEMPTS


def test_unreadable_model_output_is_retried_a_bounded_number_of_times(provider_server):
    url, state = provider_server
    state["bad"] = 10
    result, usage = make_plan(settings(url))
    assert reason(result) == planning.INVALID_RESPONSE and usage.budget.requests == 2


def test_a_provider_failure_blocks_the_plan_and_says_why(provider_server):
    url, state = provider_server
    state["code"] = 500
    result, usage = make_plan(settings(url))
    assert reason(result) == planning.UNAVAILABLE and result["blocked"]["message"]
    assert 1 <= usage.budget.requests <= 2


def test_the_request_budget_is_enforced(provider_server):
    url, state = provider_server
    state["plan"] = {"decision": "match", "scenario_ids": ["nope"]}
    result, usage = make_plan(settings(url, functional_tests_plan_max_requests=1))
    assert reason(result) == planning.BUDGET and len(state["plan_requests"]) == 1
    assert usage.budget.requests == 1


def test_planning_has_a_deadline(provider_server):
    cfg = settings(provider_server[0])
    cfg.functional_tests_plan_timeout_seconds = 0.2

    def stall(provider):
        async def slow(*args, **kwargs):
            await asyncio.sleep(30)

        provider.template = slow

    started = time.monotonic()
    result, _ = make_plan(cfg, before=stall)
    assert reason(result) == planning.TIMED_OUT and time.monotonic() - started < 10


@pytest.mark.parametrize(
    "instruction, permitted, expected",
    [
        (ONBOARD, False, planning.NOT_PERMITTED),
        ("   ", True, planning.INVALID_INSTRUCTION),
        ("x" * (planning.INSTRUCTION_LIMIT + 1), True, planning.INVALID_INSTRUCTION),
        ("Test onboarding on https://studio.example.com", True, planning.UNSUPPORTED),
    ],
)
def test_requests_refused_by_code_never_reach_the_model(provider_server, instruction, permitted, expected):
    url, state = provider_server
    result, usage = make_plan(settings(url), instruction, permitted=permitted)
    assert reason(result) == expected and not state["plan_requests"] and usage.budget.requests == 0


def test_nothing_runnable_blocks_the_plan(provider_server, monkeypatch):
    monkeypatch.setattr(planning, "unavailable", lambda scenario: "The web client is not built on this server.")
    result, _ = make_plan(settings(provider_server[0]))
    assert reason(result) == planning.NOTHING_AVAILABLE and "not built" in result["blocked"]["message"]


def test_planning_is_never_traced_to_an_outside_service(provider_server, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    langsmith_utils.get_env_var.cache_clear()
    seen = []

    def watch(provider):
        real = provider.template

        async def observed(*args, **kwargs):
            seen.append(get_tracing_context()["enabled"])
            return await real(*args, **kwargs)

        provider.template = observed

    try:
        result, _ = make_plan(settings(provider_server[0]), before=watch)
    finally:
        monkeypatch.delenv("LANGSMITH_TRACING")
        langsmith_utils.get_env_var.cache_clear()
    assert result["plan"] and seen == [False]


# --- the API: scoped access ---------------------------------------------------------------------


@pytest.fixture
def held(monkeypatch):
    """Stands in for the browser run: it waits until released or asked to stop."""
    release = threading.Event()

    def execute(store, run_id, uri, timeout, cancel, **extra):
        if not store.start(run_id, None):
            return
        while not (release.is_set() or cancel.is_set()):
            time.sleep(0.02)
        store.finish(run_id, storage.CANCELLED if cancel.is_set() else storage.BLOCKED, "stand-in run")

    monkeypatch.setattr(service, "execute", execute)
    yield release
    release.set()


def wait_finished(person, run_id):
    deadline = time.monotonic() + 30
    while True:
        run = person.get(f"{BASE}/runs/{run_id}").json()
        if run["status"] in storage.FINISHED:
            return run
        assert time.monotonic() < deadline, run
        time.sleep(0.05)


def results_db(world):
    return MongoClient(world.cfg.mongodb_uri.get_secret_value())[world.cfg.functional_results_database]


@pytest.mark.explicit_scope
def test_a_quality_engineer_works_only_within_their_project(provider_server, held):
    url, state = provider_server
    with enabled_world(url) as world:
        su, qe = world.user("su"), world.user("qe")
        mine, other = world.ids["PA1"], world.ids["PB1"]

        def ask(person, project=None, instruction=ONBOARD):
            body = {"instruction": instruction, **({"project_id": project} if project else {})}
            return person.post(BASE + "/plans", json=body)

        for key in ("ba", "po", "ou", "qcoe", "rev", "mem", "outsider", "ba_b"):
            person = world.user(key)
            assert ask(person, mine).status_code == 403, key
            assert person.get(BASE + "/scenarios").status_code == (200 if key == "rev" else 403), key
        assert ask(qe, other).status_code == 404  # a project the engineer cannot see
        unscoped = ask(qe)
        assert unscoped.status_code == 403 and "Choose the project" in unscoped.json()["detail"]
        assert not state["plan_requests"]  # nobody refused above reached the model
        assert qe.get(BASE + "/scenarios").status_code == 200
        assert qe.get("/api/access/me").json()["features"]["functional_tests"] is True

        made = ask(qe, mine)
        assert made.status_code == 201, made.text
        plan = made.json()
        assert plan["status"] == "ready" and plan["project_id"] == mine
        assert "organization_id" not in plan and "requested_by" not in plan
        assert world.count("llm_requests", {"kind": "functional_test_plan"}) == 1
        assert world.count("audit_logs", {"action": "functional_test.planned", "resource_id": plan["plan_id"]}) == 1
        address = f"{BASE}/plans/{plan['plan_id']}"
        assert su.get(address).status_code == 404 and su.post(address + "/run").status_code == 404

        started = qe.post(address + "/run")
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        assert qe.post(address + "/run").status_code == 409  # a plan runs once
        run = qe.get(f"{BASE}/runs/{run_id}").json()
        assert run["project_id"] == mine and run["plan_id"] == plan["plan_id"] and run["can_stop"]
        assert [s["step_id"] for s in run["planned_steps"]] == list(SCENARIOS["onboarding"].step_ids)

        # Stop: refused without the CSRF token, and to people with no access to the run.
        world.client.cookies.update(qe.cookies)
        assert world.client.post(f"{BASE}/runs/{run_id}/stop").status_code == 403
        assert world.user("ba").post(f"{BASE}/runs/{run_id}/stop").status_code == 403
        assert qe.post(f"{BASE}/runs/{run_id}/stop").status_code == 202
        assert wait_finished(qe, run_id)["status"] == storage.CANCELLED
        assert qe.post(f"{BASE}/runs/{run_id}/stop").status_code == 409
        assert world.count("audit_logs", {"action": "functional_test.stopped", "resource_id": run_id}) == 1

        # An organization-wide run is the Super User's alone; the engineer's run is visible to both.
        unscoped_plan = ask(su).json()["plan_id"]
        wide = su.post(f"{BASE}/plans/{unscoped_plan}/run").json()["run_id"]
        assert qe.get(f"{BASE}/runs/{wide}").status_code == 404
        assert qe.post(f"{BASE}/runs/{wide}/stop").status_code == 404
        assert [r["run_id"] for r in qe.get(BASE + "/runs").json()] == [run_id]
        assert {r["run_id"] for r in su.get(BASE + "/runs").json()} == {run_id, wide}
        assert su.get(BASE + "/runs", params={"project_id": mine}).json()[0]["run_id"] == run_id
        assert qe.get(BASE + "/runs", params={"project_id": other}).status_code == 404
        held.set()


@pytest.mark.explicit_scope
def test_blocked_stale_and_expired_plans_cannot_run(provider_server, held):
    url, state = provider_server
    with enabled_world(url) as world:
        qe, project = world.user("qe"), world.ids["PA1"]

        def plan_for(answer):
            state["plan"] = answer
            made = qe.post(BASE + "/plans", json={"instruction": ONBOARD, "project_id": project})
            assert made.status_code == 201, made.text
            return made.json()

        def run(plan):
            return qe.post(f"{BASE}/plans/{plan['plan_id']}/run")

        blocked = plan_for({"decision": "unsupported", "unsupported_requests": ["refunds"]})
        assert blocked["status"] == "blocked" and blocked["scenario"] is None
        assert blocked["blocked"]["reason"] == planning.UNSUPPORTED
        assert run(blocked).status_code == 409

        stale, expired, ready = plan_for(MATCH), plan_for(MATCH), plan_for(MATCH)
        plans = results_db(world).functional_test_plans
        plans.update_one({"plan_id": stale["plan_id"]}, {"$set": {"scenario.version": "0" * 16}})
        plans.update_one(
            {"plan_id": expired["plan_id"]}, {"$set": {"expires_at": datetime.now(UTC) - timedelta(minutes=1)}}
        )
        assert "changed" in run(stale).json()["detail"]
        assert qe.get(f"{BASE}/plans/{expired['plan_id']}").json()["status"] == "expired"
        assert "expired" in run(expired).json()["detail"]

        # Access withdrawn after planning: the plan no longer runs.
        with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[world.cfg.mongodb_database].memberships.update_many(
                {"account_id": world.account_id("qe")}, {"$set": {"status": "revoked", "current": False}}
            )
        assert run(ready).status_code in (403, 404)
        assert results_db(world).functional_test_runs.count_documents({}) == 0


@pytest.mark.explicit_scope
def test_the_requester_is_checked_again_before_a_run_starts_and_a_waiting_run_can_be_stopped(provider_server, held):
    with enabled_world(provider_server[0]) as world:
        app = world.client.app
        agent, project = app.state.functional, world.ids["PA1"]
        run = {"requested_by": {"account_id": world.account_id("qe")}, "project_id": project}
        portal = world.client.portal
        assert portal.call(agent.authorized, run)
        assert not portal.call(agent.authorized, {**run, "project_id": world.ids["PB1"]})
        assert not portal.call(agent.authorized, {**run, "project_id": None})

        # A run the worker has not taken up is finished at once.
        waiting = agent.runs.create(app.state.store.org_id, "onboarding", run["requested_by"], project)
        who = type("Who", (), {"account_id": "x", "name": "Quinn"})()
        assert portal.call(agent.stop_run, who, waiting["run_id"])
        row = agent.runs.get(waiting["run_id"])
        assert row["status"] == storage.CANCELLED and row["summary"] == "Stopped by Quinn before it started."
        assert not portal.call(agent.stop_run, who, waiting["run_id"])


@pytest.mark.explicit_scope
def test_a_plan_shows_the_projects_approved_criteria_as_reference_only(provider_server):
    url, state = provider_server
    with enabled_world(url) as world:
        _, rows = analyze(world.user("ba"), context(world, "PA1"))
        approve_requirement(world, rows[0])
        state["plan"] = MATCH
        made = world.user("qe").post(
            BASE + "/plans",
            json={"instruction": "Onboarding, then a member renews library books online",
                  "project_id": world.ids["PA1"]},
        )
        assert made.status_code == 201, made.text
        assert [r["requirement_id"] for r in made.json()["reference_criteria"]][:1] == [rows[0]["requirement_id"]]
        assert rows[0]["requirement_id"] not in json.dumps(state["plan_requests"])


# --- usage accounting and spending limits -------------------------------------------------------

# Priced as a paid model would be, though every request goes to the loopback mock. The worst case
# reserved for one request is far larger than what the mock then reports using.
RATE = {"input_cache_hit": 0.1, "input_cache_miss": 0.3, "output": 1.2, "as_of": "2026-12-10"}


@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setattr(ai.spending, "rates", lambda cfg, target, at=None: RATE)


def ledgers(world):
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        return {row["_id"]: row for row in mongo[world.cfg.mongodb_database].spend_ledger.find()}


def records(world):
    return world.find("llm_requests", {"kind": "functional_test_plan"})


def ask_plan(person, project):
    made = person.post(BASE + "/plans", json={"instruction": ONBOARD, "project_id": project})
    assert made.status_code == 201, made.text
    return made.json()


@pytest.mark.explicit_scope
def test_planning_records_tokens_cost_retries_and_failures_against_both_ledgers(provider_server, priced):
    url, state = provider_server
    with enabled_world(url) as world:
        qe, project = world.user("qe"), world.ids["PA1"]
        state["transient"] = 1  # one 503, then an answer
        plan = ask_plan(qe, project)
        assert plan["status"] == "ready"
        used = plan["planner"]
        assert used["requests"] == 2 and used["retries"] == 1 and used["failures"] == {}
        assert used["tokens"] > 0 and used["cost_usd"] > 0
        (row,) = records(world)
        assert row["outcome"] == "succeeded" and row["attempts"] == 2 and row["retries"] == 1
        assert row["cost_usd"] == pytest.approx(used["cost_usd"], abs=1e-6) and row["plan_id"] == plan["plan_id"]
        assert row["project_id"] == project and row["account_id"] == world.account_id("qe")
        books = ledgers(world)
        feature = books[service.PLANNING_LEDGER]
        assert feature["spent_usd"] == pytest.approx(used["cost_usd"], abs=1e-6) and feature["reserved_usd"] == 0
        assert feature["allowance_usd"] == world.cfg.functional_tests_plan_allowance_usd
        spent = qe.get(BASE + "/config").json()["spending"]
        assert spent["planning"]["spent_usd"] == pytest.approx(used["cost_usd"], abs=1e-6)

        state["code"] = 500
        failed = ask_plan(qe, project)
        assert failed["blocked"]["reason"] == planning.UNAVAILABLE
        assert sum(failed["planner"]["failures"].values()) == 1
        assert [r["outcome"] != "succeeded" for r in records(world)] == [False, True]
        assert ledgers(world)[service.PLANNING_LEDGER]["reserved_usd"] == 0


@pytest.mark.explicit_scope
@pytest.mark.parametrize("name", [service.PLANNING_LEDGER, "application"])
def test_no_request_is_sent_once_an_allowance_is_used_up(provider_server, priced, name):
    url, state = provider_server
    with enabled_world(url) as world:
        # The application keeps its ledger only when it has an allowance; here one is given to it.
        if name == "application":
            store = world.client.app.state.store
            provider = world.client.app.state.functional.provider
            provider.ledger = Ledger(store.db, 1.0)
            world.client.portal.call(provider.ledger.open)
        with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[world.cfg.mongodb_database].spend_ledger.update_one({"_id": name}, {"$set": {"spent_usd": 1.0}})
        plan = ask_plan(world.user("qe"), world.ids["PA1"])
        assert plan["status"] == "blocked" and plan["blocked"]["reason"] == planning.BUDGET
        assert not state["plan_requests"] and not state["requests"]
        assert not records(world)  # nothing was sent, so there is nothing to account for


@pytest.mark.explicit_scope
def test_the_cumulative_allowance_stops_the_request_that_would_exceed_it(provider_server, priced):
    url, state = provider_server
    with enabled_world(url) as world:
        qe, project = world.user("qe"), world.ids["PA1"]
        ledger = world.client.app.state.functional.ledger
        first = ask_plan(qe, project)
        assert first["status"] == "ready"
        # Room for what has been spent, but not for the worst case of another request.
        ledger.allowance = first["planner"]["cost_usd"] * 2
        sent = len(state["plan_requests"])
        second = ask_plan(qe, project)
        assert second["blocked"]["reason"] == planning.BUDGET and len(state["plan_requests"]) == sent
        assert "FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD" in second["blocked"]["message"]


@pytest.mark.explicit_scope
def test_one_planning_request_cannot_exceed_its_own_cost_limit(provider_server, priced):
    url, state = provider_server
    with enabled_world(url) as world:
        world.cfg.functional_tests_plan_max_cost_usd = 0.000001
        plan = ask_plan(world.user("qe"), world.ids["PA1"])
        assert plan["blocked"]["reason"] == planning.BUDGET and not state["plan_requests"]


@pytest.mark.explicit_scope
def test_a_request_cancelled_in_flight_is_still_accounted_for(provider_server, priced):
    url, state = provider_server
    with enabled_world(url) as world:
        world.cfg.functional_tests_plan_timeout_seconds = 1
        state["plan_delay"] = 4
        plan = ask_plan(world.user("qe"), world.ids["PA1"])
        assert plan["blocked"]["reason"] == planning.TIMED_OUT
        (row,) = records(world)
        assert row["outcome"] == "cancelled" and row["attempts"] == 1 and row["cost_usd"] > 0
        feature = ledgers(world)[service.PLANNING_LEDGER]
        # What it used is unknown, so it is counted at its worst case and no reservation is left.
        assert feature["reserved_usd"] == 0 and feature["spent_usd"] == pytest.approx(row["cost_usd"], abs=1e-6)
