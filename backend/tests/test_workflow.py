import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.main import make_app

from .support import BASE, context_for, sample_files


def wait(client, sid):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        item = client.get("/api/analyses/" + sid).json()
        if item["status"] in {"completed", "failed"}:
            return item
        time.sleep(0.12)
    raise AssertionError("Analysis did not reach a terminal state")


def test_mixed_review_restart(cfg, tmp_path):
    sample_files(tmp_path)
    app = make_app(cfg)
    with TestClient(app, base_url="http://localhost") as c:
        assert c.get("/api/health/database").json()["status"] == "connected"
        assert c.post("/api/settings/test").status_code == 200
        files = [
            ("files", ("brief.docx", (tmp_path / "library.docx").read_bytes())),
            ("files", ("loans.xlsx", (tmp_path / "library.xlsx").read_bytes())),
        ]
        response = c.post(
            "/api/analyses",
            files=files,
            data={
                **context_for(c),
                "kinds": ["word", "excel"],
                "context": "Members must renew library books.",
            },
        )
        assert response.status_code == 202, response.text
        sid = response.json()["session_id"]
        info = wait(c, sid)
        assert info["status"] == "completed", info
        assert info["count"] == 1 and all(s["status"] == "extracted" for s in info["sources"])
        row = c.get("/api/requirements", params={"session_id": sid}).json()[0]
        assert {s["source_type"] for s in row["sources"]} == {"text", "word", "excel"}
        assert info["session_title"] == row["session_title"] == "Library Management System"
        other_sid = c.post(
            "/api/analyses", data={**context_for(c), "context": "Renew library books online."}
        ).json()["session_id"]
        assert wait(c, other_sid)["status"] == "completed"
        other = c.get("/api/requirements", params={"session_id": other_sid}).json()[0]
        assert (
            other["requirement_id"] != row["requirement_id"]
            and other["session_number"] == row["session_number"] == 1
        )
        rid = row["requirement_id"]
        base = "/api/requirements/" + rid
        guard = {"expected_status": "pending", "version": 1, "sequence": 1}
        assert c.post(base + "/revision", json=dict(guard, content=BASE)).status_code == 200
        guard = {"expected_status": "pending", "version": 2, "sequence": 2}
        no_reason = c.post(base + "/decision", json=dict(guard, status="rejected"))
        assert no_reason.status_code == 422
        assert c.get(base).json()["status"] == "pending"
        rejection = dict(guard, status="rejected", reason="Duplicates REQ-000001.")
        assert c.post(base + "/decision", json=rejection).status_code == 200
        rejected = c.get(base).json()
        assert rejected["rejection_reason"] == "Duplicates REQ-000001."
        assert c.get(base + "/history").json()[-1]["reason"] == "Duplicates REQ-000001."
        guard = {"expected_status": "rejected", "version": 2, "sequence": 3}
        proposed = c.post(base + "/proposal", json=dict(guard, instructions="Clarify active loans")).json()
        assert proposed["title"] == "Online loan renewal" and c.get(base).json()["title"] == BASE["title"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda _: c.post(base + "/revision", json=dict(guard, content=proposed)).status_code,
                    range(2),
                )
            )
        assert sorted(results) == [200, 409]
        latest = c.get(base).json()
        assert latest["version"] == 3 and latest["status"] == "pending" and latest["approved_at"] is None
        c.post(
            base + "/decision",
            json={"expected_status": "pending", "version": 3, "sequence": 4, "status": "approved"},
        ).raise_for_status()
        frozen = c.get(base).json()
        guard = {"expected_status": "approved", "version": 3, "sequence": 5}
        for suffix, payload in [
            ("/revision", dict(guard, content=BASE)),
            ("/proposal", dict(guard, instructions="Rewrite")),
            ("/decision", dict(guard, status="rejected", reason="Not needed.")),
        ]:
            assert c.post(base + suffix, json=payload).status_code == 409
        assert c.get(base).json() == frozen
        assert c.post(base + "/decision", json=dict(guard, status="approved")).status_code == 200
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        approved = c.get("/api/requirements?approved=true&q=online").json()
        assert len(approved) == 1 and approved[0]["requirement_id"] == rid and approved[0]["approved_at"]
        assert c.get("/api/requirements/" + other["requirement_id"]).json() == other
        assert approved[0]["session_number"] == 1
        assert [e["action"] for e in c.get(base + "/history").json()] == [
            "extracted",
            "revised",
            "rejected",
            "revised",
            "approved",
        ]
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        db = mongo[cfg.mongodb_database]
        assert db.requirement_revisions.count_documents({"requirement_id": rid}) == 5
        assert db.source_segments.count_documents({"session_id": sid}) > 3


