"""API for testing environments: authorized client applications a functional test run may be pointed at.

Every route checks the caller's permission on the environment's project on the server. A request carries settings,
never a script, a selector or a secret: a credential is a reference to something the server holds. Nothing here
opens a browser or sends a request to the application; validation only resolves its name.
"""

import asyncio
import socket
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...app.access import FORBIDDEN, authorize_project, principal_of, visible_project_ids
from ...app.models import Problem
from ...app.rbac import audit
from ...app.rbac.principal import ResourceScope
from . import config, connect, safety

EnvironmentId = Annotated[str, Path(pattern=r"^TE-[0-9a-f]{32}$")]
router = APIRouter(prefix="/api/functional-tests/environments", tags=["testing environments"])


class Holds:
    """A route guard: the caller holds the permission somewhere. Each handler then checks the project."""

    guarded = True

    def __init__(self, permission):
        self.permission = permission

    async def __call__(self, request: Request):
        who = principal_of(request)
        reach = who.reach(self.permission, who.organization_id)
        if reach.everything or reach.portfolios or reach.projects:
            return who
        raise Problem(FORBIDDEN, 403)


class EnvironmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    type: str = Field(max_length=20)
    base_url: str = Field(max_length=2048)
    allowed_origins: list[str] = Field(default_factory=list, max_length=10)
    start_path: str = Field("/", max_length=200)
    scope: dict | None = None
    auth: dict | None = None
    allowed_writes: list[dict] = Field(default_factory=list, max_length=30)
    limits: dict | None = None
    evidence: dict | None = None
    reference: dict | None = None
    confirmed_non_production: bool = False
    allow_private: bool = False


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field("", max_length=400)


def service(request):
    return request.app.state.functional


def database(request):
    return request.app.state.store.db


def person(who):
    return {"account_id": who.account_id, "name": who.name}


async def record(request, who, action, scope, environment_id, detail):
    await audit.record(database(request), who, action, resource_type="testing_environment",
                       resource_id=environment_id, after=detail, scope=scope)


async def owned(request, who, environment_id, permission):
    """An environment the caller holds ``permission`` on; anything else is indistinguishable from a missing one."""
    row = await asyncio.to_thread(service(request).environments.get, environment_id, who.organization_id)
    if row is None:
        raise Problem("Testing environment not found.", 404)
    _, scope = await authorize_project(database(request), who, row["project_id"], permission)
    return row, scope


def refuse(exc):
    return Problem(str(exc), 422)


@router.get("")
async def list_environments(request: Request, project_id: Annotated[str | None, Query(max_length=80)] = None,
                            who=Depends(Holds("testing_environments.read"))):
    db = database(request)
    if project_id:
        await authorize_project(db, who, project_id, "testing_environments.read")
        visible = [project_id]
    else:
        visible = await visible_project_ids(db, who, "testing_environments.read")
    rows = await asyncio.to_thread(service(request).environments.list, who.organization_id, visible)
    manager = who.allows("testing_environments.manage", ResourceScope(who.organization_id))
    return {"types": list(safety.TYPES), "environments": [config.view(row, manager) for row in rows]}


@router.post("", status_code=201)
async def create_environment(request: Request, body: EnvironmentBody, who=Depends(Holds("testing_environments.manage"))):
    _, scope = await authorize_project(database(request), who, body.project_id, "testing_environments.manage")
    agent = service(request)
    try:
        fields = config.build(body.model_dump(), agent.cfg)
        row = await asyncio.to_thread(agent.environments.create, who.organization_id, person(who), fields)
    except safety.Unsafe as exc:
        raise refuse(exc) from None
    await record(request, who, "testing_environment.created", scope, row["environment_id"],
                 {"name": row["name"], "type": row["type"], "origins": row["allowed_origins"]})
    return config.view(row, True)


@router.put("/{environment_id}")
async def update_environment(request: Request, environment_id: EnvironmentId, body: EnvironmentBody,
                             who=Depends(Holds("testing_environments.manage"))):
    row, scope = await owned(request, who, environment_id, "testing_environments.manage")
    if body.project_id != row["project_id"]:
        raise Problem("An environment cannot move to another project.", 422)
    agent = service(request)
    try:
        fields = config.build(body.model_dump(), agent.cfg)
        updated = await asyncio.to_thread(agent.environments.update, row, fields)
    except safety.Unsafe as exc:
        raise refuse(exc) from None
    await record(request, who, "testing_environment.updated", scope, environment_id,
                 {"authorization_kept": updated["authorization"]["state"] == "authorized"})
    return config.view(updated, True)


