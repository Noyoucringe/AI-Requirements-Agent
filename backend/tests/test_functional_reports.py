"""The PDF execution report: what it says, who may have it, and how long it is kept.

Inference is the loopback mock. Outcomes no run can be asked for (blocked, a message carrying a
credential) are written directly as records, as fixtures.
"""

import io
import os
import shutil
import time

import pytest
from pypdf import PdfReader

from backend.functional_testing import environment, reports, runner, service, storage
from backend.functional_testing.scenarios import SCENARIOS

from .test_functional_testing import (
    BASE,
    browser,
    enabled_world,
    fixed_password,
    results,  # noqa: F401  (a fixture)
    wait_for,
)

TESTER = {"account_id": None, "name": "Test Person"}


def forget(run_id):
    shutil.rmtree(runner.EVIDENCE_ROOT / run_id, ignore_errors=True)
    for path in reports.REPORT_ROOT.glob(f"{run_id}-*"):
        path.unlink(missing_ok=True)


def pdf_text(data):
    """The report's text with line breaks removed, so wrapped sentences can be searched."""
    reader = PdfReader(io.BytesIO(data))
    return " ".join(" ".join(page.extract_text() for page in reader.pages).split())


def pictures(data):
    return sum(len(page.images) for page in PdfReader(io.BytesIO(data)).pages)


@browser
@pytest.mark.explicit_scope
def test_each_role_downloads_only_what_it_may_see(provider_server, monkeypatch):
    password = fixed_password(monkeypatch)
    with enabled_world(provider_server[0]) as world:
        qe, project = world.user("qe"), world.ids["PA1"]
        made = qe.post(BASE + "/plans", json={"scenario_id": "test_design", "project_id": project}).json()
        started = qe.post(f"{BASE}/plans/{made['plan_id']}/run", json={"mode": "headless"})
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        try:
            run = wait_for(qe, run_id)
            assert run["status"] == storage.PASSED, run["summary"]

            # The report, as each role may have it.
            report = qe.get(f"{BASE}/runs/{run_id}/report.pdf")
            assert report.status_code == 200 and report.headers["content-type"] == "application/pdf"
            assert f'filename="functional-test-report-{run_id}.pdf"' in report.headers["content-disposition"]
            text = pdf_text(report.content)
            assert run_id in text and "Project A1" in text and "Evidence" in text and password not in text
            assert pictures(report.content) > 2  # the logo and screenshots
            assert world.user("rev").get(f"{BASE}/runs/{run_id}/report.pdf").status_code == 200
            leader = world.user("qcoe").get(f"{BASE}/runs/{run_id}/report.pdf")
            assert leader.status_code == 200
            summary = pdf_text(leader.content)
            assert "summary for reporting, without evidence" in summary and ".png" not in summary
            assert "trace-" not in summary and "Requested by" not in summary and pictures(leader.content) <= 1
            assert world.user("qcoe").get(f"{BASE}/runs/{run_id}/live").status_code == 403
            for name in ("ba", "mem"):
                assert world.user(name).get(f"{BASE}/runs/{run_id}/report.pdf").status_code == 403, name
        finally:
            forget(run_id)


@pytest.mark.explicit_scope
def test_a_report_is_only_for_those_with_access_to_that_project(provider_server):
    with enabled_world(provider_server[0]) as world:
        qe, project = world.user("qe"), world.ids["PB1"]
        store = storage.RunStore(world.cfg.mongodb_uri.get_secret_value(), world.cfg.functional_results_database)
        try:
            organization = world.client.app.state.store.org_id
            run = store.create(organization, "onboarding", TESTER, project)
            run_id = run["run_id"]
            assert world.user("su").get(f"{BASE}/runs/{run_id}/report.pdf").status_code == 409  # unfinished
            store.finish(run_id, storage.CANCELLED, "Stopped before it started.")
            assert world.user("su").get(f"{BASE}/runs/{run_id}/report.pdf").status_code == 200
            # Quinn's role is on another project: the run does not exist for them, whatever they ask.
            for path in ("report.pdf", "live", "live/frame"):
                assert qe.get(f"{BASE}/runs/{run_id}/{path}").status_code == 404, path
            for bad in ("FTR-" + "0" * 32, "..%2F..%2Fsecret", "FTR-1"):
                assert world.user("su").get(f"{BASE}/runs/{bad}/report.pdf").status_code in {404, 422}, bad
        finally:
            store.close()
            forget(run_id)