def test_upload_and_recovery(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert c.post("/api/analyses", data={**context_for(c), "context": " "}).status_code == 422
        assert (
            c.post(
                "/api/analyses",
                files={"files": ("../escape.docx", b"hi")},
                data={**context_for(c), "kinds": "word"},
            ).status_code
            == 422
        )
        assert (
            c.post(
                "/api/analyses", files={"files": ("a.exe", b"hi")}, data={**context_for(c), "kinds": "video"}
            ).status_code
            == 415
        )
        assert (
            c.post(
                "/api/analyses",
                data={**context_for(c), "context": "hello"},
                headers={"Origin": "https://external.example"},
            ).status_code
            == 403
        )
        sid = c.post(
            "/api/analyses",
            files={"files": ("bad.docx", b"invalid")},
            data={**context_for(c), "kinds": "word"},
        ).json()["session_id"]
        assert wait(c, sid)["status"] == "failed"
        assert not c.get("/api/requirements", params={"session_id": sid}).json()
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
        # A record from an earlier version: deliberately incomplete, so validation is bypassed.
        client[cfg.mongodb_database].analysis_sessions.insert_one(
            {"session_id": "interrupted", "status": "processing"}, bypass_document_validation=True
        )
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert "interrupted" in c.get("/api/analyses/interrupted").json()["error"]


def test_upload_limits(cfg):
    small = cfg.model_copy(
        update={"max_upload_size_mb": 1, "max_total_upload_size_mb": 2, "max_files_per_analysis": 2}
    )
    with TestClient(make_app(small), base_url="http://localhost") as c:
        file = ("files", ("loans.csv", b"a" * (1024**2 + 1)))
        assert (
            c.post("/api/analyses", files=[file], data={**context_for(c), "kinds": "excel"}).status_code
            == 413
        )
        entries = [("files", (f"file{i}.csv", b"a")) for i in range(3)]
        assert (
            c.post(
                "/api/analyses", files=entries, data={**context_for(c), "kinds": ["excel"] * 3}
            ).status_code
            == 400
        )
        assert c.get("/api/analyses").json() == []


def test_private_key_required_before_staging(cfg):
    cloud = cfg.model_copy(
        update={
            "llm_base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
            "llm_provider": "gemini",
        }
    )
    with TestClient(make_app(cloud), base_url="http://localhost") as c:
        for response in [
            c.post("/api/settings/test"),
            c.post("/api/analyses", data={**context_for(c), "context": "Synthetic input."}),
        ]:
            assert response.status_code == 503 and "LLM_API_KEY" in response.json()["detail"]
        assert not c.get("/api/settings").json()["configured"]
        assert c.get("/api/analyses").json() == []


def test_legacy_backfill(cfg):
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        db = mongo[cfg.mongodb_database]
        db.analysis_sessions.insert_one({"session_id": "old", "status": "completed"})
        for i in [2, 1]:
            db.requirements.insert_one(
                {
                    "session_id": "old",
                    "requirement_id": f"REQ-{i:06d}",
                    "created_at": i,
                    "title": "Legacy project",
                }
            )
        for _ in range(2):
            with TestClient(make_app(cfg), base_url="http://localhost") as client:
                assert client.get("/api/analyses/old").json()["session_title"] == "Legacy project"
                for i in [1, 2]:
                    assert client.get(f"/api/requirements/REQ-{i:06d}").json()["session_number"] == i


def test_deletion_cleanup_and_isolation(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        ids = []
        for _ in range(2):
            sid = c.post(
                "/api/analyses", data={**context_for(c), "context": "Renew library books online."}
            ).json()["session_id"]
            assert wait(c, sid)["status"] == "completed"
            ids.append(sid)
        rows = [c.get("/api/requirements", params={"session_id": sid}).json()[0] for sid in ids]
        rid = rows[0]["requirement_id"]
        assert c.delete("/api/requirements/" + rid).status_code == 200
        assert c.delete("/api/requirements/" + rid).status_code == 200
        # The generated count is kept; current counts come from the remaining requirements.
        info = c.get("/api/analyses/" + ids[0]).json()
        assert info["count"] == info["generated_count"] == 1
        assert info["evaluated_count"] + info["unevaluated_count"] == 0
        assert c.get("/api/requirements/" + rows[1]["requirement_id"]).json() == rows[1]
        assert c.delete("/api/analyses/" + ids[0]).status_code == 200
        assert c.delete("/api/analyses/" + ids[0]).status_code == 200
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            db = mongo[cfg.mongodb_database]
            for name in ("analysis_sessions", "requirements", "sources", "source_segments"):
                assert db[name].count_documents({"session_id": ids[0]}) == 0
            assert db.requirement_revisions.count_documents({"requirement_id": rid}) == 0
            owner = db.analysis_sessions.find_one({"session_id": ids[1]})
            db.analysis_sessions.insert_one(
                {k: owner[k] for k in ("organization_id", "project_id", "feature_id", "release_id")}
                | {"session_id": "active", "status": "processing"},
                bypass_document_validation=True,
            )
        assert c.delete("/api/analyses/active").status_code == 409
        assert c.delete("/api/analyses/" + ids[1]).status_code == 200


def test_rejected_approval_and_deleted_id_not_reused(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:

        def create():
            sid = c.post(
                "/api/analyses", data={**context_for(c), "context": "Renew library books online."}
            ).json()["session_id"]
            assert wait(c, sid)["status"] == "completed"
            return c.get("/api/requirements", params={"session_id": sid}).json()[0]

        row = create()
        base = "/api/requirements/" + row["requirement_id"]
        c.post(
            base + "/decision",
            json={
                "version": 1, "sequence": 1, "expected_status": "pending",
                "status": "rejected", "reason": "Not needed.",
            },
        ).raise_for_status()
        result = c.post(
            base + "/decision",
            json={"version": 1, "sequence": 2, "expected_status": "rejected", "status": "approved"},
        )
        assert c.get(base).json()["rejection_reason"] is None
        assert result.json()["requirement_id"] == row["requirement_id"]
        assert c.get(base + "/history").status_code == 200
        c.delete(base).raise_for_status()
        newer = create()
        assert int(newer["requirement_id"][4:]) > int(row["requirement_id"][4:])
        assert c.get(base).status_code == 404
