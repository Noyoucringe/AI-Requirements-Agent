import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pymongo import AsyncMongoClient, MongoClient
from pymongo.errors import WriteError

from backend import check_database, reset_workspace
from backend.app import schema
from backend.app.auth import hash_password
from backend.app.integrity import check
from backend.app.main import make_app

from .support import context_for, map_legacy_access
from .test_workflow import wait

TEXT = {"context": "Members must be able to renew library loans online."}


def mongo(cfg):
    return MongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True)


def integrity(cfg, name=None):
    async def run():
        client = AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True)
        try:
            return await check(client[name or cfg.mongodb_database])
        finally:
            await client.close()

    return asyncio.run(run())


def analyze(c, context=None):
    sid = c.post("/api/analyses", data={**(context or context_for(c)), **TEXT}).json()["session_id"]
    assert wait(c, sid)["status"] == "completed"
    return sid, c.get("/api/requirements", params={"session_id": sid}).json()


@pytest.fixture
def spare(cfg):
    """A second disposable database name, dropped afterwards."""
    name = "requirements_studio_test_" + uuid4().hex
    yield name
    with mongo(cfg) as client:
        assert name.startswith("requirements_studio_test_")
        client.drop_database(name)


def test_initialization_is_idempotent_and_complete(cfg):
    for _ in range(2):
        with TestClient(make_app(cfg), base_url="http://localhost") as c:
            org = c.get("/api/workspace").json()
            assert org["name"] == cfg.workspace_name and org["status"] == "active"
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        assert db.organizations.count_documents({}) == 1
        assert db.organizations.find_one()["organization_id"] == org["organization_id"]
        assert db.schema_metadata.find_one({"_id": "schema"})["version"] == schema.SCHEMA_VERSION
        for name, specs in schema.INDEXES.items():
            present = db[name].index_information()
            assert {n for n, _, _ in specs} <= set(present), name
        options = {c["name"]: c["options"] for c in db.list_collections()}
        assert all(options[n].get("validator") for n in schema.VALIDATORS)
    report = integrity(cfg)
    assert report["ok"], report
    # An empty workspace: nothing is seeded.
    assert report["counts"]["projects"] == 0 and report["counts"]["requirements"] == 0


def test_superseded_indexes_are_replaced(cfg):
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        db.requirements.create_index("status")
        db.projects.create_index("normalized_name", unique=True)
        db.requirements.create_index("requirement_id", unique=True)
    with TestClient(make_app(cfg), base_url="http://localhost"):
        pass
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        assert "status_1" not in db.requirements.index_information()
        assert "normalized_name_1" not in db.projects.index_information()
        assert "requirement_id_unique" in db.requirements.index_information()


