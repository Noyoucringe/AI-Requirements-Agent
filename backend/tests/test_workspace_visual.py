"""The Functional Testing workspace and the access flow in a real browser, at three widths and in both themes.

Real Edge, the built client, the real API and worker, throwaway databases, a login-protected loopback fixture application and
no model. Set STUDIO_UI_SCREENSHOTS to a folder to keep pictures of every screen."""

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
from backend.functional_testing import reports, runner

from .fixtures.sites import TODAY, Running
from .rbac_world import PASSWORD, World, populate, seed_accounts, settings
from .test_environment_runs import ENV, START, WRITES
from .test_functional_testing import browser, drop


@browser
@pytest.mark.explicit_scope
def test_the_workspace_and_the_access_flow_fit_every_screen(provider_server, monkeypatch):
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_USER", "tester")
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_SECRET", "fixture-register")
    with socket.socket() as listener, Running("register", (), user="tester", secret="fixture-register") as site:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        cfg = settings(provider_server[0], functional_tests_enabled=True, cors_origins=origin, functional_tests_slow_mo_ms=0,
                       functional_tests_autonomous=True,
                       functional_tests_timeout_seconds=300)
        seed_accounts(cfg)
        uri = cfg.mongodb_uri.get_secret_value()
        server = None
        rows = []
        try:
            with TestClient(make_app(cfg), base_url="http://localhost") as client:
                world = populate(World(cfg, client))
                body = {"project_id": world.ids["PA1"], "name": "Clientele fixture", "type": "local", "base_url": site.url,
                        "start_path": START["register"], "allowed_writes": WRITES["register"], "reference": {"date": TODAY},
                        "auth": {"method": "form", "credential_ref": "FIXTURE", "login_path": "/login",
                                 "user_label": "Username", "secret_label": "Password", "submit_label": "Sign in"},
                        "evidence": {"video": False, "trace": False}}
                su = world.user("su")
                made = su.post(ENV, json=body)
                assert made.status_code == 201, made.text
                eid = made.json()["environment_id"]
                assert su.post(f"{ENV}/{eid}/authorize", json={"note": "Throwaway loopback fixture."}).status_code == 200
            app = make_app(cfg)
            app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True), name="frontend")
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            while not server.started:
                assert thread.is_alive(), "the application did not start"
                time.sleep(0.05)
            script = subprocess.run(
                [shutil.which("node"), str(ROOT / "frontend" / "tests" / "workspace-visual.mjs"), origin, eid],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                env=dict(os.environ, STUDIO_TEST_PASSWORD=PASSWORD, STUDIO_TEST_EVIDENCE=os.environ.get("STUDIO_UI_SCREENSHOTS", "")))
            with MongoClient(uri) as mongo:
                rows = list(mongo[cfg.functional_results_database].functional_test_runs.find())
            assert script.returncode == 0, (script.stdout + script.stderr)[:1800]
        finally:
            if server:
                server.should_exit = True
                thread.join(60)
            drop(uri, cfg.mongodb_database, cfg.functional_results_database)
            for row in rows:
                shutil.rmtree(runner.EVIDENCE_ROOT / row["run_id"], ignore_errors=True)
                for path in reports.REPORT_ROOT.glob(f"{row['run_id']}-*"):
                    path.unlink(missing_ok=True)
