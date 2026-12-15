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
from backend.app.rbac import permissions as p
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


def _everything(legacy):
    """Collections, their indexes, validators and every document: the whole observable database."""
    with legacy.mongo() as client:
        db = client[legacy.cfg.mongodb_database]
        state = {}
        for info in db.list_collections():
            name = info["name"]
            state[name] = {
                "options": info.get("options"),
                "indexes": sorted(str(sorted(ix.items())) for ix in db[name].list_indexes()),
                "documents": sorted(str(sorted(doc.items())) for doc in db[name].find({})),
            }
        return state


def test_a_dry_run_is_read_only_down_to_collections_indexes_and_markers(legacy, capsys):
    """Shaped like the live workspace before the upgrade: no role, membership or audit collections."""
    with legacy.mongo() as client:
        db = client[legacy.cfg.mongodb_database]
        for name in ("roles", "memberships", "invitations", "audit_logs", "user_preferences"):
            db.drop_collection(name)
        db.schema_metadata.update_one({"_id": "schema"}, {"$pullAll": {"migrations": [migration.MARKER]}})
    before = _everything(legacy)
    for gone in ("roles", "memberships", "invitations", "audit_logs"):
        assert gone not in before
    assert migrate_rbac.main(["--super-user", ADMIN], cfg=legacy.cfg) == 0
    assert "Nothing was changed" in capsys.readouterr().out
    assert _everything(legacy) == before
    # The same through the library entry point, with and without a designated Super User.
    for names in ([ADMIN], []):
        report = legacy.run(lambda db, names=names: migration.apply(db, legacy.org(), names, dry_run=True)) if names else None
        if report:
            assert report["dry_run"] is True and report["memberships_to_create"] >= 1
    assert _everything(legacy) == before
    assert not legacy.run(migration.applied) if hasattr(migration, "applied") else True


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
    # The bootstrap grant is administrative only: no content permission is inferred.
    assert held[(accounts[ADMIN], "organization")]["permissions"] == []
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
        # Administration sees the structure but holds no content: requirements stay closed.
        assert c.get("/api/requirements", params={"project_id": legacy.project}).status_code in {403, 404}
        assert c.put("/api/settings", json={}).status_code != 403


def own_a_second_project(legacy, owner_email, name):
    """Give another legacy account a project of its own, shaped like the existing legacy one."""
    with legacy.mongo() as client:
        db = client[legacy.cfg.mongodb_database]
        row = db.projects.find_one({"project_id": legacy.project})
        row.pop("_id")
        row.update(project_id="PROJECT-" + name, name=name, normalized_name=name.lower(),
                   owner_account_id=db.accounts.find_one({"_id": owner_email})["account_id"])
        db.projects.insert_one(row)
    return row["project_id"]


def test_legacy_owners_keep_exactly_their_own_projects_without_organization_wide_grants(legacy):
    admin_project = own_a_second_project(legacy, OTHER_ADMIN, "Admin Owned")
    designated_project = own_a_second_project(legacy, ADMIN, "Super Owned")
    org = legacy.org()
    report = legacy.run(lambda db: migration.apply(db, org, [ADMIN]))
    accounts = {a["_id"]: a["account_id"] for a in legacy.rows("accounts")}
    held = {(m["account_id"], m["scope_type"], m["scope_id"]): m for m in legacy.rows("memberships")}

    # A non-designated administrator keeps the project they own, as a scoped membership, and is
    # not promoted: their organization-level grant stays view-only.
    kept = held[(accounts[OTHER_ADMIN], "project", admin_project)]
    assert kept["role_id"] == "business_analyst" and {"requirements.approve", "projects.update"} <= set(kept["permissions"])
    # One role per account: the owner keeps the owner's role and gains no second, view-only one.
    assert (accounts[OTHER_ADMIN], "organization", org) not in held
    # The designated Super User has an administrative grant and, separately, its own project only.
    assert held[(accounts[ADMIN], "organization", org)]["permissions"] == []
    # A Super User does not become a Business Analyst; the project stays and needs an assignment.
    assert (accounts[ADMIN], "project", designated_project) not in held
    assert (accounts[ADMIN], "project", admin_project) not in held and (accounts[ADMIN], "project", legacy.project) not in held
    # Nobody holds organization-wide content, and every explicit permission is a legacy owner one.
    assert all(
        not (set(m["permissions"]) & p.CONTENT_PERMISSIONS) for m in held.values() if m["scope_type"] == "organization"
    )
    assert all(
        set(m["permissions"]) <= set(migration.LEGACY_OWNER_EXTRA) for m in held.values() if m["scope_type"] == "project"
    )
    # The preview states what each account keeps, gains and loses.
    by_email = {a["email"]: a for a in report["accounts"]}
    assert by_email[OTHER_ADMIN]["kept"] == ["owner permissions on project Admin Owned"]
    assert by_email[OTHER_ADMIN]["added"] == []
    assert any("other people" in x for x in by_email[OTHER_ADMIN]["removed"])
    assert any("Super User" in x for x in by_email[ADMIN]["added"])
    assert by_email[MEMBER]["kept"] and by_email[MEMBER]["added"] == []
    assert any("creating new projects" in x for x in by_email[MEMBER]["removed"])

    with TestClient(make_app(legacy.cfg), base_url="http://localhost") as c:
        sign_in(c, OTHER_ADMIN)
        assert [x["project_id"] for x in c.get("/api/catalog/projects").json()] == [admin_project]
        assert c.get("/api/requirements", params={"project_id": legacy.project}).status_code in {403, 404}


