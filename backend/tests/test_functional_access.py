"""Who may see which functional test results and evidence, and what evidence may contain.

No browser starts here: finished runs are recorded directly, with evidence written to a temporary
folder. Traces are built by hand in Playwright's archive layout.
"""

import json
import zipfile

import pytest

from backend.functional_testing import router, storage
from backend.functional_testing.redaction import MASK, Redactor

from .test_functional_testing import BASE, enabled_world

PICTURE = b"\x89PNG synthetic"


def finished_run(world, project, status=storage.PASSED):
    """Record a finished run of ``project`` with one screenshot and one trace."""
    agent = world.client.app.state.functional
    requester = {"account_id": world.account_id("qe"), "name": "QE"}
    run = agent.runs.create(
        world.client.app.state.store.org_id, "onboarding", requester,
        world.ids[project] if project else None, instruction="Check onboarding",
    )
    folder = router.EVIDENCE_ROOT / run["run_id"]
    folder.mkdir(parents=True)
    (folder / "01-shot.png").write_bytes(PICTURE)
    (folder / "trace-colleague.zip").write_bytes(b"PK synthetic")
    criteria = [{"criterion_id": "ONB-AC1", "text": "A visitor sees only sign-in.", "verdict": "passed"}]
    agent.runs.finish(
        run["run_id"], status, "Recorded by the test.",
        [{"name": "01-shot.png", "bytes": len(PICTURE)}, {"name": "trace-colleague.zip", "bytes": 12}],
        criteria=criteria,
    )
    return run["run_id"]


def evidence(person, run_id, name="01-shot.png"):
    return person.get(f"{BASE}/runs/{run_id}/evidence/{name}")


@pytest.mark.explicit_scope
def test_each_role_sees_only_what_it_may_and_only_in_its_projects(provider_server, monkeypatch, tmp_path):
    monkeypatch.setattr(router, "EVIDENCE_ROOT", tmp_path)
    with enabled_world(provider_server[0]) as world:
        mine, other = finished_run(world, "PA1"), finished_run(world, "PB1", storage.FAILED)
        wide = finished_run(world, None)
        su, qe, rev, qcoe = (world.user(key) for key in ("su", "qe", "rev", "qcoe"))

        # The Super User sees everything.
        assert {r["run_id"] for r in su.get(BASE + "/runs").json()} == {mine, other, wide}
        assert evidence(su, other).content == PICTURE

        # Quality Engineer and Reviewer: their project's results and evidence, and nothing else.
        for person in (qe, rev):
            assert [r["run_id"] for r in person.get(BASE + "/runs").json()] == [mine], person.key
            assert [e["id"] for e in person.get(BASE + "/history").json()] == [mine], person.key
            assert evidence(person, mine).content == PICTURE
            assert evidence(person, mine, "trace-colleague.zip").status_code == 200
            for hidden in (other, wide):
                assert person.get(f"{BASE}/runs/{hidden}").status_code == 404, person.key
                assert evidence(person, hidden).status_code == 404, person.key
                assert evidence(person, hidden, "trace-colleague.zip").status_code == 404, person.key
            assert person.get(BASE + "/runs", params={"project_id": world.ids["PB1"]}).status_code == 404
            assert person.get(BASE + "/history", params={"project_id": world.ids["PB1"]}).status_code == 404
            report = person.get(BASE + "/report").json()
            assert [r["run_id"] for r in report["results"]] == [mine], person.key
        assert evidence(qe, mine, "..%2F..%2Fsecret").status_code in (404, 422)
        assert evidence(qe, mine, "summary.json").status_code == 404  # not in the manifest

        # The QCoE Leader: outcomes of their project, and no evidence, instruction or run record.
        report = qcoe.get(BASE + "/report")
        assert report.status_code == 200, report.text
        body = report.json()
        assert [r["run_id"] for r in body["results"]] == [mine] and body["pass_rate"] == 1.0
        assert [p["project_id"] for p in body["projects"]] == [world.ids["PA1"]]
        assert body["totals"]["passed"] == 1 and body["totals"]["failed"] == 0
        assert "01-shot" not in report.text and "Check onboarding" not in report.text
        assert qcoe.get(BASE + "/report", params={"project_id": world.ids["PB1"]}).status_code == 404
        for address in ("/runs", "/history", f"/runs/{mine}", f"/runs/{mine}/evidence/01-shot.png", "/config"):
            assert qcoe.get(BASE + address).status_code == 403, address
        assert su.get(BASE + "/report").json()["pass_rate"] == pytest.approx(2 / 3, abs=1e-3)

        # Every other role: nothing at all, without an explicit grant.
        for key in ("ba", "po", "po_b", "ou", "mem", "outsider", "ba_b", "newbie"):
            person = world.user(key)
            for address in ("/runs", "/history", "/report", f"/runs/{mine}", f"/runs/{mine}/evidence/01-shot.png"):
                assert person.get(BASE + address).status_code == 403, (key, address)

        # Reviewing: the Reviewer and the Super User, on finished results they can see.
        review = {"decision": "needs_attention", "comment": "Check the second step."}
        address = f"{BASE}/runs/{mine}/review"
        for person in (qe, qcoe, world.user("mem")):
            assert person.post(address, json=review).status_code == 403, person.key
        assert rev.post(f"{BASE}/runs/{other}/review", json=review).status_code == 404
        assert rev.post(address, json={"decision": "needs_attention"}).status_code == 422
        assert rev.post(address, json=dict(review, status="passed")).status_code == 422
        world.client.cookies.clear()
        world.client.cookies.update(rev.cookies)
        assert world.client.post(address, json=review).status_code == 403  # no CSRF
        assert rev.get(f"{BASE}/runs/{mine}").json()["can_review"] is True
        assert qe.get(f"{BASE}/runs/{mine}").json()["can_review"] is False
        assert rev.post(address, json=review).status_code == 201
        kept = qe.get(f"{BASE}/runs/{mine}").json()
        assert kept["status"] == storage.PASSED  # a review never changes the result
        assert [(r["decision"], r["name"]) for r in kept["reviews"]] == [("needs_attention", "REV")]
        assert qcoe.get(BASE + "/report").json()["results"][0]["review"]["decision"] == "needs_attention"
        assert world.count("audit_logs", {"action": "functional_test.reviewed", "resource_id": mine}) == 1

        # A Reviewer cannot plan, run or stop.
        ask = {"instruction": "Check onboarding", "project_id": world.ids["PA1"]}
        assert rev.post(BASE + "/plans", json=ask).status_code == 403
        assert rev.post(f"{BASE}/runs/{mine}/stop").status_code == 403

        # An explicit grant opens exactly what it names; withdrawing access closes it again.
        world.grant("ba", "business_analyst", "project", world.ids["PA2"], permissions=["functional_tests.read"])
        granted = finished_run(world, "PA2")
        ba = world.user("ba")
        assert [r["run_id"] for r in ba.get(BASE + "/runs").json()] == [granted]
        assert evidence(ba, mine).status_code == 404
        assert ba.post(BASE + "/plans", json=dict(ask, project_id=world.ids["PA2"])).status_code == 403


