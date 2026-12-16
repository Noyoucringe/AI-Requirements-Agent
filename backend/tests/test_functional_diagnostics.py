"""Developer-tools diagnostics, their classification and the failure investigation.

Defects are introduced on purpose into the throwaway copy under test. Inference is the loopback mock.
"""

import shutil
import subprocess

import pytest

from backend.app.config import ROOT
from backend.functional_testing import diagnostics, service, storage
from backend.functional_testing.scenarios import SCENARIOS

from .test_functional_reports import forget, pdf_text
from .test_functional_testing import BASE, browser, enabled_world, fixed_password, wait_for

DECISIONS = SCENARIOS["requirement_decisions"]


def request(seq, status, step="s", method="GET", path="/api/things", **extra):
    return {"seq": seq, "kind": "network", "status": status, "step_id": step, "method": method, "path": path, **extra}


def test_expected_refusals_are_told_apart_from_defects():
    refused = request(1, 403, "analyst_cannot_decide", "POST", "/api/requirements/R1/decision")
    assert diagnostics.classify(refused, DECISIONS)[0] == diagnostics.EXPECTED
    # The same answer in a step that does not ask for it is a defect, and so is a server failure there.
    assert diagnostics.classify(dict(refused, step_id="reviewer_approves"), DECISIONS)[0] == diagnostics.UNEXPECTED
    assert diagnostics.classify(dict(refused, status=500), DECISIONS)[0] == diagnostics.UNEXPECTED
    assert diagnostics.classify(request(2, 401, path="/api/auth/session"), DECISIONS)[0] == diagnostics.EXPECTED
    assert diagnostics.classify(request(3, 200), DECISIONS)[0] == diagnostics.OK
    assert diagnostics.classify(request(4, 404), DECISIONS)[0] == diagnostics.UNEXPECTED
    assert diagnostics.classify({"kind": "console", "level": "warning"}, DECISIONS)[0] == diagnostics.WARNING
    assert diagnostics.classify({"kind": "exception"}, DECISIONS)[0] == diagnostics.UNEXPECTED


def test_findings_follow_from_evidence_and_say_so_when_there_is_none():
    run = {"status": "failed", "checks": []}
    steps = [{"step_id": "analyst_cannot_decide", "status": "failed"}]
    assert "No request, script or console error" in diagnostics.findings(run, steps, [], DECISIONS)[0]["cause"]
    allowed = request(7, 200, "analyst_cannot_decide", "POST", "/api/requirements/R1/decision", **{"class": "ok"})
    [first] = diagnostics.findings(run, steps, [allowed], DECISIONS)
    assert "requires to be refused" in first["cause"] and first["evidence"] == ["D7"] and first["source"] == "rule"
    assert diagnostics.findings({"status": "passed", "checks": []}, [], [allowed], DECISIONS) == []

    # A role's permitted request is never reported as one that had to be refused; a forbidden one is.
    roles = SCENARIOS["role_restrictions"]
    for role, accused in (("business_analyst", False), ("project_member", True)):
        step = f"{role}_access"
        saved = request(8, 200, step, "POST", "/api/requirements/R1/revision", **{"class": "ok"})
        listed = request(9, 200, step, "GET", "/api/requirements", **{"class": "ok"})
        causes = diagnostics.findings(run, [{"step_id": step, "status": "failed"}], [saved, listed], roles)
        assert any("requires to be refused" in c["cause"] for c in causes) is accused, (role, causes)


def test_the_diagnostics_layer_records_real_browser_faults_without_secrets():
    if not (ROOT / "frontend" / "node_modules").is_dir() or not shutil.which("node"):
        pytest.skip("Needs Node and the frontend packages")
    done = subprocess.run(
        [shutil.which("node"), str(ROOT / "frontend" / "tests" / "functional-diagnostics.mjs")],
        cwd=ROOT / "frontend", capture_output=True, text=True, timeout=180,
    )
    assert done.returncode == 0 and "ok" in done.stdout, done.stderr[-4000:]


def broken_by(monkeypatch, options):
    """Every run started in this test is of an application broken as ``options`` says."""
    real = service.execute

    def execute(store, run_id, uri, timeout, cancel, **extra):
        return real(store, run_id, uri, timeout, cancel, options, **extra)

    monkeypatch.setattr(service, "execute", execute)


def run_broken(world, scenario_id):
    qe = world.user("qe")
    made = qe.post(BASE + "/plans", json={"scenario_id": scenario_id, "project_id": world.ids["PA1"]}).json()
    started = qe.post(f"{BASE}/plans/{made['plan_id']}/run", json={"mode": "headless"})
    assert started.status_code == 202, started.text
    return qe, started.json()["run_id"]


