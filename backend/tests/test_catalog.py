from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.main import make_app

from .support import context_for
from .test_workflow import wait


def test_management_mapping_filters_counts(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        ctx = context_for(c)
        assert c.post("/api/catalog/projects", json={"name": " TEST   project "}).status_code == 409
        for kind in ("features", "releases"):
            assert (
                c.post(
                    "/api/catalog/" + kind, json={"name": kind.upper(), "project_id": ctx["project_id"]}
                ).status_code
                == 409
            )
        second = c.post("/api/catalog/projects", json={"name": "Other"}).json()["project_id"]
        assert c.post("/api/analyses", data={"context": "renew books"}).status_code == 422
        assert (
            c.post("/api/analyses", data={**ctx, "project_id": second, "context": "renew books"}).status_code
            == 422
        )
        ids = []
        for _ in range(2):
            sid = c.post("/api/analyses", data={**ctx, "context": "renew books"}).json()["session_id"]
            assert wait(c, sid)["status"] == "completed"
            ids.append(sid)
        release = c.post(
            "/api/catalog/releases", json={"name": "v2", "project_id": ctx["project_id"]}
        ).json()["release_id"]
        sid = c.post("/api/analyses", data={**ctx, "release_id": release, "context": "renew books"}).json()[
            "session_id"
        ]
        assert wait(c, sid)["status"] == "completed"
        assert len(c.get("/api/requirements", params=ctx).json()) == 2
        assert len(c.get("/api/analyses", params=ctx).json()) == 2
        rows = c.get("/api/requirements", params={"project_id": ctx["project_id"]}).json()
        assert len(rows) == len({r["requirement_id"] for r in rows}) == 3
        row = rows[0]
        assert all(row[k] == (release if k == "release_id" else ctx[k]) for k in ctx)
        base = "/api/requirements/" + row["requirement_id"]
        guard = {"version": 1, "sequence": 1, "expected_status": "pending"}
        c.post(base + "/decision", json={**guard, "status": "approved"}).raise_for_status()
        assert (
            c.post(
                base + "/decision",
                json={**guard, "sequence": 2, "expected_status": "approved", "status": "rejected", "reason": "Out of scope."},
            ).status_code
            == 409
        )
        stats = c.get("/api/catalog/projects/" + ctx["project_id"]).json()
        assert stats["name"] == "Test Project"
        project = next(
            p for p in c.get("/api/catalog/projects").json() if p["project_id"] == ctx["project_id"]
        )
        assert project["counts"] == dict(
            total=3,
            pending=2,
            approved=1,
            rejected=0,
            features=1,
            releases=2,
            analyses=3,
            failed=0,
            active=0,
        )
        for kind, key in (("projects", "project_id"), ("features", "feature_id"), ("releases", "release_id")):
            updated = c.put(
                "/api/catalog/" + kind + "/" + ctx[key], json={"name": "Renamed", "description": "Updated"}
            ).json()
            assert updated[key] == ctx[key]
        c.delete("/api/analyses/" + ids[0]).raise_for_status()
        c.delete(base).raise_for_status()
        assert c.get("/api/catalog/features", params={"project_id": ctx["project_id"]}).json()
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert len(c.get("/api/requirements", params={"project_id": ctx["project_id"]}).json()) == 1
        assert c.get("/api/catalog/projects/" + ctx["project_id"]).json()["name"] == "Renamed"


def test_legacy_context_idempotency_and_orphans(cfg):
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        db = mongo[cfg.mongodb_database]
        db.analysis_sessions.insert_one({"session_id": "old", "status": "completed"})
        db.requirements.insert_one(
            {
                "requirement_id": "REQ-000042",
                "session_id": "old",
                "title": "Old",
                "status": "approved",
                "version": 7,
                "sources": [{"original_text": "keep"}],
                "history": [],
            }
        )
        db.requirements.insert_one(
            {"requirement_id": "REQ-000043", "session_id": "missing", "title": "Orphan"}
        )
        db.counters.insert_one({"_id": "requirements", "value": 99})
    before = None
    for _ in range(2):
        with TestClient(make_app(cfg), base_url="http://localhost") as c:
            row = c.get("/api/requirements/REQ-000042").json()
            assert row["version"] == 7 and row["status"] == "approved"
            assert row["sources"] == [{"original_text": "keep"}]
            if before:
                assert row == before
            before = row
            assert c.get("/api/catalog/migration").json()["unmapped_requirements"] == 1
            assert len(c.get("/api/catalog/projects").json()) == 1
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        assert mongo[cfg.mongodb_database].counters.find_one({"_id": "requirements"})["value"] == 99

def test_individual_catalog_deletion_requires_exact_project_name(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as client:
        ctx = context_for(client)
        project = "/api/catalog/projects/" + ctx["project_id"]
        name = client.get(project).json()["name"]
        sid = client.post("/api/analyses", data={**ctx, "context": "renew books"}).json()["session_id"]
        assert wait(client, sid)["status"] == "completed"
        other = client.post("/api/catalog/projects", json={"name": "Other"}).json()["project_id"]
        for kind, key in (("features", "feature_id"), ("releases", "release_id"), ("projects", "project_id")):
            url = "/api/catalog/" + kind + "/" + ctx[key]
            assert client.request("DELETE", url, json={"project_name": name + " "}).status_code == 422
            assert client.get(url).status_code == 200
            client.request("DELETE", url, json={"project_name": name}).raise_for_status()
            assert client.get(url).status_code == 404
            if kind != "projects":
                assert client.get(project).status_code == 200
            if kind == "features":
                assert client.get("/api/catalog/releases/" + ctx["release_id"]).status_code == 200
                assert client.get("/api/analyses/" + sid, params={"project_id": ctx["project_id"]}).status_code == 404
        assert client.get("/api/catalog/projects/" + other).status_code == 200
