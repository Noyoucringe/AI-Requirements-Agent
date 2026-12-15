"""A synthetic organization for authorization tests: real sessions, memberships and projects.

Nothing here touches a real workspace or a model provider. Accounts are created directly in an
isolated ``requirements_studio_test_`` database; inference is the local test endpoint. One shared
HTTP client serves every person: each keeps their own cookie jar, so sessions are independent.
"""

import time
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.auth import hash_password
from backend.app.config import Settings
from backend.app.main import make_app

PASSWORD = "synthetic test pass phrase"
PEOPLE = ("su", "ou", "ou2", "po", "po_b", "qcoe", "ba", "qe", "rev", "mem", "ba_b", "outsider", "newbie", "newbie2")


def email(key):
    return f"{key}@example.test"


def settings(provider_url, **extra):
    name = "requirements_studio_test_" + uuid4().hex
    return Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_url,
        auth_required=True,
        auth_max_attempts=50,
        **extra,
    )


def seed_accounts(cfg, keys=PEOPLE):
    digest = hash_password(PASSWORD)
    now = datetime.now(UTC)
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[cfg.mongodb_database].accounts.insert_many(
            [
                {
                    "_id": email(key),
                    "account_id": "ACC-" + uuid4().hex,
                    "password_hash": digest,
                    "name": key.upper(),
                    "status": "active",
                    "created_at": now,
                    "updated_at": now,
                }
                for key in keys
            ]
        )


class User:
    """One signed-in synthetic person. Requests carry only their own cookie jar and CSRF token."""

    def __init__(self, world, key, password=PASSWORD):
        self.world = world
        self.key = key
        self.cookies = {}
        self.csrf = ""
        self.login(password)

    def login(self, password=PASSWORD):
        client = self.world.client
        client.cookies.clear()
        answer = client.post("/api/auth/login", json={"email": email(self.key), "password": password})
        assert answer.status_code == 200, answer.text
        self.cookies = dict(client.cookies)
        self.csrf = answer.json()["csrf"]

    def request(self, method, url, **kwargs):
        client = self.world.client
        client.cookies.clear()
        client.cookies.update(self.cookies)
        headers = dict(kwargs.pop("headers", {}), **{"X-CSRF-Token": self.csrf})
        return client.request(method, url, headers=headers, **kwargs)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def put(self, url, **kw):
        return self.request("PUT", url, **kw)

    def delete(self, url, **kw):
        return self.request("DELETE", url, **kw)


