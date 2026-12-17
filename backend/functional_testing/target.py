"""``python -m backend.functional_testing.target``: the application under test.

Started only by ``environment.Target``. It serves the real API and the built client on a loopback
port with a synthetic organization, the repository's mock inference server and a sign-in verifier
that accepts synthetic identities. It stops when its standard input closes, so it cannot outlive
the run that started it.
"""

import asyncio
import copy
import json
import os
import re
import socket
import time
from datetime import UTC, datetime
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import httpx
import uvicorn
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr
from pymongo import AsyncMongoClient
from starlette.responses import JSONResponse

from backend.tests.support import CANDIDATE, endpoint

from ..app.auth import hash_password
from ..app.config import ROOT, Settings
from ..app.federated import GOOGLE, Verifier
from ..app.models import Problem
from ..app.rbac import migration
from ..app.rbac import permissions as p
from .environment import TARGET_PATTERN, require_loopback
from .scenarios import PRIMARY_PROJECT, PROJECTS, SCENARIOS, Person, Requirement

SUPER_USER = "su@example.test"
TOKEN_PREFIX = "synthetic:"


class SyntheticVerifier(Verifier):
    """The real verifier with Firebase's token decode replaced: it accepts only synthetic people."""

    @property
    def configured(self):
        return True

    def _decode(self, token):
        from backend.tests.test_federated import User, claims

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


async def seed(cfg, base, password, scenario, provider_state, options):
    """The organization a scenario starts from: its Super User, its projects, and only the people and
    requirements the scenario declares.

    ``options`` is set by tests alone, to break the application on purpose: ``grant`` and ``restrict``
    give or withhold a person's permissions, so a scenario can be shown to fail."""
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
        projects = {}
        for name in PROJECTS:
            project = await post("/api/catalog/projects", {"name": name, "portfolio_id": portfolio["portfolio_id"]})
            pid = project["project_id"]
            await post(f"/api/catalog/projects/{pid}/lifecycle", {"status": "active"})
            feature = await post("/api/catalog/features", {"name": "Lending", "project_id": pid})
            release = await post("/api/catalog/releases", {"name": "v1", "project_id": pid})
            projects[name] = {"project_id": pid, "feature_id": feature["feature_id"], "release_id": release["release_id"]}

        scopes = {p.PROJECT: projects[PRIMARY_PROJECT]["project_id"], p.PORTFOLIO: portfolio["portfolio_id"]}
        await people(db_of=cfg, password=password, scenario=scenario, scopes=scopes, options=options)
        await requirements(api, post, scenario, projects[PRIMARY_PROJECT], provider_state)


async def people(db_of, password, scenario, scopes, options):
    """One account per declared person, each holding exactly one role."""
    async with AsyncMongoClient(db_of.mongodb_uri.get_secret_value(), tz_aware=True) as client:
        db = client[db_of.mongodb_database]
        organization = await db.organizations.find_one({"status": "active"})
        at = datetime.now(UTC)
        for person in scenario.people:
            account = {
                "_id": person.email, "account_id": "ACC-" + uuid4().hex, "password_hash": hash_password(password),
                "name": person.name, "status": "active", "primary_role": person.role,
                "created_at": at, "updated_at": at,
            }
            await db.accounts.insert_one(account)
            extra = set(person.extra) | set(options.get("grant", {}).get(person.key, ()))
            row = migration._row(
                account, organization["organization_id"], person.scope_type, scopes[person.scope_type],
                person.role, extra, "manual", "functional-test",
            )
            row["restricted_permissions"] = sorted(options.get("restrict", {}).get(person.key, ()))
            await db.memberships.insert_one(row)


def candidate(title):
    """The mock model's requirement under another title, different enough not to be merged."""
    if title == CANDIDATE["title"]:
        return CANDIDATE
    wording = f"Members can {title[0].lower()}{title[1:]} online."
    template = copy.deepcopy(CANDIDATE["template"])
    template["story"]["i_want_to"] = {"value": title.lower(), "state": "stated", "note": ""}
    template["functional"][0]["behaviour"] = f"The system lets a member {title[0].lower()}{title[1:]}."
    template["criteria"][0].update(title=title, when=f"the member asks to {title.lower()}", then="the request is recorded")
    return dict(CANDIDATE, title=title, description=wording, template=template)