def test_ownership_hierarchy_and_validation(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        org = c.get("/api/workspace").json()["organization_id"]
        a = context_for(c)
        b = c.post("/api/catalog/projects", json={"name": "Second"}).json()
        b_release = c.post("/api/catalog/releases", json={"name": "R1", "project_id": b["project_id"]}).json()
        # Features and releases must share the selected project.
        mixed = dict(a, release_id=b_release["release_id"])
        assert c.post("/api/analyses", data={**mixed, **TEXT}).status_code == 422
        assert c.post("/api/catalog/features", json={"name": "X", "project_id": "PROJECT-missing"}).status_code == 422
        # Ownership is assigned by the server; a client-sent organization is rejected.
        assert c.post("/api/catalog/projects", json={"name": "Z", "organization_id": "ORG-x"}).status_code == 422
        # Scoped uniqueness: the same feature name is allowed in another project only.
        name = {"name": "Loans"}
        assert c.post("/api/catalog/features", json=dict(name, project_id=a["project_id"])).status_code == 201
        assert c.post("/api/catalog/features", json=dict(name, project_id=a["project_id"])).status_code == 409
        assert c.post("/api/catalog/features", json=dict(name, project_id=b["project_id"])).status_code == 201
        # One feature analyzed in two releases.
        r2 = c.post("/api/catalog/releases", json={"name": "Second release", "project_id": a["project_id"]}).json()
        _, first = analyze(c, a)
        _, second = analyze(c, dict(a, release_id=r2["release_id"]))
        assert first[0]["release_id"] != second[0]["release_id"]
        sid = first[0]["session_id"]
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        assert {p["organization_id"] for p in db.projects.find()} == {org}
        session = db.analysis_sessions.find_one({"session_id": sid})
        assert session["organization_id"] == org and session["completed_at"] and session["generated_count"] == 1
        assert "api_key" not in json.dumps(session["configuration"], default=str)
        row = db.requirements.find_one({"session_id": sid})
        assert row["organization_id"] == org
        assert all(row[k] == session[k] for k in ("project_id", "feature_id", "release_id"))
        with pytest.raises(WriteError):
            db.requirements.insert_one({"requirement_id": "REQ-1", "status": "done"})
        with pytest.raises(WriteError):
            db.requirements.update_one({"session_id": sid}, {"$set": {"status": "archived"}})
    assert integrity(cfg)["ok"]


def test_dashboard_counts_use_completed_analyses_only(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert c.get("/api/catalog/projects").json() == []
        ctx = context_for(c)
        _, rows = analyze(c, ctx)
        rid = rows[0]["requirement_id"]
        # A requirement written by an analysis that is still saving must not be counted.
        with mongo(cfg) as client:
            db = client[cfg.mongodb_database]
            session = db.analysis_sessions.find_one({"session_id": rows[0]["session_id"]})
            unfinished = {k: v for k, v in session.items() if k != "_id"}
            unfinished.update(session_id="SESSION-saving", status="processing")
            db.analysis_sessions.insert_one(unfinished)
            partial = db.requirements.find_one({"requirement_id": rid})
            partial.pop("_id")
            db.requirements.insert_one(
                dict(partial, requirement_id="REQ-999999", session_id="SESSION-saving", session_number=1)
            )
        project = c.get("/api/catalog/projects").json()[0]["counts"]
        assert project["total"] == project["pending"] + project["approved"] + project["rejected"] == 1
        assert project["active"] == 1 and project["analyses"] == 1
        assert project["features"] == 1 and project["releases"] == 1
        feature = c.get("/api/catalog/features", params={"project_id": ctx["project_id"]}).json()[0]
        assert feature["counts"]["total"] == 1
        c.post(
            f"/api/requirements/{rid}/decision",
            json={"version": 1, "sequence": 1, "expected_status": "pending", "status": "approved"},
        ).raise_for_status()
        counts = c.get("/api/catalog/projects").json()[0]["counts"]
        assert (counts["approved"], counts["pending"], counts["total"]) == (1, 0, 1)
        report = integrity(cfg)
        assert any("not completed" in f["check"] for f in report["findings"])
        with mongo(cfg) as client:
            db = client[cfg.mongodb_database]
            db.requirements.delete_one({"requirement_id": "REQ-999999"})
            db.analysis_sessions.delete_one({"session_id": "SESSION-saving"})
        c.delete(f"/api/requirements/{rid}").raise_for_status()
        counts = c.get("/api/catalog/projects").json()[0]["counts"]
        assert counts["total"] == 0 and counts["analyses"] == 1


def test_history_actor_freezing_and_bounded_embedding(cfg):
    cfg = cfg.model_copy(update={"auth_required": True})
    email, password = "reviewer@example.test", "a long synthetic password"
    with mongo(cfg) as client:
        client[cfg.mongodb_database].accounts.insert_one(
            {"_id": email, "name": "Reviewer", "password_hash": hash_password(password)}
        )
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        map_legacy_access(cfg, email)
        csrf = c.post("/api/auth/login", json={"email": email, "password": password}).json()["csrf"]
        c.headers["X-CSRF-Token"] = csrf
        _, rows = analyze(c)
        rid = rows[0]["requirement_id"]
        base = f"/api/requirements/{rid}"
        guard = {"version": 1, "sequence": 1, "expected_status": "pending"}
        for _ in range(schema.EMBEDDED_HISTORY_LIMIT + 4):
            c.post(base + "/reevaluation", json=guard).raise_for_status()
            guard = dict(guard, sequence=guard["sequence"] + 1)
        approved = c.post(base + "/decision", json=dict(guard, status="approved")).json()
        assert approved["approved_by"] == email and approved["approved_at"]
        guard = dict(guard, sequence=guard["sequence"] + 1, expected_status="approved")
        assert c.post(base + "/decision", json=dict(guard, status="rejected", reason="Not needed.")).status_code == 409
        content = {k: rows[0][k] for k in ("title", "description", "acceptance_criteria", "clarification_notes")}
        assert c.post(base + "/revision", json=dict(guard, content=content)).status_code == 409
        events = c.get(base + "/history").json()
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert len(events) == schema.EMBEDDED_HISTORY_LIMIT + 6
    assert events[-1]["action"] == "approved" and events[-1]["actor"] == email
    assert events[0]["action"] == "extracted" and events[0]["status"] == "pending"
    assert {e["action"] for e in events[1:-1]} == {"reevaluated"}
    assert all(e["evaluation"]["content_version"] == e["version"] for e in events)
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        assert len(db.requirements.find_one({"requirement_id": rid})["history"]) == schema.EMBEDDED_HISTORY_LIMIT
        # An event that only exists embedded (mirror write lost) is still served and repaired.
        db.requirement_revisions.delete_one({"requirement_id": rid, "sequence": len(events)})
    with TestClient(make_app(cfg.model_copy(update={"auth_required": False})), base_url="http://localhost") as c:
        assert len(c.get(f"/api/requirements/{rid}/history").json()) == len(events)


def test_integrity_detects_orphans(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid, rows = analyze(c)
    assert integrity(cfg)["ok"]
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        db.requirement_revisions.insert_one(
            {"requirement_id": "REQ-000777", "sequence": 1, "version": 1, "action": "extracted", "at": datetime.now(UTC)}
        )
        segment = db.source_segments.find_one({"session_id": sid})
        orphan = {k: v for k, v in segment.items() if k != "_id"}
        db.source_segments.insert_one(dict(orphan, segment_id="SOURCE-gone.1", source_id="SOURCE-gone"))
        db.features.update_one({}, {"$set": {"project_id": "PROJECT-gone"}})
        db.requirements.update_one({"session_id": sid}, {"$set": {"sources": [{"segment_id": "SOURCE-x.1", "quote": "q"}]}})
    report = integrity(cfg)
    checks = {f["check"]: f for f in report["findings"]}
    assert not report["ok"]
    assert checks["revisions whose requirement does not exist"]["examples"] == ["REQ-000777"]
    assert "source segments whose source does not exist" in checks
    assert "features whose project does not exist" in checks
    assert "analyses with an invalid project, feature or release" in checks
    assert checks["requirements citing evidence outside their analysis"]["examples"] == [rows[0]["requirement_id"]]
    # The report carries identifiers and counts only.
    assert "Members must" not in json.dumps(report, default=str)
    assert check_database.main([], cfg) == 1


def seed(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        c.put("/api/settings", json={"provider": "lmstudio", "model": "model-b", "beam_size": 3, "vad_filter": False}).raise_for_status()
        org = c.get("/api/workspace").json()
        sid, rows = analyze(c)
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        db.accounts.insert_one({"_id": "owner@example.test", "name": "Owner", "password_hash": hash_password("x" * 16)})
        db.auth_sessions.insert_one(
            {"_id": "digest", "email": "owner@example.test", "csrf": "c", "created_at": datetime.now(UTC), "expires_at": datetime.now(UTC)}
        )
        counter = db.counters.find_one({"_id": "requirements"})["value"]
    return org, counter, rows


def test_reset_dry_run_and_refusals(cfg, tmp_path, capsys):
    seed(cfg)
    with mongo(cfg) as client:
        before = {n: client[cfg.mongodb_database][n].count_documents({}) for n in schema.COLLECTIONS}
    assert reset_workspace.main([], cfg) == 0
    out = capsys.readouterr().out
    assert cfg.mongodb_database in out and "Dry run" in out and "requirements" in out
    assert reset_workspace.main(["--apply", "--confirm", "wrong", "--backup-dir", str(tmp_path)], cfg) == 2
    assert reset_workspace.main(["--apply", "--confirm", cfg.mongodb_database], cfg) == 2
    inside = str(reset_workspace.ROOT / ".studio" / "backups")
    assert reset_workspace.main(["--apply", "--confirm", cfg.mongodb_database, "--backup-dir", inside], cfg) == 2
    assert reset_workspace.main(["--reset-counter", "--apply", "--confirm", cfg.mongodb_database, "--backup-dir", str(tmp_path)], cfg) == 2
    remote = cfg.model_copy(update={"mongodb_uri": type(cfg.mongodb_uri)("mongodb://db.example.com:27017")})
    assert reset_workspace.main([], remote) == 2
    with TestClient(make_app(cfg), base_url="http://localhost"):
        # The running worker holds the database lock.
        assert reset_workspace.main(["--apply", "--confirm", cfg.mongodb_database, "--backup-dir", str(tmp_path)], cfg) == 2
    with mongo(cfg) as client:
        after = {n: client[cfg.mongodb_database][n].count_documents({}) for n in schema.COLLECTIONS}
    assert before == after
    assert not any(tmp_path.iterdir())


def test_reset_apply_backs_up_clears_and_preserves(cfg, tmp_path, spare):
    org, counter, rows = seed(cfg)
    args = ["--apply", "--confirm", cfg.mongodb_database, "--backup-dir", str(tmp_path)]
    assert reset_workspace.main(args, cfg) == 0
    backup = next(tmp_path.iterdir())
    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["collections"]["requirements"]["documents"] == len(rows)
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        for name in (*schema.WORKSPACE_DATA, "auth_sessions"):
            assert db[name].count_documents({}) == 0, name
        assert db.accounts.count_documents({}) == 1
        assert db.organizations.find_one()["organization_id"] == org["organization_id"]
        assert db.preferences.find_one({"_id": "active"})["models"]["lmstudio"] == "model-b"
        assert db.counters.find_one({"_id": "requirements"})["value"] == counter
    assert integrity(cfg)["ok"]
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert c.get("/api/catalog/projects").json() == []
        # Requirement and analysis listings exist only within a project.
        assert c.get("/api/analyses").status_code == 422
        assert c.get("/api/requirements").status_code == 422
        assert c.get("/api/settings").json()["model"] == "model-b"
        _, fresh = analyze(c)
        # IDs are never reissued after a reset.
        assert int(fresh[0]["requirement_id"][4:]) > counter
    # The verified backup restores into an empty database only.
    restore = ["--restore", str(backup), "--target", spare, "--confirm", spare]
    assert reset_workspace.main(restore, cfg) == 0
    assert reset_workspace.main(restore, cfg) == 2
    with mongo(cfg) as client:
        assert client[spare].requirements.count_documents({}) == len(rows)


def test_new_database_workspace(cfg, spare):
    org, counter, _ = seed(cfg)
    with mongo(cfg) as client:
        before = client[cfg.mongodb_database].requirements.count_documents({})
    args = ["--new-database", spare, "--confirm", cfg.mongodb_database]
    assert reset_workspace.main(args, cfg) == 0
    assert reset_workspace.main(args, cfg) == 2  # target now has data
    fresh = cfg.model_copy(update={"mongodb_database": spare})
    with mongo(cfg) as client:
        assert client[cfg.mongodb_database].requirements.count_documents({}) == before
        db = client[spare]
        assert db.auth_sessions.count_documents({}) == 0
        assert db.accounts.count_documents({}) == 1
        assert db.counters.find_one({"_id": "requirements"})["value"] == counter
    assert integrity(fresh)["ok"]
    with TestClient(make_app(fresh), base_url="http://localhost") as c:
        assert c.get("/api/workspace").json()["organization_id"] == org["organization_id"]
        assert c.get("/api/catalog/projects").json() == []
        assert c.get("/api/analyses").status_code == 422
        ctx = context_for(c)
        _, rows = analyze(c, ctx)
        assert rows[0]["project_id"] == ctx["project_id"]
        rid = rows[0]["requirement_id"]
        guard = {"version": 1, "sequence": 1, "expected_status": "pending"}
        c.post(f"/api/requirements/{rid}/reevaluation", json=guard).raise_for_status()
        c.post(f"/api/requirements/{rid}/decision", json=dict(guard, sequence=2, status="approved")).raise_for_status()
    assert integrity(fresh)["ok"]


def test_legacy_records_are_migrated_additively(cfg):
    with mongo(cfg) as client:
        db = client[cfg.mongodb_database]
        db.analysis_sessions.insert_one({"session_id": "old", "status": "completed", "count": 2})
        db.requirements.insert_one(
            {"requirement_id": "REQ-000005", "session_id": "old", "title": "Old", "version": 3, "status": "approved"}
        )
    for _ in range(2):
        with TestClient(make_app(cfg), base_url="http://localhost") as c:
            row = c.get("/api/requirements/REQ-000005").json()
            org = c.get("/api/workspace").json()["organization_id"]
    assert row["status"] == "approved" and row["version"] == 3 and row["title"] == "Old"
    assert row["evaluation"]["evaluation_status"] == "required" and row["evaluation"]["content_version"] == 3
    assert row["organization_id"] == org and row["project_id"]
    with mongo(cfg) as client:
        session = client[cfg.mongodb_database].analysis_sessions.find_one({"session_id": "old"})
        assert session["generated_count"] == 2 and session["organization_id"] == org
        assert "evaluations" in client[cfg.mongodb_database].schema_metadata.find_one()["migrations"]