class World:
    def __init__(self, cfg, client):
        self.cfg = cfg
        self.client = client
        self.org = client.app.state.store.org_id
        self.users = {}
        self.ids = {}

    def user(self, key):
        if key not in self.users:
            self.users[key] = User(self, key)
        return self.users[key]

    def find(self, collection, query):
        with MongoClient(self.cfg.mongodb_uri.get_secret_value()) as mongo:
            return list(mongo[self.cfg.mongodb_database][collection].find(query))

    def run_preference(self, key, field, value):
        """Store a saved workspace preference directly, as a stale or hand-edited one would be."""
        with MongoClient(self.cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[self.cfg.mongodb_database].user_preferences.update_one(
                {"_id": self.account_id(key)}, {"$set": {field: value}}, upsert=True
            )

    def count(self, collection, query=None):
        with MongoClient(self.cfg.mongodb_uri.get_secret_value()) as mongo:
            return mongo[self.cfg.mongodb_database][collection].count_documents(query or {})

    def account_id(self, key):
        return self.find("accounts", {"_id": email(key)})[0]["account_id"]

    def grant(self, key, role_id, scope_type, scope_id, permissions=(), restricted=()):
        """Seed a membership directly, as the migration or the bootstrap command would."""
        now = datetime.now(UTC)
        row = {
            "membership_id": "MEM-" + uuid4().hex,
            "account_id": self.account_id(key),
            "organization_id": self.org,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "role_id": role_id,
            "permissions": list(permissions),
            "restricted_permissions": list(restricted),
            "status": "active",
            "current": True,
            "source": "manual",
            "granted_by": "test",
            "created_at": now,
            "updated_at": now,
        }
        with MongoClient(self.cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[self.cfg.mongodb_database].memberships.insert_one(row)
        return row["membership_id"]

    def membership_id_for(self, account_id, scope_id):
        return self.find("memberships", {"account_id": account_id, "scope_id": scope_id, "current": True})[0]["membership_id"]

    def membership_id(self, key, scope_id):
        found = self.find("memberships", {"account_id": self.account_id(key), "scope_id": scope_id, "current": True})
        return found[0]["membership_id"]


@contextmanager
def open_world(provider_url):
    """An empty organization with synthetic accounts and no memberships."""
    cfg = settings(provider_url)
    seed_accounts(cfg)
    try:
        with TestClient(make_app(cfg), base_url="http://localhost") as client:
            yield World(cfg, client)
    finally:
        assert cfg.mongodb_database.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(cfg.mongodb_database)


def populate(world):
    """Two portfolios, three active projects, and one person in each role, built through the API."""
    org, ids = world.org, world.ids
    world.grant("su", "organization_super_user", "organization", org)
    su = world.user("su")
    for tag, name in (("A", "Portfolio A"), ("B", "Portfolio B")):
        made = su.post("/api/organization/portfolios", json={"name": name, "description": ""})
        assert made.status_code == 201, made.text
        ids[tag] = made.json()["portfolio_id"]
    for tag, name, portfolio in (("PA1", "Project A1", "A"), ("PA2", "Project A2", "A"), ("PB1", "Project B1", "B")):
        made = su.post("/api/catalog/projects", json={"name": name, "portfolio_id": ids[portfolio]})
        assert made.status_code == 201, made.text
        ids[tag] = made.json()["project_id"]
        activated = su.post(f"/api/catalog/projects/{ids[tag]}/lifecycle", json={"status": "active"})
        assert activated.status_code == 200, activated.text
        for kind, key in (("features", "feature_id"), ("releases", "release_id")):
            row = su.post(f"/api/catalog/{kind}", json={"name": kind, "project_id": ids[tag]})
            assert row.status_code == 201, row.text
            ids[f"{tag}.{key}"] = row.json()[key]
    world.grant("ou", "organization_user", "organization", org)
    world.grant("ou", "organization_user", "portfolio", ids["A"])
    world.grant("ou2", "organization_user", "organization", org)
    world.grant("po", "portfolio_owner", "portfolio", ids["A"])
    world.grant("po_b", "portfolio_owner", "portfolio", ids["B"])
    world.grant("qcoe", "qcoe_leader", "project", ids["PA1"])
    world.grant("ba", "business_analyst", "project", ids["PA1"])
    world.grant("qe", "quality_engineer", "project", ids["PA1"])
    world.grant("rev", "reviewer", "project", ids["PA1"])
    world.grant("mem", "project_member", "project", ids["PA1"])
    world.grant("ba_b", "business_analyst", "project", ids["PB1"])
    return world


def context(world, project):
    return {
        "project_id": world.ids[project],
        "feature_id": world.ids[f"{project}.feature_id"],
        "release_id": world.ids[f"{project}.release_id"],
    }


def analyze(user, ctx, text="Members must renew library books online."):
    """Run one analysis through the mock provider and return (session id, requirements)."""
    answer = user.post("/api/analyses", data={**ctx, "context": text})
    assert answer.status_code == 202, answer.text
    sid = answer.json()["session_id"]
    deadline = time.monotonic() + 60
    while True:
        item = user.get(f"/api/analyses/{sid}", params={"project_id": ctx["project_id"]}).json()
        if item["status"] in {"completed", "failed"}:
            break
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert item["status"] == "completed", item
    rows = user.get("/api/requirements", params={"project_id": ctx["project_id"], "session_id": sid}).json()
    assert rows
    return sid, rows
