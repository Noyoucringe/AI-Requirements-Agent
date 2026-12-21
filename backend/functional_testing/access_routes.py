"""Asking for, granting, refusing and withdrawing the right to run functional tests on a project.

Every rule is enforced here, on the server: who may ask (a member of the project), who decides (the Super User, never
for their own request), that a decision is made once, and that a withdrawal stops what is running. The client only
shows what these routes say.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..app import notifications as app_notices
from ..app.access import Authorize, authorize_project, principal_of, visible_project_ids
from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from . import access_requests as ar
from .storage import QUEUED, RUNNING

RequestId = Annotated[str, Path(pattern=r"^FAR-[0-9a-f]{32}$")]
SIGNED = Authorize(member=True)
router = APIRouter(prefix="/api/functional-tests/access", tags=["functional testing access"])


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=80)
    reason: str = Field("", max_length=ar.REASON_LIMIT)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field("", max_length=ar.REASON_LIMIT)


def store(request):
    return request.app.state.functional.access


def database(request):
    return request.app.state.store.db


def is_operator(who):
    return not who.trusted and who.allows("functional_tests.run_all", ResourceScope(who.organization_id))


def person(who):
    return {"account_id": who.account_id, "name": who.name, "email": who.email}


async def record(request, who, action, request_id, project_id, detail):
    await audit.record(database(request), who, action, resource_type="functional_test_access", resource_id=request_id,
                       project_id=project_id, after=detail, scope=ResourceScope(who.organization_id, None, project_id))


def role_label(who, project):
    """The roles this person holds that reach the project, as they are named in the application."""
    scope = ResourceScope(who.organization_id, project.get("portfolio_id"), project["project_id"])
    names = sorted({g.role_id.replace("_", " ").title() for g in who.grants if _reaches(g, scope)})
    return ", ".join(names) or "Member"


def _reaches(grant, scope):
    return (grant.scope_type == "organization" and grant.scope_id == scope.organization_id) or \
        (grant.scope_type == "portfolio" and grant.scope_id == scope.portfolio_id) or \
        (grant.scope_type == "project" and grant.scope_id == scope.project_id)


async def holds_run(request, who, project):
    scope = ResourceScope(who.organization_id, project.get("portfolio_id"), project["project_id"])
    return who.allows(ar.PERMISSION, scope)


async def may_run(request, who, project_id):
    """Whether this person may run tests on the project: by role (Super User, assigned Quality Engineer) or by an
    approved request that has not been withdrawn."""
    if is_operator(who):
        return True
    if not project_id or not who.account_id:
        return False
    project = await database(request).projects.find_one({"project_id": project_id, "organization_id": who.organization_id},
                                                        {"_id": 0, "project_id": 1, "portfolio_id": 1})
    if project is None:
        return False
    if await holds_run(request, who, project):
        return True
    return await asyncio.to_thread(store(request).granted, who.organization_id, who.account_id, project_id)


def shown(row):
    out = {k: v for k, v in row.items() if k not in ("organization_id",)}
    for key in ("requested_at", "decided_at"):
        out[key] = out[key].isoformat() if out.get(key) else None
    return out


@router.get("/status")
async def status(request: Request, who=Depends(SIGNED)):
    """For each project the caller belongs to: may they run tests there, and if not, where does a request stand."""
    db = database(request)
    if is_operator(who):
        return {"default": True, "projects": []}
    ids = await visible_project_ids(db, who, "projects.read")
    query = {"organization_id": who.organization_id}
    if ids is not None:
        query["project_id"] = {"$in": ids}
    projects = await db.projects.find(query, {"_id": 0, "project_id": 1, "name": 1, "portfolio_id": 1}).to_list(200)
    mine = await asyncio.to_thread(store(request).mine, who.organization_id, who.account_id)
    out = []
    for project in sorted(projects, key=lambda p: p.get("name", "")):
        found = mine.get(project["project_id"])
        if await holds_run(request, who, project):
            state = "default"
        elif found and found["status"] == ar.APPROVED:
            state = "granted"
        else:
            state = found["status"] if found else "none"
        out.append({"project_id": project["project_id"], "name": project.get("name", ""), "state": state,
                    "request_id": found["request_id"] if found else None,
                    "decision_reason": found.get("decision_reason", "") if found else "",
                    "can_request": state in ("none", ar.REJECTED, ar.REVOKED)})
    return {"default": False, "projects": out}


@router.get("/notifications")
async def notices(request: Request, limit: int = Query(30, ge=1, le=100), who=Depends(SIGNED)):
    """The caller's own notices about access requests and decisions. Reading never approves anything."""
    if who.kind != "account" or not who.account_id:
        return {"items": [], "unread": 0, "unresolved": 0}
    return await asyncio.to_thread(store(request).listing, who.organization_id, who.account_id, limit)


@router.post("/notifications/read-all")
async def read_all(request: Request, who=Depends(SIGNED)):
    if not who.account_id:
        return {"read": 0}
    return {"read": await asyncio.to_thread(store(request).mark_all_read, who.organization_id, who.account_id)}


@router.post("/notifications/{notification_id}/read")
async def read_one(request: Request, notification_id: Annotated[str, Path(pattern=r"^NTF-[0-9a-f]{32}$")],
                   who=Depends(SIGNED)):
    if not who.account_id or not await asyncio.to_thread(
            store(request).mark_read, who.organization_id, who.account_id, notification_id):
        raise Problem("That notification was not found or is already read.", 404)
    return {"read": True}


