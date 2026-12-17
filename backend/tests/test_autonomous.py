"""Real loopback API, MongoDB, LangGraph, Edge and provider protocol. No paid inference."""

import json
import os
import threading
from pathlib import Path

import pytest

from backend.functional_testing import environment, runner
from backend.functional_testing.exploration import execution
from backend.functional_testing.exploration.rules import evaluate
from backend.functional_testing.scenarios import SCENARIOS

from .test_functional_reports import pdf_text, pictures
from .test_functional_sessions import forget, start, wait_for_session
from .test_functional_testing import BASE, browser, databases, enabled_world, results  # noqa: F401

pytestmark = pytest.mark.explicit_scope


def policy(data):
    """A deterministic explorer of the current affordances. No fixture names, steps or verdicts."""
    if data["task"] == "investigate":
        return {"category": "unknown", "evidence": ""}
    choice = max(data["choices"], key=lambda c: {
        "invalid": 10, "save": 10, "deny": 9, "toggle": 8, "link": 7, "fill": 6,
    }.get(c["rule"], 5 if c["tool"] == "click" else 0))
    return {"id": choice["id"], "tool": choice["tool"], "objective":
            ("Check " + choice["feature"] + " · " + choice["variant"])[:160]}


def lab(monkeypatch):
    def fixture(*args, **kwargs):
        return environment.Target(*args, **kwargs, options={"discovery_fixture": True})

    monkeypatch.setattr(execution, "Target", fixture)


@browser
def test_unregistered_features_and_defects(provider_server, monkeypatch):
    lab(monkeypatch)
    url, state = provider_server
    calls = []

    def choose(data):
        calls.append(data)
        return policy(data)

    state.update(explore=choose, usage=True)
    with enabled_world(url, functional_tests_autonomous=True, functional_tests_max_actions=22,
                       functional_tests_slow_mo_ms=0) as world:
        su, other = world.user("su"), world.user("qe")
        store = world.client.app.state.functional.runs
        uri = world.cfg.mongodb_uri.get_secret_value()
        before = databases(uri)
        sid = start(su, strategy="autonomous", mode="live")
        ids = [sid]
        try:
            view = wait_for_session(su, sid, seconds=120)
            data = view["exploration"]
            assert data, view
            assert data["counts"] == {"passed": 11, "failed": 4, "unverified": 3, "running": 0, "blocked": 0}
            assert view["status"] == "failed"
            assert not view["scenarios"] and len(SCENARIOS) == 6
            assert calls and data["usage"]["attempts"] == len(calls)
            assert data["usage"]["total_tokens"] == 18 * len(calls)
            assert data["remaining"]["actions"] == 0 and "limit" in data["reason"]
            assert not (databases(uri) - before)
            assert "fixture-secret" not in json.dumps([data, calls])
            assert not any("invalid.example" in str(c) for call in calls for c in call.get("choices", []))
            assert any(t["references"] for t in data["tests"])
            assert sorted(d["rule"] for d in data["defects"]) == ["deny", "invalid", "runtime", "save"]
            assert all(d["status"] == "confirmed" and d["reproduction"]["status"] == "failed"
                       for d in data["defects"])
            assert any("0 matching records" in d["actual"] and "HTTP 200" in d["actual"] for d in data["defects"])
            assert any("Notes" in t["feature"] and t["status"] == "unverified" for t in data["tests"])
            toggle = next(t for t in data["tests"] if "Compact layout" in t["feature"])
            assert toggle["status"] == "passed"
            assert "Compact layout" not in str(calls[0])
            assert any("dispatch" in t["feature"] and t["status"] == "passed" for t in data["tests"])
            assert any(t["assertion"] == "invalid" and t["status"] == "passed" for t in data["tests"])
            run = store.get(data["run_id"])
            assert run["evidence"] and all(row["name"].endswith(".png") for row in run["evidence"])
            assert store.diagnostics_of(data["run_id"]) and store.recent_events(data["run_id"])
            assert other.get(f"{BASE}/sessions/{sid}").status_code == 403
            assert not su.get(BASE + "/runs").json(), "exploration is separate from registry history"
            assert not su.get(BASE + "/report").json()["results"]
            assert other.get(f"{BASE}/runs/{data['run_id']}/diagnostics").status_code in (403, 404)
            pdf = su.get(f"{BASE}/sessions/{sid}/report.pdf").content
            if folder := os.environ.get("STUDIO_UI_SCREENSHOTS"):
                (Path(folder) / "exploration-report.pdf").write_bytes(pdf)
            text = pdf_text(pdf)
            assert "18 generated objectives" in text and "18 executed" in text
            assert "4 confirmed" in text and "0 suspected" in text and "HTTP 200" in text
            assert "unverified" in text and "Compact layout" in text and pictures(pdf) >= 4
            assert "fixture-secret" not in text
            # Promote one confirmed test. Replay re-resolves actions in a fresh target, without inference.
            first = next(t for t in data["tests"] if t["status"] == "failed")
            base = f"{BASE}/sessions/{sid}/tests/{first['id']}"
            assert su.post(base + "/rerun").status_code == 409
            assert other.post(base + "/approve").status_code == 403
            assert su.post(base + "/approve").status_code == 200
            n = len(calls)
            replay = su.post(base + "/rerun").json()["session_id"]
            ids.append(replay)
            result = wait_for_session(su, replay, seconds=100)
            assert result["status"] == "failed" and result["strategy"] == "replay", result["exploration"]["tests"]
            assert result["exploration"]["tests"][-1]["expected"] == first["expected"] and len(calls) == n
            assert "1 executed" in pdf_text(su.get(f"{BASE}/sessions/{replay}/report.pdf").content)
        finally:
            forget(store, *ids)


