import asyncio
import os
import secrets
import shutil
import socket
import subprocess
import time
from threading import Thread

import httpx
import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from pymongo import AsyncMongoClient, MongoClient

from backend.app.auth import hash_password
from backend.app.config import ROOT, STATE
from backend.app.main import make_app
from backend.app.rbac import migration
from backend.app.rbac import permissions as p

from .support import sample_files

PEOPLE = {"su": "Browser Super User", "ba": "Browser Analyst", "rev": "Browser Reviewer"}


def address(key):
    return f"{key}-browser@example.test"


async def prepare(cfg, url, passwords):
    """What an administrator does before people arrive, through the real API and the real roles.

    The Super User is bootstrapped server-side, creates the portfolio, the project, its feature and
    its release through the API, and assigns the analyst and the reviewer to that project. Nobody
    holds more than one role."""
    async with AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True) as client:
        db = client[cfg.mongodb_database]
        org = await db.organizations.find_one({"status": "active"})
        await migration.seed_roles(db)
        await migration.bootstrap_super_user(db, org["organization_id"], address("su"))
        api = httpx.Client(base_url=url, headers={"Origin": url})
        with api:
            login = api.post("/api/auth/login", json={"email": address("su"), "password": passwords["su"]})
            login.raise_for_status()
            api.headers["X-CSRF-Token"] = api.get("/api/auth/session").json()["csrf"]

            def make(path, body):
                made = api.post(path, json=body)
                assert made.status_code in (200, 201), made.text
                return made.json()

            portfolio = make("/api/organization/portfolios", {"name": "Library Systems", "description": ""})
            project = make("/api/catalog/projects", {"name": "Browser project", "portfolio_id": portfolio["portfolio_id"]})
            pid = project["project_id"]
            make(f"/api/catalog/projects/{pid}/lifecycle", {"status": "active"})
            make("/api/catalog/features", {"name": "Lending", "project_id": pid})
            make("/api/catalog/releases", {"name": "v1", "project_id": pid})
        # The Reviewer preset cannot decide; decision authority is granted explicitly per membership.
        for key, role, extra in (
            ("ba", p.BUSINESS_ANALYST, ()),
            ("rev", p.REVIEWER, ("requirements.approve", "requirements.reject")),
        ):
            account = await db.accounts.find_one({"_id": address(key)})
            row = migration._row(account, org["organization_id"], p.PROJECT, pid, role, extra, "manual", "test")
            await db.memberships.insert_one(row)
            await db.accounts.update_one(
                {"account_id": account["account_id"]}, {"$set": {"primary_role": role}, "$inc": {"authorization_version": 1}}
            )
    return pid


@pytest.mark.media
def test_browser_six_inputs(cfg, tmp_path):
    assets = ROOT / "frontend" / "dist"
    if not assets.exists() or not (STATE / "samples" / "library.wav").exists():
        pytest.skip("Build frontend and generate synthetic media for the browser smoke test")
    for ext in ("wav", "mp4"):
        shutil.copy(STATE / "samples" / ("library." + ext), tmp_path)
    sample_files(tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        # Sign-in is enforced here with synthetic accounts seeded into the disposable database.
        passwords = {key: secrets.token_urlsafe(18) for key in PEOPLE}
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
            client[cfg.mongodb_database].accounts.insert_many(
                [{"_id": address(k), "name": name, "password_hash": hash_password(passwords[k])} for k, name in PEOPLE.items()]
            )
        app = make_app(
            cfg.model_copy(
                update={"backend_port": port, "cors_origins": url, "auth_required": True}
            )
        )
        app.mount("/", StaticFiles(directory=assets, html=True), name="frontend")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.1)
            assert server.started
            asyncio.run(prepare(cfg.model_copy(update={"backend_port": port}), url, passwords))
            subprocess.run(
                ["node", "tests/browser.mjs", url, str(tmp_path)],
                cwd=ROOT / "frontend",
                check=True,
                timeout=260,
                env={
                    **os.environ,
                    **{f"STUDIO_{k.upper()}_EMAIL": address(k) for k in PEOPLE},
                    **{f"STUDIO_{k.upper()}_PASSWORD": passwords[k] for k in PEOPLE},
                },
            )
        finally:
            server.should_exit = True
            thread.join(15)