@router.get("/environments")
async def environments(request: Request, who=Depends(SIGNED)):
    """The authorized applications on the projects where this person may run tests. Their settings are shown without
    the credential reference. An application that is not authorized, or whose authorization no longer covers its
    settings, is listed as unavailable and cannot be started."""
    from .external import config

    agent = request.app.state.functional
    db = database(request)
    ids = None if is_operator(who) else await visible_project_ids(db, who, "projects.read")
    rows = await asyncio.to_thread(agent.environments.list, who.organization_id, ids)
    out = []
    for row in rows:
        if await may_run(request, who, row["project_id"]):
            item = config.view(row, False)
            item["available"] = not config.usable(row)
            out.append(item)
    return {"environments": out}


@router.post("/requests", status_code=201)
async def ask(request: Request, body: Ask, who=Depends(SIGNED)):
    if who.kind != "account" or not who.account_id:
        raise Problem("Sign in with an account to ask for access.", 403)
    if is_operator(who):
        raise Problem("The Super User already has access to functional testing.", 409)
    db = database(request)
    project, scope = await authorize_project(db, who, body.project_id, "projects.read")
    if await holds_run(request, who, project):
        raise Problem("Your role already allows you to run functional tests on this project.", 409)
    agent = request.app.state.functional
    requester = {"account_id": who.account_id, "name": who.name, "email": who.email}
    try:
        row = await asyncio.to_thread(agent.access.request, who.organization_id, project, requester,
                                      role_label(who, project), body.reason)
    except ar.Refused as exc:
        raise Problem(str(exc), exc.status) from None
    recipients = await app_notices.recipients(db, who.organization_id)
    for recipient in recipients:
        await asyncio.to_thread(
            agent.access.notify, who.organization_id, recipient, ar.REQUEST_TYPE,
            f"{ar.REQUEST_TYPE}:{row['request_id']}:{recipient}", "Functional Testing access requested",
            f"{who.name} ({who.email or 'no verified email'}), {row['role']}, asks to run functional tests on "
            f"{project.get('name', '')}.", row["request_id"], True, requester_name=who.name,
            requester_email=who.email or "", requester_role=row["role"], project_id=project["project_id"],
            project_name=project.get("name", ""), permission=ar.PERMISSION)
    await record(request, who, "functional_test_access.requested", row["request_id"], project["project_id"],
                 {"reason": row["reason"]})
    return shown(row)


@router.get("/requests")
async def requests(request: Request, status: Annotated[str | None, Query(pattern="^(pending|approved|rejected|revoked)$")] = None,
                   who=Depends(SIGNED)):
    if not is_operator(who):
        raise Problem("Only the Organization Super User manages functional testing access.", 403)
    agent = request.app.state.functional
    rows = await asyncio.to_thread(agent.access.list, who.organization_id, status)
    counts = await asyncio.to_thread(agent.access.counts, who.organization_id)
    return {"counts": counts, "requests": [shown(r) for r in rows]}


async def decide(request, who, request_id, to, reason):
    if not is_operator(who):
        raise Problem("Only the Organization Super User manages functional testing access.", 403)
    agent = request.app.state.functional
    try:
        row = await asyncio.to_thread(agent.access.decide, who.organization_id, request_id, to, person(who), reason)
    except ar.Refused as exc:
        raise Problem(str(exc), exc.status) from None
    await asyncio.to_thread(agent.access.complete, who.organization_id, request_id, who.account_id)
    words = {ar.APPROVED: ("Access granted.", "You can now run functional tests on {project}."),
             ar.REJECTED: ("Access rejected.", "Your request to run functional tests on {project} was not approved."),
             ar.REVOKED: ("Access revoked.", "Your access to run functional tests on {project} was withdrawn.")}[to]
    message = words[1].format(project=row["project_name"]) + (f" Reason: {row['decision_reason']}" if row["decision_reason"] else "")
    await asyncio.to_thread(
        agent.access.notify, who.organization_id, row["requester"]["account_id"], ar.DECISION_TYPE,
        f"{ar.DECISION_TYPE}:{request_id}:{to}", words[0], message, request_id, False, outcome=to,
        project_id=row["project_id"], project_name=row["project_name"])
    stopped = 0
    if to == ar.REVOKED:
        stopped = await stop_running(request, who, row)
    await record(request, who, f"functional_test_access.{to}", request_id, row["project_id"],
                 {"requester": row["requester"]["account_id"], "reason": row["decision_reason"], "stopped_sessions": stopped})
    return {**shown(row), "stopped_sessions": stopped}


async def stop_running(request, who, row):
    """Withdrawn access also stops what the person has running on that project."""
    agent = request.app.state.functional
    found = await asyncio.to_thread(lambda: list(agent.runs.sessions.find(
        {"organization_id": who.organization_id, "requested_by.account_id": row["requester"]["account_id"],
         "project_id": row["project_id"], "status": {"$in": [QUEUED, RUNNING]}}, {"session_id": 1})))
    stopped = 0
    for session in found:
        stopped += bool(await agent.stop_session(who, session["session_id"]))
    return stopped


@router.post("/requests/{request_id}/approve")
async def approve(request: Request, request_id: RequestId, body: Decision | None = None, who=Depends(SIGNED)):
    return await decide(request, who, request_id, ar.APPROVED, (body or Decision()).reason)


@router.post("/requests/{request_id}/reject")
async def reject(request: Request, request_id: RequestId, body: Decision | None = None, who=Depends(SIGNED)):
    return await decide(request, who, request_id, ar.REJECTED, (body or Decision()).reason)


@router.post("/requests/{request_id}/revoke")
async def revoke(request: Request, request_id: RequestId, body: Decision | None = None, who=Depends(SIGNED)):
    return await decide(request, who, request_id, ar.REVOKED, (body or Decision()).reason)


__all__ = ["router", "may_run", "is_operator", "principal_of"]
