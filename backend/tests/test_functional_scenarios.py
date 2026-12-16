"""The registered scenarios: each passes on the application as it is and fails when it is broken on
purpose, plus choosing a scenario, evidence retention and tidying after an interrupted run.

Inference is the loopback mock. The browser runs are skipped when the client is not built.
"""

import shutil
import subprocess
from datetime import timedelta

import pytest

from backend.app.config import ROOT
from backend.functional_testing import environment, runner, service, storage
from backend.functional_testing.scenarios import HARNESS, SCENARIOS

from .test_functional_testing import (
    BASE,
    assert_no_credentials,
    browser,
    databases,
    enabled_world,
    fixed_password,
    results,  # noqa: F401  (a fixture)
    wait_for,
)

ADDED = ("portfolio_reassignment", "requirement_revisions", "requirement_decisions", "test_design",
         "role_restrictions")
TESTER = {"account_id": None, "name": "test"}

# One fault per scenario, made by giving or withholding a permission in the throwaway copy, and the
# step that has to notice it.
FAULTS = {
    "portfolio_reassignment": ({"restrict": {"portfolio_owner": ["projects.read"]}}, "owner_reaches_both_projects"),
    "requirement_revisions": ({"restrict": {"business_analyst": ["requirements.rewrite", "requirements.edit"]}},
                              "analyst_edits_requirement"),
    "requirement_decisions": ({"grant": {"business_analyst": ["requirements.approve"]}}, "analyst_cannot_decide"),
    "test_design": ({"grant": {"quality_engineer": ["test_scenarios.approve", "test_cases.approve"]}},
                    "engineer_cannot_approve"),
    "role_restrictions": ({"grant": {"project_member": ["requirements.edit"]}}, "project_member_access"),
}


def forget(run_id):
    shutil.rmtree(runner.EVIDENCE_ROOT / run_id, ignore_errors=True)


def test_every_scenario_is_complete():
    assert set(ADDED) < set(SCENARIOS)
    assert (ROOT / HARNESS).is_file()
    for scenario in SCENARIOS.values():
        assert (ROOT / scenario.script).is_file(), scenario.scenario_id
        script = (ROOT / scenario.script).read_text(encoding="utf-8")
        for step in scenario.steps:  # the role scenario builds its step names from the role
            assert step.step_id in script or step.step_id.endswith("_access"), step.step_id
        ids = [c.criterion_id for c in scenario.criteria]
        assert len(ids) == len(set(ids))
        for criterion in scenario.criteria:
            assert criterion.steps or criterion.checks, criterion.criterion_id
            assert set(criterion.steps) <= set(scenario.step_ids), criterion.criterion_id
    assert len(SCENARIOS["role_restrictions"].people) + 1 == 8  # with the Super User


@browser
@pytest.mark.parametrize("name", ADDED)
def test_an_added_scenario_passes_with_every_criterion_verified(results, monkeypatch, name):  # noqa: F811
    password = fixed_password(monkeypatch)
    store, uri = results
    scenario = SCENARIOS[name]
    run = store.create("org", name, TESTER)
    final = runner.execute(store, run["run_id"], uri, 300)
    try:
        assert final["status"] == storage.PASSED, final["summary"]
        assert [s["step_id"] for s in store.steps_of(run["run_id"])] == list(scenario.step_ids)
        assert {c["verdict"] for c in final["criteria"]} == {"passed"}, final["criteria"]
        assert final["checks"] and all(c["passed"] for c in final["checks"])
        assert any(row["name"].endswith(".png") for row in final["evidence"])
        assert final["target_database"] not in databases(uri)
        assert_no_credentials(run["run_id"], password)
    finally:
        forget(run["run_id"])


@browser
@pytest.mark.parametrize("name", ADDED)
def test_an_added_scenario_fails_with_evidence_when_the_application_is_wrong(results, monkeypatch, name):  # noqa: F811
    password = fixed_password(monkeypatch)
    store, uri = results
    options, noticed_at = FAULTS[name]
    run = store.create("org", name, TESTER)
    final = runner.execute(store, run["run_id"], uri, 300, options=options)
    try:
        assert final["status"] == storage.FAILED, final["summary"]
        steps = {s["step_id"]: s for s in store.steps_of(run["run_id"])}
        assert steps[noticed_at]["status"] == "failed" and steps[noticed_at]["error"]
        assert list(steps)[-1] == noticed_at  # nothing runs past a failed step
        names = {row["name"] for row in final["evidence"]}
        assert any(f"failure-{noticed_at}" in n for n in names), names
        assert any(n.startswith("trace-") for n in names) and "summary.json" in names
        assert "failed" in {c["verdict"] for c in final["criteria"]}
        assert final["target_database"] not in databases(uri)
        assert_no_credentials(run["run_id"], password)
    finally:
        forget(run["run_id"])


@browser
def test_the_browser_script_ends_when_the_runner_goes_away(tmp_path):
    """Standard input closing is all an orphaned script learns about a runner that died."""
    env = environment.child_environment({"STUDIO_TEST_PASSWORD": "x", "STUDIO_TEST_EVIDENCE": str(tmp_path)})
    script = ROOT / SCENARIOS["onboarding"].script
    process = environment.spawn([shutil.which("node"), str(script), "http://127.0.0.1:9"], env, subprocess.DEVNULL)
    try:
        process.stdin.close()
        assert process.wait(60) == 3
    finally:
        environment.kill_tree(process)