def fixture_run(store, status, steps=(), **extra):
    """A finished run written directly, for outcomes and contents a test needs to control."""
    run = store.create("org", "requirement_decisions", TESTER)
    store.describe_run(run["run_id"], scenario_snapshot=SCENARIOS["requirement_decisions"].snapshot(), **extra)
    for step in steps:
        store.add_step(run["run_id"], step)
    store.finish(
        run["run_id"], status, extra.get("summary", "Fixture."),
        evidence=[{"name": "01-gone.png", "sha256": "0", "bytes": 1}],
    )
    return run["run_id"]


@pytest.mark.parametrize("status", storage.FINISHED)
def test_every_outcome_has_a_report_with_counts_from_the_record(results, status):  # noqa: F811
    store, _ = results
    ids = list(SCENARIOS["requirement_decisions"].step_ids)
    steps = [] if status in (storage.BLOCKED, storage.CANCELLED) else [
        {"seq": 1, "step_id": ids[0], "title": "First", "status": "passed", "duration_ms": 1500,
         "screenshots": ["01-gone.png"]},
        {"seq": 2, "step_id": ids[1], "title": "Second", "status": status, "duration_ms": 20,
         "error": "Expected Approve to be hidden. mongodb://admin:hunter2pass@127.0.0.1 "
                  "Authorization: Bearer abcdefghijklmnopqrstuvwxyz qcoe_session=s3cr3tcookie",
         "screenshots": ["01-gone.png"]},
    ]
    run_id = fixture_run(store, status, steps)
    try:
        path = reports.ensure(store, run_id)
        text = pdf_text(path.read_bytes())
        assert run_id in text and status.capitalize() in text and "mocked inference" in text
        total, passed = len(ids), sum(1 for s in steps if s["status"] == "passed")
        assert f"Steps: {total} planned, {len(steps)} executed, {passed} passed" in text
        assert f"{total - len(steps)} not executed" in text
        for secret in ("hunter2pass", "abcdefghijklmnopqrstuvwxyz", "s3cr3tcookie"):
            assert secret not in text, secret
        if steps:
            assert "Screenshot not available: 01-gone.png" in text and "1.5 s" in text
        if status == storage.FAILED:
            assert "Steps to reproduce" in text and "Expected Approve to be hidden" in text
            assert "Suspected causes (not established)" in text and "No model was asked to investigate" in text
        else:
            assert "Steps to reproduce" not in text
    finally:
        forget(run_id)


def test_reports_outlive_evidence_and_follow_their_own_retention(results):  # noqa: F811
    store, _ = results
    run_id = fixture_run(store, storage.PASSED)
    try:
        first = reports.ensure(store, run_id)
        assert reports.ensure(store, run_id) == first
        store.add_review(run_id, {"account_id": "r", "name": "Rae", "decision": "accepted", "comment": "Seen",
                                  "at": storage.now()})
        second = reports.ensure(store, run_id)
        assert second != first and not first.exists() and "Accepted by Rae" in pdf_text(second.read_bytes())
        reports.purge_reports(1)
        assert second.exists()
        old = time.time() - 3 * 86400
        os.utime(second, (old, old))
        reports.purge_reports(1)
        assert not second.exists() and reports.ensure(store, run_id).is_file()  # rebuilt from the records
    finally:
        forget(run_id)


def test_a_restart_writes_the_interrupted_runs_report(results):  # noqa: F811
    store, uri = results
    organization = "org-" + environment.uuid4().hex
    run = store.create(organization, "onboarding", TESTER)
    store.start(run["run_id"], environment.target_name())
    try:
        service.recover(store, uri, organization)
        [written] = reports.REPORT_ROOT.glob(f"{run['run_id']}-full-*.pdf")
        assert "stopped before it finished" in pdf_text(written.read_bytes())
    finally:
        forget(run["run_id"])
