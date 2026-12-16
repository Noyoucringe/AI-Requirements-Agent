"""Watching a run: the visible window and the live preview.

Real Edge, the real worker and isolated databases; inference is the loopback mock.
"""

import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import timedelta

import pytest

from backend.app.config import ROOT
from backend.functional_testing import environment, environments, runner, service, storage

from .test_functional_testing import (
    BASE,
    assert_no_credentials,
    browser,
    enabled_world,
    fixed_password,
    results,  # noqa: F401  (a fixture)
    wait_for,
)

TESTER = {"account_id": None, "name": "Test Person"}
windows_desktop = pytest.mark.skipif(
    sys.platform != "win32" or bool(environments.no_desktop()), reason="Needs an interactive Windows desktop"
)


def forget(run_id):
    shutil.rmtree(runner.EVIDENCE_ROOT / run_id, ignore_errors=True)


def edge_processes():
    """The browser processes Playwright launched (not the person's own Edge)."""
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -like '*--remote-debugging-pipe*' } | ForEach-Object { "
        "[pscustomobject]@{ pid = $_.ProcessId; command = $_.CommandLine; "
        "window = [string](Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue).MainWindowTitle } } | "
        "ConvertTo-Json -AsArray"
    )
    out = subprocess.run(["pwsh", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout or "[]")


def assert_no_browser_left():
    """A browser that was closed or killed can take a moment to be gone."""
    deadline = time.monotonic() + 15
    while (left := edge_processes()) and time.monotonic() < deadline:
        time.sleep(0.5)
    assert not left, left


def after_first_step(store, action):
    """Run ``action`` once, when the first step has passed and the browser is still busy."""
    record, done = store.add_step, []

    def add_step(run_id, step):
        record(run_id, step)
        if step["status"] == "passed" and not done:
            done.append(True)
            action(run_id)

    store.add_step = add_step


def test_the_watching_layer_reports_real_actions_masks_secrets_and_keeps_people_apart(tmp_path):
    if not (ROOT / "frontend" / "node_modules").is_dir() or not shutil.which("node"):
        pytest.skip("Needs Node and the frontend packages")
    done = subprocess.run(
        [shutil.which("node"), str(ROOT / "frontend" / "tests" / "functional-observe.mjs"), str(tmp_path)],
        cwd=ROOT / "frontend", capture_output=True, text=True, timeout=180,
    )
    assert done.returncode == 0 and "ok" in done.stdout, done.stderr[-4000:]


@browser
@windows_desktop
def test_visible_mode_opens_a_real_window_and_reports_what_it_does(results):  # noqa: F811
    store, uri = results
    run = store.create("org", "requirement_revisions", TESTER, mode="visible")
    seen = {}
    after_first_step(store, lambda run_id: seen.update(browsers=edge_processes()))
    final = runner.execute(store, run["run_id"], uri, 300, slow_mo_ms=100)
    try:
        assert final["status"] == storage.PASSED, final["summary"]
        assert final["mode"] == "visible" and final["browser"] == {"headless": False}
        assert seen["browsers"], "no browser process was found during the run"
        assert all("--headless" not in b["command"] for b in seen["browsers"])
        assert any(b["window"] for b in seen["browsers"]), seen["browsers"]
        events = store.recent_events(run["run_id"], 2000)
        clicks = [e for e in events if e["action"] == "click" and e.get("cursor") and e.get("box")]
        assert len(clicks) >= 5
        for click in clicks:  # the mouse was on what was reported as clicked
            (x, y), (left, top, width, height) = click["cursor"], click["box"]
            assert left - 2 <= x <= left + width + 2 and top - 2 <= y <= top + height + 2, click
        assert_no_browser_left()
    finally:
        forget(run["run_id"])


@browser
@pytest.mark.explicit_scope
def test_the_live_preview_shows_real_frames_and_progress_then_stops(provider_server, monkeypatch):
    password = fixed_password(monkeypatch)
    with enabled_world(provider_server[0]) as world:
        qe, project = world.user("qe"), world.ids["PA1"]
        assert [m["mode"] for m in qe.get(BASE + "/config").json()["modes"]] == ["live", "visible", "headless"]
        made = qe.post(BASE + "/plans", json={"scenario_id": "test_design", "project_id": project}).json()
        started = qe.post(f"{BASE}/plans/{made['plan_id']}/run", json={"mode": "live"})
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        frames, states = {}, []
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            state = qe.get(f"{BASE}/runs/{run_id}/live").json()
            states.append(state)
            if not state["active"]:
                break
            if state["frame"] and state["frame"] not in frames:
                picture = qe.get(f"{BASE}/runs/{run_id}/live/frame")
                if picture.status_code == 200:
                    assert picture.headers["content-type"] == "image/jpeg"
                    assert picture.headers["cache-control"] == "no-store"
                    frames[state["frame"]] = picture.content
                    assert world.user("ba").get(f"{BASE}/runs/{run_id}/live/frame").status_code == 403
                    assert world.user("ba").get(f"{BASE}/runs/{run_id}/live").status_code == 403
            time.sleep(0.5)
        try:
            run = wait_for(qe, run_id)
            assert run["status"] == storage.PASSED, run["summary"]
            assert len(set(frames.values())) >= 3 and all(f.startswith(b"\xff\xd8") for f in frames.values())
            watched = [s for s in states if s["active"] and s["action"]]
            assert {s["actor"] for s in watched if s["actor"]} >= {"quality_engineer", "reviewer"}
            assert any(s["path"].startswith("/") and s["viewport"] for s in watched)
            assert any(s["step"] and s["step"]["status"] == "running" for s in watched)
            # Every step the runner recorded was announced with the same outcome.
            events = [e for s in states for e in s["events"]] + states[-1]["events"]
            checked = {e["element"]: e["status"] for e in events if e["action"] == "assert"}
            assert checked and all(
                checked[step["title"]] == step["status"] for step in run["steps"] if step["title"] in checked
            )
            assert not states[-1]["active"] and not states[-1]["action"]
            assert qe.get(f"{BASE}/runs/{run_id}/live/frame").status_code == 404
            assert not (runner.EVIDENCE_ROOT / run_id / runner.PREVIEW).exists()
            assert password not in json.dumps(states)
            assert_no_credentials(run_id, password)
        finally:
            forget(run_id)


def test_failed_runs_keep_their_evidence_for_longer(results):  # noqa: F811
    store, _ = results
    organization = "org-" + environment.uuid4().hex
    made = {}
    for status in (storage.FAILED, storage.PASSED):
        run = store.create(organization, "onboarding", TESTER)
        folder = runner.EVIDENCE_ROOT / run["run_id"]
        folder.mkdir(parents=True)
        store.finish(run["run_id"], status, "done")
        store.runs.update_one({"run_id": run["run_id"]}, {"$set": {"finished_at": storage.now() - timedelta(days=40)}})
        made[status] = (run["run_id"], folder)
    try:
        assert runner.purge_evidence(store, organization, 30, 0, failed_days=90) == [made[storage.PASSED][0]]
        assert made[storage.FAILED][1].exists()
        assert runner.purge_evidence(store, organization, 30, 0, failed_days=35) == [made[storage.FAILED][0]]
    finally:
        for run_id, _ in made.values():
            forget(run_id)


@browser
@windows_desktop
@pytest.mark.parametrize("how", ["crash", "cancel"])
def test_a_lost_or_cancelled_browser_is_blocked_or_cancelled_and_nothing_is_left(results, how):  # noqa: F811
    store, uri = results
    run = store.create("org", "requirement_revisions", TESTER, mode="live")
    cancel = threading.Event()

    def act(run_id):
        if how == "cancel":
            store.request_stop(run_id, {"account_id": "x", "name": "Quinn"})
            cancel.set()
        else:
            for found in edge_processes():
                subprocess.run(["taskkill", "/F", "/PID", str(found["pid"])], capture_output=True)

    after_first_step(store, act)
    final = runner.execute(store, run["run_id"], uri, 300, cancel)
    try:
        expected = storage.CANCELLED if how == "cancel" else storage.BLOCKED
        assert final["status"] == expected, final["summary"]
        if how == "crash":
            assert "closed or crashed" in final["summary"]
            assert not any(s["status"] == "failed" for s in store.steps_of(run["run_id"]))
        assert store.live(run["run_id"]) == {} and not (runner.EVIDENCE_ROOT / run["run_id"] / "preview").exists()
        assert_no_browser_left()
    finally:
        forget(run["run_id"])


def test_a_restart_closes_the_run_and_removes_preview_frames(results):  # noqa: F811
    store, uri = results
    organization = "org-" + environment.uuid4().hex
    run = store.create(organization, "onboarding", TESTER, mode="live")
    run_id = run["run_id"]
    store.start(run_id, environment.target_name())
    store.set_live(run_id, frame=3, actor="super_user")
    folder = runner.EVIDENCE_ROOT / run_id
    (folder / runner.PREVIEW).mkdir(parents=True)
    (folder / runner.PREVIEW / "frame.jpg").write_bytes(b"\xff\xd8")
    try:
        service.recover(store, uri, organization)
        assert store.get(run_id)["status"] == storage.BLOCKED and store.live(run_id) == {}
        assert not (folder / runner.PREVIEW).exists()
    finally:
        forget(run_id)