@pytest.mark.explicit_scope
def test_a_chosen_scenario_is_planned_without_a_model(provider_server):
    with enabled_world(provider_server[0]) as world:
        qe = world.user("qe")
        project = world.ids["PA1"]
        for scenario_id in ADDED:
            made = qe.post(BASE + "/plans", json={"scenario_id": scenario_id, "project_id": project})
            assert made.status_code == 201, made.text
            plan = made.json()
            assert plan["status"] == "ready" and plan["scenario"]["scenario_id"] == scenario_id, plan["blocked"]
            assert plan["planner"]["requests"] == 0 and plan["planner"]["model"] is None
            assert [c["criterion_id"] for c in plan["criteria"]] == [
                c.criterion_id for c in SCENARIOS[scenario_id].criteria
            ]
        assert provider_server[1]["plan_requests"] == []
        for body in (
            {"scenario_id": "delete_everything"},
            {"scenario_id": "onboarding", "instruction": "and also drop the database"},
            {"scenario_id": "onboarding", "expected_behaviour": "anything"},
            {},
        ):
            refused = qe.post(BASE + "/plans", json={**body, "project_id": project})
            assert refused.status_code == 422, (body, refused.text)
        ba = world.user("ba").post(BASE + "/plans", json={"scenario_id": "onboarding", "project_id": project})
        assert ba.status_code == 403


@browser
@pytest.mark.explicit_scope
def test_a_chosen_scenario_runs_through_the_api_after_confirmation(provider_server):
    with enabled_world(provider_server[0]) as world:
        qe = world.user("qe")
        made = qe.post(BASE + "/plans", json={"scenario_id": "requirement_decisions", "project_id": world.ids["PA1"]})
        assert made.status_code == 201, made.text
        assert qe.get(BASE + "/runs").json() == []  # planning runs nothing
        started = qe.post(f"{BASE}/plans/{made.json()['plan_id']}/run")
        assert started.status_code == 202, started.text
        run = wait_for(qe, started.json()["run_id"])
        try:
            assert run["status"] == storage.PASSED, run["summary"]
            assert provider_server[1]["requests"] == 0  # the test copy has its own mock
        finally:
            forget(run["run_id"])


def finished(store, organization, files=("01-screen.png", "summary.json")):
    run = store.create(organization, "onboarding", TESTER)
    folder = runner.EVIDENCE_ROOT / run["run_id"]
    folder.mkdir(parents=True)
    for name in files:
        (folder / name).write_bytes(b"kept")
    store.finish(run["run_id"], storage.PASSED, "done", runner.evidence_manifest(folder))
    return run["run_id"], folder


def test_evidence_is_removed_by_age_and_by_count_and_the_record_stays(results):  # noqa: F811
    store, _ = results
    organization = "org-" + environment.uuid4().hex
    made = [finished(store, organization) for _ in range(4)]
    (old, old_folder), *recent = made
    store.runs.update_one({"run_id": old}, {"$set": {"finished_at": storage.now() - timedelta(days=40)}})
    other, other_folder = finished(store, "another-owner")
    try:
        assert runner.purge_evidence(store, organization, days=30, keep=10) == [old]
        assert not old_folder.exists() and all(folder.exists() for _, folder in recent)
        row = store.get(old)
        assert row["status"] == storage.PASSED and row["evidence"] == [] and row["evidence_removed_at"]
        # Only the newest two keep their files.
        assert runner.purge_evidence(store, organization, days=30, keep=2) == [recent[0][0]]
        assert runner.purge_evidence(store, organization, days=30, keep=2) == []
        assert other_folder.exists() and store.get(other)["evidence"]
    finally:
        for run_id, _ in [*made, (other, other_folder)]:
            forget(run_id)


def test_recovery_after_an_interruption_keeps_screenshots_and_drops_secrets(results):  # noqa: F811
    store, uri = results
    organization = "org-" + environment.uuid4().hex
    run = store.create(organization, "onboarding", TESTER)
    database = environment.target_name()
    store.start(run["run_id"], database)
    folder = runner.EVIDENCE_ROOT / run["run_id"]
    (folder / runner.RAW).mkdir(parents=True)
    (folder / runner.RAW / "trace-super_user.zip").write_bytes(b"password")
    for name in ("application.log", "browser.log", "01-screen.png"):
        (folder / name).write_bytes(b"password")
    try:
        service.recover(store, uri, organization)
        row = store.get(run["run_id"])
        assert row["status"] == storage.BLOCKED and "stopped before it finished" in row["summary"]
        assert [e["name"] for e in row["evidence"]] == ["01-screen.png"]
        assert sorted(p.name for p in folder.iterdir()) == ["01-screen.png"]
        assert database not in databases(uri)
        assert store.create(organization, "onboarding", TESTER)  # the slot is free again
    finally:
        forget(run["run_id"])
