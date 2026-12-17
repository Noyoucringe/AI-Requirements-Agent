"""One click in the real Organization Control Center runs every scenario.

Real Edge, the built client, the real API and worker, throwaway databases and mocked inference. The
application under test is broken in two places on purpose, so there is something to report.
"""

import os
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.config import ROOT
from backend.app.main import make_app
from backend.functional_testing import reports, runner, service, storage

from .rbac_world import PASSWORD, World, populate, seed_accounts, settings
from .test_functional_testing import browser, databases, drop

# What signing in and the audit trail write; everything else must be exactly as it was.
WRITTEN_BY_USE = {"audit_logs", "auth_sessions"}
SIGN_IN_FIELDS = {"last_login_at", "last_login_provider"}


def break_the_application_under_test(monkeypatch):
    faults = {
        "requirement_decisions": {"grant": {"business_analyst": ["requirements.approve"]}},
        "test_design": {"faults": [{"method": "POST", "path": "/api/test-design/scenarios", "status": 500}]},
    }
    real = service.execute

    def execute(store, run_id, uri, timeout, cancel, **extra):
        return real(store, run_id, uri, timeout, cancel, faults.get(store.get(run_id)["scenario"]), **extra)

    monkeypatch.setattr(service, "execute", execute)


def data_of(uri, database):
    with MongoClient(uri) as mongo:
        return {
            name: sorted(repr({k: v for k, v in row.items() if k not in SIGN_IN_FIELDS})
                         for row in mongo[database][name].find())
            for name in mongo[database].list_collection_names() if name not in WRITTEN_BY_USE
        }


@browser
@pytest.mark.explicit_scope
@pytest.mark.parametrize("autonomous", [False, True], ids=["regression", "autonomous"])
def test_the_super_user_runs_everything_with_one_click(provider_server, monkeypatch, autonomous):
    """Set STUDIO_UI_SCREENSHOTS to a folder to keep pictures of each stage and the report."""
    url, state = provider_server
    if autonomous:
        def choose(data):
            # Prefer actual visible controls and verify the project fixture under its own role.
            weights = {"inspect": 9, "click": 8, "navigate": 7, "switch": 6}
            option = max(data["choices"], key=lambda c: weights.get(c["tool"], 0))
            return {"id": option["id"], "tool": option["tool"], "objective": "Check " + option["feature"][:90]}

        state.update(explore=choose)
    else:
        break_the_application_under_test(monkeypatch)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        cfg = settings(url, functional_tests_enabled=True, cors_origins=origin,
                       functional_tests_autonomous=autonomous, functional_tests_agent_requests=10)
        seed_accounts(cfg)
        uri = cfg.mongodb_uri.get_secret_value()
        server = thread = None
        rows = []
        try:
            with TestClient(make_app(cfg), base_url="http://localhost") as client:
                populate(World(cfg, client))
            app = make_app(cfg)
            app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True), name="frontend")
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            while not server.started:
                assert thread.is_alive(), "the application did not start"
                time.sleep(0.05)
            before, throwaway = data_of(uri, cfg.mongodb_database), databases(uri)
            script = subprocess.run(
                [shutil.which("node"), str(ROOT / "frontend" / "tests" / "functional-session.mjs"), origin],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                env=dict(os.environ, STUDIO_TEST_PASSWORD=PASSWORD, STUDIO_EXPLORE="1" if autonomous else "",
                         STUDIO_TEST_EVIDENCE=os.environ.get("STUDIO_UI_SCREENSHOTS", "")),
            )
            with MongoClient(uri) as mongo:
                results = mongo[cfg.functional_results_database]
                sessions = list(results.functional_test_sessions.find().sort("requested_at", 1))
                rows = list(results.functional_test_runs.find())
            assert script.returncode == 0, script.stderr[-4000:]
            if autonomous:
                first, = sessions
                data = first["exploration"]
                assert data["reason"] == "Model budget reached." and data["remaining"]["requests"] == 0
                assert not data["defects"] and data["inventory"]
                assert any(h["tool"] in ("click", "navigate") for h in data["history"])
                assert any(t["assertion"] == "scope" and t["status"] == "passed" for t in data["tests"])
            else:
                first, second = sessions
                assert [first["status"], second["status"]] == [storage.FAILED, storage.CANCELLED], sessions
                assert [e["status"] for e in first["scenarios"]] == [
                    "passed", "passed", "passed", "failed", "failed", "passed"], first["scenarios"]
                assert second["scenarios"][0]["status"] == storage.CANCELLED
                assert {e["status"] for e in second["scenarios"][1:]} == {"not_run"}
            # The application the person signed in to was only read, and nothing throwaway is left.
            after = data_of(uri, cfg.mongodb_database)
            changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
            assert set(changed) == ({"llm_requests"} if autonomous else set()), changed
            left = {name for name in databases(uri) - throwaway if name.startswith("requirements_studio_ft_")}
            assert not left, left
            assert not state["plan_requests"] and not state["investigations"], "no model call"
        finally:
            if server:
                server.should_exit = True
                thread.join(60)
            drop(uri, cfg.mongodb_database, cfg.functional_results_database)
            for row in rows:
                shutil.rmtree(runner.EVIDENCE_ROOT / row["run_id"], ignore_errors=True)
                for path in reports.REPORT_ROOT.glob(f"{row['run_id']}-*"):
                    path.unlink(missing_ok=True)
                for path in reports.REPORT_ROOT.glob(f"{row.get('session_id', 'FTS-none')}-*"):
                    path.unlink(missing_ok=True)