def trace_entries(secret, cookie, csrf):
    """The places Playwright records credentials in: actions, headers, bodies and snapshots."""
    action = {"type": "before", "method": "fill", "params": {"value": secret}, "title": f'Fill "{secret}"'}
    snapshot = {"type": "frame-snapshot", "snapshot": {"html": ["INPUT", {"__playwright_value_": secret}]}}
    network = {
        "type": "resource-snapshot",
        "snapshot": {
            "request": {
                "url": "http://127.0.0.1/api/auth/login",
                "headers": [{"name": "Cookie", "value": f"qcoe_session={cookie}"},
                            {"name": "X-CSRF-Token", "value": csrf}],
                "cookies": [{"name": "qcoe_session", "value": cookie}],
            },
            "response": {"headers": [{"name": "Set-Cookie", "value": f"qcoe_session={cookie}; HttpOnly; Path=/"}]},
        },
    }
    return {
        "trace.trace": (json.dumps(action) + "\n" + json.dumps(snapshot)).encode(),
        "trace.network": json.dumps(network).encode(),
        "resources/a.json": json.dumps({"password": secret, "csrf": csrf, "name": "Colleague"}).encode(),
        "resources/b.html": f"<p data-token='{csrf}'>{secret}</p>".encode(),
        "resources/c.png": b"\x89PNG\xff\x00" + cookie.encode(),
    }


def test_a_trace_is_stored_without_passwords_cookies_or_tokens(tmp_path):
    secret, cookie, csrf = "Sentinel-password-123456", "s3ssion-" + "c" * 30, "csrf-" + "d" * 30
    source, kept = tmp_path / "raw.zip", tmp_path / "trace.zip"
    with zipfile.ZipFile(source, "w") as archive:
        for name, data in trace_entries(secret, cookie, csrf).items():
            archive.writestr(name, data)
    redactor = Redactor(secret)
    redactor.trace(source, kept)
    with zipfile.ZipFile(kept) as archive:
        assert sorted(archive.namelist()) == sorted(trace_entries(secret, cookie, csrf))
        whole = b"".join(archive.read(name) for name in archive.namelist())
        for value in (secret, cookie, csrf):
            assert value.encode() not in whole, value
        assert MASK.encode() in whole and b"Colleague" in whole  # what is not secret is left readable
        action = json.loads(archive.read("trace.trace").splitlines()[0])
        assert action["params"]["value"] == MASK and action["title"] == f'Fill "{MASK}"'
    # What was learned from the trace is also removed from anything written afterwards.
    log = tmp_path / "application.log"
    log.write_text(f"session {cookie} token {csrf} at mongodb://user:pw@127.0.0.1/x\n", encoding="utf-8")
    redactor.file(log)
    assert log.read_text(encoding="utf-8") == f"session {MASK} token {MASK} at mongodb://{MASK}@127.0.0.1/x\n"


def test_a_trace_that_cannot_be_checked_is_not_kept(tmp_path):
    from backend.functional_testing.runner import RAW, keep_traces

    (tmp_path / RAW).mkdir()
    with zipfile.ZipFile(tmp_path / RAW / "trace-colleague.zip", "w") as archive:
        archive.writestr("trace.network", b"{not json: password=hunter2hunter2")
    (tmp_path / RAW / "trace-super_user.zip").write_bytes(b"cut off while being written")
    lost = keep_traces(tmp_path, Redactor("hunter2hunter2"))
    assert sorted(lost) == ["trace-colleague.zip", "trace-super_user.zip"]
    assert not (tmp_path / RAW).exists() and not list(tmp_path.glob("*.zip"))
