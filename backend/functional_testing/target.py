"""``python -m backend.functional_testing.target``: the application under test.

Started only by ``environment.Target``. It serves the real API and the built client on a loopback
port with a synthetic organization, the repository's mock inference server and a sign-in verifier
that accepts synthetic identities. It stops when its standard input closes, so it cannot outlive
the run that started it.
"""

import asyncio
import json
import os
import socket
import sys
import time
from datetime import UTC, datetime
from threading import Thread
from uuid import uuid4

import httpx
import uvicorn
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr
from pymongo import AsyncMongoClient

from backend.tests.support import endpoint
from backend.tests.test_federated import User, claims

from ..app.auth import hash_password
from ..app.config import ROOT, Settings
from ..app.federated import GOOGLE, Verifier
from ..app.main import make_app
from ..app.models import Problem
from ..app.rbac import migration
from .environment import TARGET_PATTERN, require_loopback

SUPER_USER = "su@example.test"
TOKEN_PREFIX = "synthetic:"


class SyntheticVerifier(Verifier):
    """The real verifier with Firebase's token decode replaced: it accepts only synthetic people."""

    @property
    def configured(self):
        return True

    def _decode(self, token):
        kind, _, rest = token.partition(":")
        email, _, name = rest.partition(":")
        if kind + ":" != TOKEN_PREFIX or not email.endswith("@example.test"):
            raise Problem("That sign-in could not be verified. Try again.", 401)
        return claims(provider=GOOGLE, uid="uid-" + email, subject="sub-" + email, email=email, name=name), User(display_name=name)


def settings(uri, database, provider_url, port, options):
    origin = f"http://127.0.0.1:{port}"
    return Settings(
        _env_file=None,
        mongodb_uri=SecretStr(uri),
        mongodb_database=database,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_url,
        rag_enabled=False,
        auth_required=True,
        backend_port=port,
        cors_origins=origin,
        firebase_auth_enabled=True,
        firebase_project_id="functional-test",
        auth_google_self_registration_enabled=options.get("self_registration", True),
    )


async def seed(cfg, base, password):
    """The organization a scenario starts from, built by its Super User through the real API."""
    async with AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True) as client:
        db = client[cfg.mongodb_database]
        at = datetime.now(UTC)
        await db.accounts.insert_one(
            {
                "_id": SUPER_USER, "account_id": "ACC-" + uuid4().hex, "password_hash": hash_password(password),
                "name": "Test Super User", "status": "active", "created_at": at, "updated_at": at,
            }
        )
        organization = await db.organizations.find_one({"status": "active"})
        await migration.seed_roles(db)
        await migration.bootstrap_super_user(db, organization["organization_id"], SUPER_USER)

    async with httpx.AsyncClient(base_url=base, headers={"Origin": base}, timeout=30) as api:
        (await api.post("/api/auth/login", json={"email": SUPER_USER, "password": password})).raise_for_status()
        api.headers["X-CSRF-Token"] = (await api.get("/api/auth/session")).json()["csrf"]

        async def post(path, body):
            answer = await api.post(path, json=body)
            answer.raise_for_status()
            return answer.json()

        portfolio = await post("/api/organization/portfolios", {"name": "Library Systems", "description": ""})
        for name in ("Library Catalogue", "Member Loans"):
            project = await post("/api/catalog/projects", {"name": name, "portfolio_id": portfolio["portfolio_id"]})
            pid = project["project_id"]
            await post(f"/api/catalog/projects/{pid}/lifecycle", {"status": "active"})
            await post("/api/catalog/features", {"name": "Lending", "project_id": pid})
            await post("/api/catalog/releases", {"name": "v1", "project_id": pid})


def say(kind, payload):
    print(f"{kind} {json.dumps(payload)}", flush=True)


def main():
    database, uri = os.environ["FT_DATABASE"], os.environ["FT_MONGODB_URI"]
    if not TARGET_PATTERN.fullmatch(database):
        raise SystemExit("Refusing to serve: not a functional test database.")
    require_loopback(uri)
    password = os.environ["FT_PASSWORD"]
    options = json.loads(os.environ.get("FT_OPTIONS") or "{}")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with endpoint() as (provider_url, provider_state):
        cfg = settings(uri, database, provider_url, port, options)
        app = make_app(cfg, verifier=SyntheticVerifier(cfg))
        app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True), name="frontend")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        while not server.started:
            if not thread.is_alive():
                raise SystemExit("The test application failed to start.")
            time.sleep(0.05)
        asyncio.run(seed(cfg, base, password))
        say("READY", {"url": base, "super_user": SUPER_USER})
        sys.stdin.read()  # until the runner closes the pipe or goes away
        server.should_exit = True
        thread.join(20)
        say("DONE", {"inference_requests": provider_state["requests"]})


if __name__ == "__main__":
    main()
