"""The explicit RBAC data mapping: dry run, apply, idempotency, preservation and its guards.

Everything runs against an isolated ``requirements_studio_test_`` database shaped like a workspace
from before memberships existed: password accounts with no memberships, a project, an analysis,
requirements, revisions and source embeddings.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pymongo import AsyncMongoClient, MongoClient

from backend import migrate_rbac
from backend.app.auth import hash_password
from backend.app.integrity import check
from backend.app.main import make_app
from backend.app.models import Problem
from backend.app.rbac import migration
from backend.tests.rbac_world import PASSWORD, analyze, settings
from backend.tests.support import activate

pytestmark = pytest.mark.explicit_scope

ADMIN, OTHER_ADMIN, MEMBER = "legacy-admin@example.test", "legacy-admin2@example.test", "legacy-member@example.test"
DATA = ("requirements", "requirement_revisions", "analysis_sessions", "source_embeddings", "projects", "features", "releases")


class Legacy:
    def __init__(self, cfg):
        self.cfg = cfg

    def mongo(self):
        return MongoClient(self.cfg.mongodb_uri.get_secret_value(), tz_aware=True)

    def snapshot(self):
        with self.mongo() as client:
            db = client[self.cfg.mongodb_database]
            return {
                name: [
                    {k: v for k, v in row.items() if k not in {"portfolio_id", "legacy_unassigned", "lifecycle_status", "context", "created_by"}}
                    for row in db[name].find({}).sort("_id")
                ]
                for name in DATA
            }

    def rows(self, collection, query=None):
        with self.mongo() as client:
            return list(client[self.cfg.mongodb_database][collection].find(query or {}))

    def run(self, work):
        async def go():
            client = AsyncMongoClient(self.cfg.mongodb_uri.get_secret_value(), tz_aware=True)
            try:
                return await work(client[self.cfg.mongodb_database])
            finally:
                await client.close()

        return asyncio.run(go())

    def org(self):
        return self.rows("organizations")[0]["organization_id"]


@pytest.fixture
def legacy(provider_server):
    """A workspace as it was before memberships: content owned by a member, no role records."""
    cfg = settings(provider_server[0])
    open_cfg = cfg.model_copy(update={"auth_required": False})
    digest = hash_password(PASSWORD)
    now = datetime.now(UTC)
    try:
        with TestClient(make_app(open_cfg), base_url="http://localhost") as c:
            project = c.post("/api/catalog/projects", json={"name": "Legacy library"}).json()["project_id"]
            activate(c, project)
            ctx = {"project_id": project}
            for kind, key in (("features", "feature_id"), ("releases", "release_id")):
                ctx[key] = c.post(f"/api/catalog/{kind}", json={"name": kind, "project_id": project}).json()[key]

            class Operator:  # the local operator drives the content, as it did before accounts existed
                def post(self, url, **kw):
                    return c.post(url, **kw)

                def get(self, url, **kw):
                    return c.get(url, **kw)

            analyze(Operator(), ctx)
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].accounts.insert_many(
                [
                    {"_id": email, "name": email.split("@")[0], "password_hash": digest, "role": role, "created_at": now, "updated_at": now}
                    for email, role in ((ADMIN, "administrator"), (OTHER_ADMIN, "administrator"), (MEMBER, "member"))
                ]
            )
        with TestClient(make_app(cfg), base_url="http://localhost"):
            pass  # start once: stable account identifiers are assigned
        harness = Legacy(cfg)
        owner = harness.rows("accounts", {"_id": MEMBER})[0]["account_id"]
        with harness.mongo() as mongo:
            mongo[cfg.mongodb_database].projects.update_one({"project_id": project}, {"$set": {"owner_account_id": owner}})
        harness.project = project
        yield harness
    finally:
        assert cfg.mongodb_database.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(cfg.mongodb_database)


def sign_in(client, email):
    answer = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    client.headers["X-CSRF-Token"] = answer.json()["csrf"]


def test_legacy_accounts_have_no_access_until_the_mapping_runs(legacy):
    with TestClient(make_app(legacy.cfg), base_url="http://localhost") as c:
        for email in (ADMIN, MEMBER):
            sign_in(c, email)
            me = c.get("/api/access/me").json()
            assert me["pending_access"] is True and me["migration_required"] is True
            assert c.get("/api/catalog/projects").json() == []
            assert c.put("/api/settings", json={}).status_code == 403
    assert legacy.rows("memberships") == []


def test_a_dry_run_changes_nothing_and_apply_needs_explicit_confirmation(legacy, tmp_path, capsys):
    before = legacy.snapshot()
    assert migrate_rbac.main(["--super-user", ADMIN], cfg=legacy.cfg) == 0
    assert "Nothing was changed" in capsys.readouterr().out
    assert legacy.rows("memberships") == [] and legacy.snapshot() == before
    name = legacy.cfg.mongodb_database
    # Each guard refuses on its own: no confirmation, no backup directory, no named Super User.
    assert migrate_rbac.main(["--apply", "--backup-dir", str(tmp_path), "--super-user", ADMIN], cfg=legacy.cfg) == 2
    assert migrate_rbac.main(["--apply", "--confirm", name, "--super-user", ADMIN], cfg=legacy.cfg) == 2
    assert migrate_rbac.main(["--apply", "--confirm", name, "--backup-dir", str(tmp_path)], cfg=legacy.cfg) == 2
    assert migrate_rbac.main(["--apply", "--confirm", "wrong", "--backup-dir", str(tmp_path), "--super-user", ADMIN], cfg=legacy.cfg) == 2
    assert legacy.rows("memberships") == [] and legacy.snapshot() == before


def test_apply_maps_roles_preserves_content_and_is_idempotent(legacy, tmp_path, capsys):
    before = legacy.snapshot()
    assert before["requirements"] and before["requirement_revisions"] and before["analysis_sessions"]
    name = legacy.cfg.mongodb_database
    argv = ["--apply", "--confirm", name, "--backup-dir", str(tmp_path), "--super-user", ADMIN]
    assert migrate_rbac.main(argv, cfg=legacy.cfg) == 0
    out = capsys.readouterr().out
    assert "Verified backup written" in out and "Integrity: ok" in out
    assert any(tmp_path.iterdir())

    accounts = {a["_id"]: a["account_id"] for a in legacy.rows("accounts")}
    held = {(m["account_id"], m["scope_type"]): m for m in legacy.rows("memberships")}
    org = legacy.org()
    assert held[(accounts[ADMIN], "organization")]["role_id"] == "organization_super_user"
    # An administrator who was not designated is never silently promoted.
    assert held[(accounts[OTHER_ADMIN], "organization")]["role_id"] == "organization_user"
    assert not held[(accounts[OTHER_ADMIN], "organization")]["permissions"]
    owner = held[(accounts[MEMBER], "project")]
    assert owner["role_id"] == "business_analyst" and owner["scope_id"] == legacy.project
    assert {"requirements.approve", "projects.update"} <= set(owner["permissions"])
    assert (accounts[MEMBER], "organization") not in held and held[(accounts[ADMIN], "organization")]["scope_id"] == org

    # Existing requirements, revisions, analyses, embeddings and catalog rows are untouched.
    assert legacy.snapshot() == before
    project = legacy.rows("projects")[0]
    assert project["portfolio_id"] is None and project["legacy_unassigned"] is True and project["lifecycle_status"] == "active"

    # Running again creates nothing and changes nothing.
    count = len(legacy.rows("memberships"))
    again = legacy.run(lambda db: migration.apply(db, org, [ADMIN]))
    assert again["memberships_created"] == 0
    assert len(legacy.rows("memberships")) == count and legacy.snapshot() == before
    report = legacy.run(check)
    assert report["ok"], report["findings"]

    # The mapped people can actually work: the owner keeps approval rights, the other admin sees nothing.
    with TestClient(make_app(legacy.cfg), base_url="http://localhost") as c:
        sign_in(c, MEMBER)
        assert c.get("/api/access/me").json()["pending_access"] is False
        rows = c.get("/api/requirements", params={"project_id": legacy.project}).json()
        rid = rows[0]["requirement_id"]
        decided = c.post(
            f"/api/requirements/{rid}/decision",
            params={"project_id": legacy.project},
            json={"version": 1, "sequence": 1, "expected_status": "pending", "status": "approved"},
        )
        assert decided.status_code == 200, decided.text
        sign_in(c, OTHER_ADMIN)
        assert c.get("/api/catalog/projects").json() == []
        sign_in(c, ADMIN)
        assert [p["project_id"] for p in c.get("/api/catalog/projects").json()] == [legacy.project]
        assert c.put("/api/settings", json={}).status_code != 403


def test_the_mapping_refuses_to_leave_the_organization_without_a_super_user(legacy):
    org = legacy.org()
    for names, status in (([], 409), (["nobody@example.test"], 422)):
        with pytest.raises(Problem) as refused:
            legacy.run(lambda db, names=names: migration.apply(db, org, names))
        assert refused.value.code == status
    # A refusal writes nothing: no memberships and no completion marker.
    assert legacy.rows("memberships") == []
    meta = legacy.rows("schema_metadata")[0]
    assert migration.MARKER not in meta.get("migrations", [])


def test_the_mapping_is_additive_for_a_database_with_no_accounts(provider_server):
    cfg = settings(provider_server[0], )
    try:
        with TestClient(make_app(cfg.model_copy(update={"auth_required": False})), base_url="http://localhost"):
            pass
        harness = Legacy(cfg)
        report = harness.run(lambda db: migration.apply(db, harness.org(), []))
        assert report["memberships_created"] == 0
        assert harness.run(check)["ok"]
    finally:
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(cfg.mongodb_database)
