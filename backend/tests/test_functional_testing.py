"""The functional testing agent: its safety rules, records, API permissions and one real run.

Inference is the loopback mock and identities are synthetic. The end-to-end tests start a real
application and real browsers; they are skipped when the client is not built or Node is absent.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.config import ROOT, Settings
from backend.app.main import make_app
from backend.functional_testing import environment, reports, runner, service, storage
from backend.functional_testing.scenarios import SCENARIOS

from .rbac_world import PASSWORD, World, populate, seed_accounts, settings
from .route_audit import unguarded

browser = pytest.mark.skipif(
    not (ROOT / "frontend" / "dist" / "index.html").is_file() or not shutil.which("node"),
    reason="Build frontend (npm run build) and install Node to run the browser scenario",
)
BASE = "/api/functional-tests"


def drop(uri, *names):
    with MongoClient(uri) as client:
        for name in names:
            assert name.startswith("requirements_studio_test_")
            client.drop_database(name)


@contextmanager
def enabled_world(provider_url, **extra):
    cfg = settings(provider_url, functional_tests_enabled=True, **extra)
    seed_accounts(cfg)
    try:
        with TestClient(make_app(cfg), base_url="http://localhost") as client:
            yield populate(World(cfg, client))
    finally:
        drop(cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database, cfg.functional_results_database)


@pytest.fixture
def results():
    """A run store in its own throwaway database."""
    cfg = Settings(_env_file=None)
    uri = cfg.mongodb_uri.get_secret_value()
    name = "requirements_studio_test_results_" + environment.uuid4().hex[:16]
    store = storage.RunStore(uri, name)
    store.setup()
    try:
        yield store, uri
    finally:
        store.close()
        drop(uri, name)


def databases(uri):
    with MongoClient(uri) as client:
        return set(client.list_database_names())


# --- safety rules -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        "mongodb://db.example.com:27017",
        "mongodb://user:pw@10.0.0.5:27017/?authSource=admin",
        "mongodb://127.0.0.1:27017,db.example.com:27017",
        "mongodb+srv://cluster.example.mongodb.net",
    ],
)
def test_only_a_local_database_server_is_accepted(uri):
    with pytest.raises(environment.EnvironmentFailed):
        environment.require_loopback(uri)


@pytest.mark.parametrize(
    "name", ["requirements_agent", "requirements_studio_test_" + "a" * 32, "requirements_studio_ft_short", "admin", ""]
)
def test_teardown_drops_only_its_own_databases(name):
    with pytest.raises(environment.EnvironmentFailed):
        environment.drop_target("mongodb://127.0.0.1:27017", name)


def test_the_application_under_test_inherits_no_configuration_or_credentials(monkeypatch):
    for name in ("LLM_API_KEY", "GROQ_API_KEY", "MONGODB_URI", "GOOGLE_APPLICATION_CREDENTIALS", "SOME_TOKEN"):
        monkeypatch.setenv(name, "private")
    env = environment.child_environment({"FT_DATABASE": "x"})
    assert "private" not in env.values()
    assert env["FT_DATABASE"] == "x" and ("PATH" in env or "Path" in env)


def test_it_cannot_be_enabled_on_a_forwarded_address():
    with pytest.raises(ValueError, match="Functional testing"):
        Settings(
            _env_file=None,
            functional_tests_enabled=True,
            demo_mode_enabled=True,
            demo_public_origin="https://abc-5173.inc1.devtunnels.ms",
            demo_allowed_host="abc-5173.inc1.devtunnels.ms",
        )


# --- judging and records ------------------------------------------------------------------------


def test_a_run_passes_only_when_every_step_and_check_passes():
    scenario = SCENARIOS["onboarding"]
    steps = [{"step_id": s, "title": s, "status": "passed"} for s in scenario.step_ids]
    result = {"status": "passed", "page_errors": [], "server_errors": []}
    checks = [{"check": "c", "passed": True}]
    assert runner.judge(scenario, steps, result, checks)[0] == storage.PASSED
    broken = [*steps[:-1], {**steps[-1], "status": "failed", "error": "boom"}]
    assert runner.judge(scenario, broken, result, checks)[0] == storage.FAILED
    assert runner.judge(scenario, steps[:-1], result, checks)[0] == storage.BLOCKED  # a step never ran
    assert runner.judge(scenario, steps, None, checks)[0] == storage.BLOCKED  # the script died
    assert runner.judge(scenario, steps, {**result, "page_errors": ["x"]}, checks)[0] == storage.FAILED
    assert runner.judge(scenario, steps, {**result, "server_errors": ["x"]}, checks)[0] == storage.FAILED
    assert runner.judge(scenario, steps, result, [{"check": "c", "passed": False}])[0] == storage.FAILED


def test_runs_move_only_forward_and_one_at_a_time(results):
    store, _ = results
    who = {"account_id": None, "name": "test"}
    first = store.create("org-a", "onboarding", who)
    with pytest.raises(storage.Busy):
        store.create("org-a", "onboarding", who)
    other = store.create("org-b", "onboarding", who)  # each owner has its own slot
    assert store.start(first["run_id"], "db-a") and not store.start(first["run_id"], "db-a")

    assert not store.add_review(first["run_id"], {"decision": "accepted"})  # not finished yet
    assert store.interrupt_stale("org-a") == [(first["run_id"], "db-a")]
    assert store.get(first["run_id"])["status"] == storage.BLOCKED
    assert store.get(other["run_id"])["status"] == storage.QUEUED  # another owner's run is untouched
    assert not store.finish(first["run_id"], storage.PASSED, "too late")
    assert store.get(first["run_id"])["status"] == storage.BLOCKED
    assert store.add_review(first["run_id"], {"decision": "accepted"})
    assert store.create("org-a", "onboarding", who)["status"] == storage.QUEUED
    assert store.get(first["run_id"], "org-b") is None


def test_an_environment_that_cannot_start_is_an_error_not_a_pass(results, monkeypatch, tmp_path):
    store, uri = results
    monkeypatch.setattr(environment, "ROOT", tmp_path)  # no built client there
    monkeypatch.setattr(runner, "EVIDENCE_ROOT", tmp_path / "evidence")
    run = store.create("org", "onboarding", {"account_id": None, "name": "test"})
    before = databases(uri)
    final = runner.execute(store, run["run_id"], uri, 60)
    assert final["status"] == storage.BLOCKED and "not built" in final["summary"]
    assert databases(uri) <= before


# --- API permissions ----------------------------------------------------------------------------


def test_the_api_does_not_exist_unless_enabled(provider_server):
    cfg = settings(provider_server[0])
    seed_accounts(cfg)
    try:
        app = make_app(cfg)
        with TestClient(app, base_url="http://localhost") as client:
            world = populate(World(cfg, client))
            assert world.user("su").get(BASE + "/runs").status_code == 404
            assert app.state.functional is None
        assert cfg.functional_results_database not in databases(cfg.mongodb_uri.get_secret_value())
    finally:
        drop(cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database)


@pytest.mark.explicit_scope
def test_only_permitted_people_can_start_and_read_runs(provider_server, monkeypatch):
    release = threading.Event()

    def held(store, run_id, uri, timeout, cancel, **extra):
        """Stands in for the browser run: this test is about who may ask for one."""
        store.start(run_id, None)
        release.wait(30)
        store.finish(run_id, storage.BLOCKED, "not executed by this test")

    monkeypatch.setattr(service, "execute", held)
    with enabled_world(provider_server[0]) as world:
        assert not [route for route in unguarded(world.client.app) if BASE in route]
        su, qe = world.user("su"), world.user("qe")
        assert [s["scenario_id"] for s in su.get(BASE + "/scenarios").json()] == list(SCENARIOS)
        ask = {"instruction": "Check onboarding", "project_id": world.ids["PA1"]}
        for key in ("ba", "po", "ou", "qcoe", "rev", "mem", "outsider"):
            person = world.user(key)
            assert person.post(BASE + "/plans", json=ask).status_code == 403, key
            assert person.get(BASE + "/config").status_code == 403, key
        for key in ("ba", "po", "ou", "qcoe", "mem", "outsider"):
            assert world.user(key).get(BASE + "/runs").status_code == 403, key
        assert qe.get(BASE + "/runs").json() == []
        world.client.cookies.clear()
        assert world.client.get(BASE + "/runs").status_code == 401
        world.client.cookies.update(su.cookies)
        assert world.client.post(BASE + "/plans", json=ask).status_code == 403  # no CSRF

        # Nothing starts a run but the confirmation of a plan.
        assert su.post(BASE + "/runs", json={"scenario": "onboarding"}).status_code == 405
        extra = su.post(BASE + "/plans", json={"instruction": "Check onboarding", "url": "https://example.com"})
        assert extra.status_code == 422
        elsewhere = su.post(BASE + "/plans", json={"instruction": "x", "environment_id": "production"})
        assert elsewhere.status_code == 422 and "Unknown test environment" in elsewhere.text
        assert not provider_server[1]["plan_requests"]  # refused before a model was asked
        made = su.post(BASE + "/plans", json={"instruction": "Check onboarding"})
        assert made.status_code == 201 and made.json()["status"] == "ready", made.text
        assert made.json()["environment"]["environment_id"] == "isolated"
        assert su.get(BASE + "/runs").json() == []  # planning runs nothing
        started = su.post(f"{BASE}/plans/{made.json()['plan_id']}/run")
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        second = su.post(BASE + "/plans", json={"instruction": "Check onboarding"}).json()["plan_id"]
        assert su.post(f"{BASE}/plans/{second}/run").status_code == 409  # one at a time
        assert su.get(f"{BASE}/plans/{second}").json()["status"] == "ready"  # and the plan is not used up
        assert world.count("audit_logs", {"action": "functional_test.requested", "resource_id": run_id}) == 1
        assert su.get(f"{BASE}/runs/{run_id}/evidence/summary.json").status_code == 404  # not in the manifest
        assert su.get(f"{BASE}/runs/FTR-{'0' * 32}").status_code == 404
        release.set()


# --- the real thing -----------------------------------------------------------------------------


def plan_and_run(person, project_id=None):
    """The only route to a run: a plan, then its confirmation."""
    body = {"instruction": "Check onboarding", **({"project_id": project_id} if project_id else {})}
    made = person.post(BASE + "/plans", json=body)
    assert made.status_code == 201 and made.json()["status"] == "ready", made.text
    started = person.post(f"{BASE}/plans/{made.json()['plan_id']}/run")
    assert started.status_code == 202, started.text
    return started.json()["run_id"]


def kept_text(run_id):
    """Every byte a run left behind, traces unpacked."""
    for path in (runner.EVIDENCE_ROOT / run_id).rglob("*"):
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    yield f"{path.name}:{name}", archive.read(name)
        elif path.is_file():
            yield path.name, path.read_bytes()


def assert_no_credentials(run_id, password):
    for name, data in kept_text(run_id):
        assert password.encode() not in data, name
        for cookie in re.findall(rb"qcoe_session=([^;\s\"'\\,]+)", data):
            assert cookie == b"[redacted]", name
        if name.endswith(".network"):
            for line in data.decode("utf-8").splitlines():
                for part in ("request", "response"):
                    for header in (json.loads(line).get("snapshot") or {}).get(part, {}).get("headers", []):
                        if header["name"].lower() in {"cookie", "set-cookie", "x-csrf-token", "authorization"}:
                            assert header["value"] == "[redacted]", (name, header["name"])


def fixed_password(monkeypatch):
    """A password the test knows, so it can look for it in what was kept."""
    value = "Sentinel-" + environment.uuid4().hex
    monkeypatch.setattr(runner, "secrets", SimpleNamespace(token_urlsafe=lambda size=None: value))
    return value


def wait_for(person, run_id, seconds=300):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = person.get(f"{BASE}/runs/{run_id}").json()
        if run["status"] in storage.FINISHED:
            return run
        time.sleep(1)
    raise AssertionError("the run did not finish")


@browser
@pytest.mark.explicit_scope
def test_multi_user_onboarding_runs_end_to_end(provider_server, monkeypatch):
    password = fixed_password(monkeypatch)
    with enabled_world(provider_server[0]) as world:
        uri = world.cfg.mongodb_uri.get_secret_value()
        accounts, memberships = world.count("accounts"), world.count("memberships")
        su = world.user("su")
        run = wait_for(su, plan_and_run(su))

        assert run["status"] == storage.PASSED, run["summary"]
        assert [s["step_id"] for s in run["steps"]] == list(SCENARIOS["onboarding"].step_ids)
        assert all(s["status"] == "passed" for s in run["steps"])
        assert run["checks"] and all(c["passed"] for c in run["checks"])
        assert [c["verdict"] for c in run["criteria"]] == ["passed"] * len(SCENARIOS["onboarding"].criteria)
        names = {row["name"] for row in run["evidence"]}
        assert "summary.json" in names and len([n for n in names if n.endswith(".png")]) >= 8
        picture = next(n for n in sorted(names) if n.endswith(".png"))
        served = su.get(f"{BASE}/runs/{run['run_id']}/evidence/{picture}")
        assert served.status_code == 200 and served.content.startswith(b"\x89PNG")
        traces = {n for n in names if n.endswith(".zip")}
        assert traces == {"trace-super_user.zip", "trace-colleague.zip", "trace-third_person.zip"}
        trace = su.get(f"{BASE}/runs/{run['run_id']}/evidence/trace-colleague.zip")
        assert trace.headers["content-type"] == "application/zip"
        assert "attachment" in trace.headers["content-disposition"]
        assert not (runner.EVIDENCE_ROOT / run["run_id"] / runner.RAW).exists()
        assert_no_credentials(run["run_id"], password)
        assert world.user("ba").get(f"{BASE}/runs/{run['run_id']}/evidence/{picture}").status_code == 403

        # The run had a database of its own, which is gone; the product data is as it was.
        assert run["target_database"] not in databases(uri)
        assert (world.count("accounts"), world.count("memberships")) == (accounts, memberships)
        assert world.count("accounts", {"_id": "colleague@example.test"}) == 0


@browser
def test_a_broken_application_fails_the_run_with_evidence(results):
    """With self-registration off the colleague cannot join, and the scenario must say so."""
    store, uri = results
    run = store.create("org", "onboarding", {"account_id": None, "name": "test"})
    final = runner.execute(store, run["run_id"], uri, 300, options={"self_registration": False})
    try:
        assert final["status"] == storage.FAILED, final["summary"]
        steps = {s["step_id"]: s for s in store.steps_of(run["run_id"])}
        assert steps["colleague_registers"]["status"] == "failed"
        assert "super_user_assigns_role" not in steps  # nothing runs past a failed step
        assert any("failure-colleague_registers-colleague" in row["name"] for row in final["evidence"])
        assert any(row["name"] == "trace-colleague.zip" for row in final["evidence"])
        assert final["target_database"] not in databases(uri)
    finally:
        shutil.rmtree(runner.EVIDENCE_ROOT / run["run_id"], ignore_errors=True)


@browser
@pytest.mark.parametrize(
    "how, expected, message",
    [
        ("cancel", storage.CANCELLED, "Stopped by Quinn"),
        ("shutdown", storage.BLOCKED, "application stopped"),
        ("during start-up", storage.BLOCKED, "application stopped"),
        ("timeout", storage.BLOCKED, "time limit"),
    ],
)
def test_a_run_stopped_part_way_is_recorded_and_cleaned_up(results, monkeypatch, how, expected, message):
    password = fixed_password(monkeypatch)
    store, uri = results
    run = store.create("org", "onboarding", {"account_id": None, "name": "test"})
    cancel = threading.Event()
    if how in ("cancel", "shutdown"):
        record = store.add_step

        def cancel_after_first_step(run_id, step):
            record(run_id, step)
            if step["status"] == "passed":
                if how == "cancel":
                    store.request_stop(run_id, {"account_id": "x", "name": "Quinn"})
                cancel.set()

        store.add_step = cancel_after_first_step
    elif how == "during start-up":
        cancel.set()
    final = runner.execute(store, run["run_id"], uri, 1 if how == "timeout" else 300, cancel)
    try:
        assert final["status"] == expected and message in final["summary"], final["summary"]
        assert final["target_database"] not in databases(uri)
        steps = store.steps_of(run["run_id"])
        assert {s["status"] for s in steps} <= {"passed", "stopped"}
        if how in ("cancel", "shutdown"):
            # What had happened is kept: the steps, a screenshot and a trace, without credentials.
            names = {row["name"] for row in final["evidence"]}
            assert "trace-super_user.zip" in names and any(n.endswith(".png") for n in names), names
            assert steps[0]["status"] == "passed" and final["criteria"]
            assert_no_credentials(run["run_id"], password)
        assert not (runner.EVIDENCE_ROOT / run["run_id"] / runner.RAW).exists()
        assert store.create("org", "onboarding", {"account_id": None, "name": "test"})  # the slot is free
    finally:
        shutil.rmtree(runner.EVIDENCE_ROOT / run["run_id"], ignore_errors=True)


@browser
@pytest.mark.explicit_scope
def test_the_run_screen_plans_runs_and_reports(provider_server, tmp_path, monkeypatch):
    """Real people use the built client: a run that passes, one that fails against a deliberately
    broken application, one that is stopped, an instruction that is refused, then a review and a report.

    Set STUDIO_UI_SCREENSHOTS to a folder to keep pictures of each stage.
    """
    url, state = provider_server
    match = {"decision": "match", "scenario_ids": ["onboarding"], "explanation": "Onboarding covers this."}
    state["plan"] = [match, match, match, {"decision": "unsupported", "unsupported_requests": ["payment refunds"]}]
    real, started = service.execute, []

    def second_is_broken(store, run_id, uri, timeout, cancel, **extra):
        """The second run is of an application with self-registration switched off."""
        started.append(run_id)
        options = {"self_registration": False} if len(started) == 2 else None
        return real(store, run_id, uri, timeout, cancel, options, **extra)

    monkeypatch.setattr(service, "execute", second_is_broken)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        cfg = settings(url, functional_tests_enabled=True, cors_origins=origin)
        seed_accounts(cfg)
        uri = cfg.mongodb_uri.get_secret_value()
        server = thread = None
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
            script = subprocess.run(
                [shutil.which("node"), str(ROOT / "frontend" / "tests" / "functional-ui.mjs"), origin],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                env=dict(os.environ, STUDIO_TEST_PASSWORD=PASSWORD,
                         STUDIO_TEST_EVIDENCE=os.environ.get("STUDIO_UI_SCREENSHOTS", "")),
            )
            assert script.returncode == 0, script.stderr[-3000:]
            with MongoClient(uri) as mongo:
                runs = list(mongo[cfg.functional_results_database].functional_test_runs.find())
            assert [r["status"] for r in runs] == [storage.PASSED, storage.FAILED, storage.CANCELLED], runs
            assert [r["decision"] for r in runs[1]["reviews"]] == ["needs_attention"]
            for row in runs:
                shutil.rmtree(runner.EVIDENCE_ROOT / row["run_id"], ignore_errors=True)
                for report in reports.REPORT_ROOT.glob(f"{row['run_id']}-*"):
                    report.unlink(missing_ok=True)
        finally:
            if server:
                server.should_exit = True
                thread.join(60)
            drop(uri, cfg.mongodb_database, cfg.functional_results_database)