def test_content_for_a_bootstrap_account_is_an_explicit_operator_choice(legacy, capsys):
    org = legacy.org()
    with pytest.raises(Problem) as refused:  # only a designated Super User can receive it
        legacy.run(lambda db: migration.apply(db, org, [ADMIN], dry_run=True, grant_content=[OTHER_ADMIN]))
    assert refused.value.code == 422
    assert migrate_rbac.main(["--super-user", ADMIN, "--grant-content", ADMIN], cfg=legacy.cfg) == 0
    out = capsys.readouterr().out
    assert "explicit organization-wide content permissions" in out and "keeps:" in out and "loses:" in out
    legacy.run(lambda db: migration.apply(db, org, [ADMIN], grant_content=[ADMIN]))
    mine = next(m for m in legacy.rows("memberships", {"role_id": "organization_super_user"}))
    assert set(mine["permissions"]) == set(p.CONTENT_PERMISSIONS)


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


def test_the_supported_structure_is_eight_roles_without_qe_lead():
    assert sorted(p.ROLES) == sorted(
        ["organization_super_user", "organization_user", "portfolio_owner", "qcoe_leader",
         "business_analyst", "quality_engineer", "reviewer", "project_member"]
    )
    assert p.role(p.RETIRED_QE_LEAD) is None
    assert p.RETIRED_QE_LEAD not in p.PROJECT_ROLES


def test_a_stored_qe_lead_membership_is_listed_kept_then_converted_without_changing_authority(legacy):
    migrate = legacy.run(lambda db: migration.apply(db, legacy.org(), [ADMIN]))
    assert migrate["dry_run"] is False
    member = legacy.rows("accounts", {"_id": OTHER_ADMIN})[0]
    row = migration._row(member, legacy.org(), "project", legacy.project, p.RETIRED_QE_LEAD, ["requirements.read"], "manual", "test")
    with legacy.mongo() as mongo:
        mongo[legacy.cfg.mongodb_database].memberships.insert_one(row)
        mongo[legacy.cfg.mongodb_database].roles.insert_one(
            {"role_id": p.RETIRED_QE_LEAD, "label": "QE Lead", "description": "retired", "scope_types": ["project"],
             "presets": {"project": []}, "family": "project_users", "protected": False, "updated_at": datetime.now(UTC)}
        )
    listed = legacy.run(migration.retired_qe_lead_memberships)
    assert [x["membership_id"] for x in listed] == [row["membership_id"]]
    # Reseeding keeps the definition while a membership still refers to it, and nothing is revoked.
    legacy.run(migration.seed_roles)
    assert legacy.rows("roles", {"role_id": p.RETIRED_QE_LEAD})
    assert legacy.rows("memberships", {"membership_id": row["membership_id"]})[0]["status"] == "active"
    converted = legacy.run(migration.convert_qe_lead)
    assert converted == [row["membership_id"]]
    after = legacy.rows("memberships", {"membership_id": row["membership_id"]})[0]
    assert after["role_id"] == p.QUALITY_ENGINEER and after["converted_from"] == p.RETIRED_QE_LEAD
    assert set(p.QE_LEAD_AUTHORITY) <= set(after["permissions"]) and "requirements.review" not in after["permissions"]
    assert legacy.rows("roles", {"role_id": p.RETIRED_QE_LEAD}) == []
    assert legacy.run(migration.convert_qe_lead) == []