async def requirements(api, post, scenario, project, provider_state):
    """Requirements a scenario starts from, made by the real analysis pipeline with mock inference."""
    if not scenario.requirements:
        return
    described = getattr(scenario, "candidates", {})
    provider_state["candidate"] = [described.get(seeded.title) or candidate(seeded.title)
                                   for seeded in scenario.requirements]
    answer = await api.post("/api/analyses", data={**project, "context": "Members renew library books online."})
    answer.raise_for_status()
    session = answer.json()["session_id"]
    for _ in range(600):
        answer = await api.get("/api/analyses/" + session, params={"project_id": project["project_id"]})
        session_row = answer.raise_for_status().json()
        state = session_row["status"]
        if state in ("completed", "failed"):
            break
        await asyncio.sleep(0.1)
    if state != "completed":
        raise RuntimeError(f"The seeded analysis did not complete: {state} {session_row.get('error', '')}")
    found = await api.get("/api/requirements", params={"session_id": session, "project_id": project["project_id"]})
    rows = {row["title"]: row for row in found.raise_for_status().json()}
    if sorted(rows) != sorted(seeded.title for seeded in scenario.requirements):
        raise RuntimeError("The seeded analysis did not produce the declared requirements.")
    for seeded in scenario.requirements:
        if seeded.status == "approved":
            row = rows[seeded.title]
            await post(
                f"/api/requirements/{row['requirement_id']}/decision?project_id={project['project_id']}",
                {"status": "approved", "version": row["version"], "sequence": row["sequence"],
                 "expected_status": row["status"]},
            )
    provider_state["candidate"] = None


def say(kind, payload):
    print(f"{kind} {json.dumps(payload)}", flush=True)


def control_channel():
    """The runner's pipe, moved off standard input. On Windows a child process (source extraction)
    hangs at start while another thread is reading the pipe it would inherit."""
    control = os.fdopen(os.dup(0), "rb", buffering=0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    return control


def break_requests(app, faults):
    """A deliberate defect for tests: matching requests fail as a broken server would."""
    if not faults:
        return

    @app.middleware("http")
    async def fail(request, call_next):
        for fault in faults:
            if request.method == fault["method"] and re.fullmatch(fault["path"], request.url.path):
                return JSONResponse({"detail": "Injected test fault."}, status_code=fault["status"])
        return await call_next(request)


def declared_access(app):
    """What the server itself declares: which permission each API route requires, and at which level."""
    from backend.tests.route_audit import api_routes, guards_of

    from ..app.access import Authorize, ProjectAccess

    routes, restricted = [], {}
    for route, inherited, path in api_routes(app):
        guards = guards_of(route, inherited)
        needs = sorted({(guard.permission, "organization" if isinstance(guard, Authorize) else "project")
                        for guard in guards if isinstance(guard, (Authorize, ProjectAccess)) and guard.permission})
        routes += [[method, path, needs] for method in sorted(route.methods)]
        # Parameter-free reads with a declared organization permission: safe to probe with a plain GET.
        if ("GET" in route.methods and re.fullmatch(r"/api/[a-z0-9/-]+", path)
                and not path.startswith(("/api/auth", "/api/settings", "/api/integrations"))
                and not any(field.field_info.is_required() for field in route.dependant.query_params)):
            restricted.update({path: permission for permission, level in needs if level == "organization"})
    return {"routes": routes, "restricted": restricted}


def main():
    database, uri = os.environ["FT_DATABASE"], os.environ["FT_MONGODB_URI"]
    if not TARGET_PATTERN.fullmatch(database):
        raise SystemExit("Refusing to serve: not a functional test database.")
    require_loopback(uri)
    # This child imports the ASGI module only after disabling its implicit root .env read.
    Settings.model_config["env_file"] = None
    from ..app.main import make_app

    control = control_channel()
    password = os.environ["FT_PASSWORD"]
    options = json.loads(os.environ.get("FT_OPTIONS") or "{}")
    exploring = os.environ["FT_SCENARIO"] == "autonomous"
    benchmark = options.get("benchmark") if exploring else None
    described = {}
    if benchmark:  # a generated application for measuring the explorer, served only by this copy
        from backend.tests.benchmark.app import candidates

        described = candidates(benchmark)
    scenario = SimpleNamespace(
        people=(Person("analyst", p.BUSINESS_ANALYST),),
        requirements=tuple(Requirement(title, "approved") for title in described or (CANDIDATE["title"],)),
        candidates=described,
    ) if exploring else SCENARIOS[os.environ["FT_SCENARIO"]]
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with endpoint() as (provider_url, provider_state):
        cfg = settings(uri, database, provider_url, port, options)
        app = make_app(cfg, verifier=SyntheticVerifier(cfg))
        break_requests(app, options.get("faults", ()))
        entry = "/"
        if benchmark:
            from backend.tests.benchmark.app import install

            entry = install(app, benchmark)
        app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True), name="frontend")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        while not server.started:
            if not thread.is_alive():
                raise SystemExit("The test application failed to start.")
            time.sleep(0.05)
        asyncio.run(seed(cfg, base, password, scenario, provider_state, options))
        if benchmark:
            from backend.tests.benchmark.app import records

            records(cfg, benchmark)
        seeded = provider_state["requests"]
        info = {"url": base, "super_user": SUPER_USER}
        if exploring:
            info.update(declared_access(app), entry=entry, version=app.version)
        say("READY", info)
        while control.read(1024):  # until the runner closes the pipe or goes away
            pass
        server.should_exit = True
        thread.join(20)
        say("DONE", {"inference_requests": provider_state["requests"] - seeded})


if __name__ == "__main__":
    main()