@browser
@pytest.mark.explicit_scope
def test_a_failing_server_is_diagnosed_investigated_once_and_reported(provider_server, monkeypatch):
    url, state = provider_server
    fixed_password(monkeypatch)
    fault = {"method": "POST", "path": "/api/test-design/scenarios", "status": 500}
    broken_by(monkeypatch, {"faults": [fault]})
    with enabled_world(url) as world:
        qe, run_id = run_broken(world, "test_design")
        try:
            run = wait_for(qe, run_id)
            assert run["status"] == storage.FAILED, run["summary"]
            found = qe.get(f"{BASE}/runs/{run_id}/diagnostics").json()
            [failed] = [e for e in found["network"] if e["class"] == "unexpected"]
            assert (failed["status"], failed["step_id"]) == (500, "engineer_writes_scenario")
            assert failed["detail"] == "Injected test fault." and failed["duration_ms"] >= 0
            assert found["elements"] and found["analysis"] is None and found["can_analyze"]
            assert found["findings"][0]["cause"].startswith("The server failed")
            assert found["findings"][0]["evidence"] == [f"D{failed['seq']}"]
            assert not state["plan_requests"] and not state["investigations"], "no model call without being asked"

            real_id = f"D{failed['seq']}"
            state["investigation"] = {
                "explanation": "The save request failed.",
                "hypotheses": [
                    {"cause": "Saving a scenario fails on the server.", "evidence": [real_id],
                     "confidence": "high", "next_check": "Read the server log."},
                    {"cause": "An invented cause.", "evidence": ["D99999"], "confidence": "high"},
                    {"cause": "A cause with nothing behind it.", "evidence": []},
                ],
            }
            answered = qe.post(f"{BASE}/runs/{run_id}/analysis", json={})
            assert answered.status_code == 201, answered.text
            analysis = answered.json()
            assert [h["cause"] for h in analysis["hypotheses"]] == ["Saving a scenario fails on the server."]
            assert analysis["dropped"] == 2 and analysis["requests"] == 1
            sent = state["investigations"][0]
            assert real_id in [e["id"] for e in sent["events"]] and sent["failed_steps"]
            assert qe.post(f"{BASE}/runs/{run_id}/analysis", json={}).status_code == 409
            assert len(state["investigations"]) == 1
            # The verdict is what the assertions said, whatever the model suggested.
            assert qe.get(f"{BASE}/runs/{run_id}").json()["status"] == storage.FAILED

            text = pdf_text(qe.get(f"{BASE}/runs/{run_id}/report.pdf").content)
            assert "Suspected causes (not established)" in text and "unverified, high confidence" in text
            assert "Observed, by rule" in text and "Diagnostic events" in text and "An invented cause" not in text

            # The report-only role gets a summary with no diagnostic content at all.
            leader = world.user("qcoe")
            summary = pdf_text(leader.get(f"{BASE}/runs/{run_id}/report.pdf").content)
            assert "Suspected causes" not in summary and "Diagnostic events" not in summary
            assert "test-design" not in summary and "Injected test fault" not in summary
            assert leader.get(f"{BASE}/runs/{run_id}/diagnostics").status_code == 403
            assert leader.post(f"{BASE}/runs/{run_id}/analysis", json={}).status_code == 403
            for someone in ("ba_b", "outsider"):  # another portfolio's analyst, and someone with no role there
                person = world.user(someone)
                assert person.get(f"{BASE}/runs/{run_id}/diagnostics").status_code in (403, 404)
                assert person.post(f"{BASE}/runs/{run_id}/analysis", json={}).status_code in (403, 404)
        finally:
            forget(run_id)


@browser
@pytest.mark.explicit_scope
def test_an_allowed_forbidden_action_is_named_and_refusals_elsewhere_are_not(provider_server, monkeypatch):
    fixed_password(monkeypatch)
    broken_by(monkeypatch, {"grant": {"business_analyst": ["requirements.approve"]}})
    with enabled_world(provider_server[0]) as world:
        qe, run_id = run_broken(world, "requirement_decisions")
        try:
            run = wait_for(qe, run_id)
            assert run["status"] == storage.FAILED, run["summary"]
            found = qe.get(f"{BASE}/runs/{run_id}/diagnostics").json()
            assert "requires to be refused" in found["findings"][0]["cause"], found["findings"]
            assert found["findings"][0]["step_id"] == "analyst_cannot_decide"
        finally:
            forget(run_id)