@router.delete("/{environment_id}", status_code=204)
async def archive_environment(request: Request, environment_id: EnvironmentId,
                              who=Depends(Holds("testing_environments.manage"))):
    row, scope = await owned(request, who, environment_id, "testing_environments.manage")
    await asyncio.to_thread(service(request).environments.archive, row)
    await record(request, who, "testing_environment.archived", scope, environment_id, {})


def checks(row, cfg, resolver):
    """What can be said about an environment without opening a browser: each check with its outcome."""
    out = []

    def check(name, run):
        try:
            detail = run()
            out.append({"name": name, "ok": True, "detail": detail or ""})
        except safety.Unsafe as exc:
            out.append({"name": name, "ok": False, "detail": str(exc)})

    policy = config.policy_of(row, cfg)
    check("Type", lambda: "Production applications are not authorized." if row["type"] not in safety.TYPES else row["type"])
    check("Not production", lambda: [safety.production_guard(
        o.split("//")[1].split(":")[0], row["confirmed_non_production"]) for o in row["allowed_origins"]] and "")
    check("Addresses", lambda: ", ".join(safety.pins_for(policy, resolver)[1]))
    if row["auth"]["method"] != "none":
        check("Credential reference", lambda: safety.credentials(row["auth"]["credential_ref"]) and "configured on the server")
    if row["allowed_writes"]:
        out.append({"name": "Permitted changes", "ok": True,
                    "detail": f"{len(row['allowed_writes'])} request pattern(s) may change data"})
    else:
        out.append({"name": "Permitted changes", "ok": True, "detail": "read only"})
    return out


@router.post("/{environment_id}/validate")
async def validate_environment(request: Request, environment_id: EnvironmentId,
                               who=Depends(Holds("testing_environments.validate"))):
    row, scope = await owned(request, who, environment_id, "testing_environments.validate")
    resolver = getattr(request.app.state, "resolver", socket.getaddrinfo)
    results = await asyncio.to_thread(checks, row, service(request).cfg, resolver)
    await record(request, who, "testing_environment.validated", scope, environment_id,
                 {"ok": all(r["ok"] for r in results)})
    return {"environment_id": environment_id, "ok": all(r["ok"] for r in results), "checks": results}


@router.post("/{environment_id}/connect")
async def connect_environment(request: Request, environment_id: EnvironmentId,
                              who=Depends(Holds("testing_environments.validate"))):
    """Read the environment's start page from the testing server and say what a person can do if it fails."""
    row, scope = await owned(request, who, environment_id, "testing_environments.validate")
    resolver = getattr(request.app.state, "resolver", socket.getaddrinfo)
    policy = config.policy_of(row, service(request).cfg)
    result = await asyncio.to_thread(connect.check, row, policy, resolver)
    await record(request, who, "testing_environment.connection_checked", scope, environment_id,
                 {"state": result["state"], "ok": result["ok"]})
    return {"environment_id": environment_id, **result}


@router.post("/{environment_id}/authorize")
async def authorize_environment(request: Request, environment_id: EnvironmentId, body: DecisionBody,
                                who=Depends(Holds("testing_environments.authorize"))):
    row, scope = await owned(request, who, environment_id, "testing_environments.authorize")
    resolver = getattr(request.app.state, "resolver", socket.getaddrinfo)
    results = await asyncio.to_thread(checks, row, service(request).cfg, resolver)
    failed = [r for r in results if not r["ok"] and r["name"] != "Credential reference"]
    if failed:
        raise Problem(f"{failed[0]['name']}: {failed[0]['detail']}", 409)
    if not await asyncio.to_thread(service(request).environments.authorize, row, person(who), body.note):
        raise Problem("The environment changed since it was opened. Reload it.", 409)
    await record(request, who, "testing_environment.authorized", scope, environment_id, {"note": body.note})
    fresh = await asyncio.to_thread(service(request).environments.get, environment_id, who.organization_id)
    return config.view(fresh, True)


@router.post("/{environment_id}/revoke")
async def revoke_environment(request: Request, environment_id: EnvironmentId, body: DecisionBody,
                             who=Depends(Holds("testing_environments.authorize"))):
    row, scope = await owned(request, who, environment_id, "testing_environments.authorize")
    await asyncio.to_thread(service(request).environments.revoke, row, person(who), body.note)
    await record(request, who, "testing_environment.revoked", scope, environment_id, {"note": body.note})
    fresh = await asyncio.to_thread(service(request).environments.get, environment_id, who.organization_id)
    return config.view(fresh, True)