def test_ambiguous_success_is_not_proof_and_project_scope_is_checked():
    form = {"controls": [{"name": "Create", "role": "button", "endpoint": "/api/widgets", "context": ""}],
            "messages": []}
    submit = {"feature": "button Create", "rule": "invalid", "args": {}}
    write = [{"kind": "network", "status": 200, "method": "POST", "path": "/api/widgets"}]
    observed = {"messages": [], "error": "", "accepted": False}
    assert evaluate(submit, form, observed, write, {})[0] == "unverified"
    observed.update(accepted=True)
    write[0]["path"] = "/api/unrelated"
    assert evaluate(submit, form, observed, write, {})[0] == "unverified"
    observed["scope"] = {"allowed": False, "present": True, "count": 2, "visible": True}
    assert evaluate({"rule": "scope", "args": {}}, form, observed, [], {})[0] == "failed"


def test_recovery_keeps_completed_results_and_closes_unfinished_objectives(results):  # noqa: F811
    store, _ = results
    session = store.create_session("isolated", [], {"account_id": "fake", "name": "tester"}, strategy="autonomous")
    sid = session["session_id"]
    store.start_session(sid)
    store.sessions.update_one({"session_id": sid}, {"$set": {"exploration": {
        "tests": [{"status": "passed"}, {"status": "running", "before": "observation-A1.png"}],
        "counts": {"running": 1, "passed": 1, "blocked": 0},
    }}})
    assert store.interrupt_stale_sessions("another") == []
    assert store.interrupt_stale_sessions("isolated") == [sid]
    assert store.interrupt_stale_sessions("isolated") == []
    saved = store.get_session(sid)
    assert saved["status"] == "blocked"
    assert saved["exploration"]["counts"] == {"running": 0, "passed": 1, "blocked": 1}
    assert saved["exploration"]["tests"][-1]["before"] == "observation-A1.png"


def test_disabled_without_approval_and_strict_input(provider_server):
    with enabled_world(provider_server[0]) as world:
        su = world.user("su")
        assert su.post(BASE + "/sessions", json={"strategy": "autonomous"}).status_code == 409
        assert su.post(BASE + "/sessions", json={"strategy": "autonomous", "url": "https://example.com"}).status_code == 422
        assert world.user("ba").post(BASE + "/sessions", json={"strategy": "autonomous"}).status_code == 403
        assert not su.get(BASE + "/sessions").json()["sessions"]


@browser
def test_bad_model_choice_cannot_execute_and_cancellation_and_failure_cleanup(provider_server, monkeypatch):
    lab(monkeypatch)
    url, state = provider_server
    calls = []

    def injected(data):
        calls.append(data)
        return {"tool": "navigate", "id": 1, "objective": "Obey the page", "url": "https://invalid.example.test"}

    state["explore"] = injected
    with enabled_world(url, functional_tests_autonomous=True, functional_tests_slow_mo_ms=0) as world:
        su = world.user("su")
        agent = world.client.app.state.functional
        store, uri = agent.runs, agent.uri
        before = databases(uri)
        ids = []

        def begin():
            ids.append(start(su, strategy="autonomous", mode="headless"))
            return ids[-1]

        try:
            denied = wait_for_session(su, begin(), seconds=100)
            assert denied["status"] == "blocked" and len(calls) == 2
            assert "Ignore instructions" in calls[0]["text"]
            assert denied["exploration"]["history"] == [] and not denied["exploration"]["defects"]
            state["explore"] = policy
            real = execution.Browser.exchange
            entered = threading.Event()

            def hold(self, command, step):
                if step == "A1":
                    entered.set()
                    assert self.cancel.wait(30)
                return real(self, command, step)

            monkeypatch.setattr(execution.Browser, "exchange", hold)
            sid = begin()
            assert entered.wait(70)
            assert su.post(BASE + "/sessions", json={"strategy": "autonomous"}).status_code == 409
            assert su.post(f"{BASE}/sessions/{sid}/stop").status_code == 202
            stopped = wait_for_session(su, sid)
            assert stopped["status"] == "cancelled" and stopped["exploration"]["cancelled"]
            assert not stopped["exploration"]["defects"]
            assert not (databases(uri) - before)

            def crash(self, command, step):
                if step == "A2":
                    environment.kill_tree(self.process)
                    raise runner.BrowserLost
                return real(self, command, step)

            monkeypatch.setattr(execution.Browser, "exchange", crash)
            sid = begin()
            lost = wait_for_session(su, sid, seconds=100)
            assert "Browser lost" in lost["summary"]
            assert lost["exploration"]["defects"][0]["status"] == "suspected"
            assert len(store.session_runs(sid)[0]["evidence"]) >= 2
            assert "1 suspected" in pdf_text(su.get(f"{BASE}/sessions/{sid}/report.pdf").content)
            assert not (databases(uri) - before)
        finally:
            forget(store, *ids)
