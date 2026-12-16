"""Project metadata, server-owned context validation and legacy mapping."""

import unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pymongo.errors import DuplicateKeyError

from .access import Authorize, authorize_project, restrict_projects, visible_project_ids
from .db import now, uid
from .models import Problem, Short, Strict
from .rbac import ResourceScope, audit
from .rbac import service as rbac_service

Kind = Literal["projects", "features", "releases"]
KEYS = {"projects": "project_id", "features": "feature_id", "releases": "release_id"}
CONTEXT = tuple(KEYS.values())


class Metadata(Strict):
    name: Short
    description: str = ""
    # What the project is for (business objective, application, scope). Projects only.
    context: str | None = None


class Creation(Metadata):
    project_id: str | None = None
    # Projects only: the portfolio the new project belongs to. Omitted means the organization's
    # unassigned scope, which only organization-level administrators may create into.
    portfolio_id: str | None = None


def normalized(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


async def validate(db, context, org_id, who, permission="discovery.generate"):
    """Server-side ownership check: the project belongs to the workspace organization, the caller
    holds ``permission`` on it, and the feature and release both belong to that project. MongoDB
    validators cannot enforce this."""
    if any(not isinstance(context.get(key), str) or not context[key] for key in CONTEXT):
        raise Problem("Select a project, feature and release.", 422)
    try:
        project, _ = await authorize_project(db, who, context["project_id"], permission)
    except Problem as exc:
        if exc.code == 404:
            raise Problem("Project was not found.", 422) from None
        raise
    for kind in ("features", "releases"):
        if not await db[kind].find_one(
            {KEYS[kind]: context[KEYS[kind]], "project_id": context["project_id"]}
        ):
            raise Problem("Feature and release must belong to the selected project.", 422)
    if project.get("lifecycle_status", "active") != "active":
        raise Problem("Activate the project before generating requirements.", 409)
    return context


async def save(db, kind, body, org_id, who, identifier=None, request_id=None):
    key = KEYS[kind]
    values = body.model_dump(exclude={"project_id", "portfolio_id"})
    values.update(normalized_name=normalized(body.name), updated_at=now())
    if not values["normalized_name"]:
        raise Problem("Enter a name.", 422)
    if len(body.description) > 4000:
        raise Problem("Description is limited to 4,000 characters.", 422)
    if kind == "projects":
        context = values.pop("context", None)
        if context is not None:
            if len(context) > 8000:
                raise Problem("Project context is limited to 8,000 characters.", 422)
            values["context"] = context
    else:
        values.pop("context", None)
    scope = None
    try:
        if identifier:
            parent = identifier if kind == "projects" else (
                await db[kind].find_one({key: identifier, "organization_id": org_id}, {"project_id": 1}) or {}
            ).get("project_id")
            # Editing project, feature and release metadata is a project-level permission.
            project, scope = await authorize_project(db, who, parent, "projects.update")
            result = await db[kind].update_one({key: identifier, "organization_id": org_id}, {"$set": values})
            if not result.matched_count:
                raise Problem("Record was not found.", 404)
        else:
            if kind != "projects":
                try:
                    project, scope = await authorize_project(db, who, body.project_id, "projects.update")
                except Problem as exc:
                    if exc.code == 404:
                        raise Problem("Select a valid parent project.", 422) from None
                    raise
                values["project_id"] = body.project_id
            else:
                scope = await creation_scope(db, who, org_id, body.portfolio_id)
                values.update(
                    portfolio_id=body.portfolio_id,
                    lifecycle_status="setup",
                    legacy_unassigned=body.portfolio_id is None,
                    context=values.get("context") or "",
                    created_by=who.account_id if who.kind == "account" else None,
                )
            identifier = uid(key.removesuffix("_id").upper())
            # Ownership is assigned by the server, never taken from the request.
            values.update({key: identifier, "organization_id": org_id, "created_at": values["updated_at"]})
            if kind == "projects":
                # The owner comes from the authenticated principal, never from the request body.
                values["owner_account_id"] = who.account_id if who.kind == "account" else None
            await db[kind].insert_one(values)
            await audit.record(
                db, who, f"{kind.removesuffix('s')}.create", resource_type=kind.removesuffix("s"),
                resource_id=identifier, portfolio_id=getattr(scope, "portfolio_id", None),
                project_id=identifier if kind == "projects" else values.get("project_id"),
                after={"name": values["name"], "portfolio_id": values.get("portfolio_id") if kind == "projects" else None},
                request_id=request_id, scope=scope,
            )
    except DuplicateKeyError:
        raise Problem("This name already exists in the selected scope.", 409) from None
    return await db[kind].find_one({key: identifier}, {"_id": 0})


async def creation_scope(db, who, org_id, portfolio_id):
    """Where a new project would sit, after checking the caller may create projects there."""
    if portfolio_id is None:
        scope = ResourceScope(org_id)
    else:
        row = await db.portfolios.find_one({"portfolio_id": portfolio_id, "organization_id": org_id}, {"_id": 1})
        scope = ResourceScope(org_id, portfolio_id=portfolio_id)
        if not row or not who.allows("portfolios.read", scope):
            raise Problem("Select a valid portfolio.", 422)
    if not who.allows("projects.create", scope):
        raise Problem("You do not have permission to create projects there.", 403)
    return scope


async def migrate(db, org_id):
    """Map records written before projects existed to a legacy context. Indexes live in schema."""
    missing = {"$or": [{key: {"$exists": False}} for key in CONTEXT]}
    if await db.analysis_sessions.count_documents(missing) or await db.requirements.count_documents(missing):
        legacy = {}
        for kind, title in (
            ("projects", "Legacy Requirements"),
            ("features", "Imported Analyses"),
            ("releases", "Unassigned"),
        ):
            query = {"normalized_name": normalized(title)}
            if kind != "projects":
                query["project_id"] = legacy["project_id"]
            await db[kind].update_one(
                query,
                {
                    "$setOnInsert": {
                        **query,
                        "organization_id": org_id,
                        KEYS[kind]: uid("LEGACY"),
                        "name": title,
                        "description": "Historical records without explicit project context.",
                        "created_at": now(),
                        "updated_at": now(),
                        **(
                            {"portfolio_id": None, "legacy_unassigned": True, "lifecycle_status": "active", "context": ""}
                            if kind == "projects"
                            else {}
                        ),
                    }
                },
                upsert=True,
            )
            legacy[KEYS[kind]] = (await db[kind].find_one(query))[KEYS[kind]]
        async for session in db.analysis_sessions.find(missing):
            # Partial contexts need human repair, never overwrite existing associations.
            if any(session.get(key) for key in CONTEXT):
                continue
            await db.analysis_sessions.update_one({"_id": session["_id"]}, {"$set": legacy})
        async for row in db.requirements.find(missing):
            session = await db.analysis_sessions.find_one({"session_id": row.get("session_id")})
            if (
                session
                and all(session.get(key) for key in CONTEXT)
                and not any(row.get(key) for key in CONTEXT)
            ):
                await db.requirements.update_one(
                    {"_id": row["_id"]}, {"$set": {key: session[key] for key in CONTEXT}}
                )
    return {
        "unmapped_sessions": await db.analysis_sessions.count_documents(missing),
        "unmapped_requirements": await db.requirements.count_documents(missing),
    }


router = APIRouter(prefix="/api/catalog")


@router.get("/migration", dependencies=[Depends(Authorize("organization.manage_structure"))])
async def migration_status(request: Request):
    """Legacy-association results. They name projects, features and releases across the whole
    organization, so only someone who administers the organization may read them."""
    return request.app.state.migration


async def completed_sessions(db):
    return await db.analysis_sessions.distinct("session_id", {"status": "completed"})


async def grouped(db, collection, match, key, field):
    """{key value: {field value: count}} from one aggregation."""
    cursor = await db[collection].aggregate(
        [{"$match": match}, {"$group": {"_id": {"k": "$" + key, "v": "$" + field}, "n": {"$sum": 1}}}]
    )
    out = {}
    for row in await cursor.to_list():
        out.setdefault(row["_id"]["k"], {})[row["_id"].get("v")] = row["n"]
    return out


@router.get("/{kind}")
async def listing(kind: Kind, request: Request, project_id: str | None = None, who=Depends(Authorize())):
    store = request.app.state.store
    db = store.db
    query = {"organization_id": store.org_id}
    if project_id:
        query["project_id"] = project_id
    if kind == "projects":
        query = {**query, **who.project_query("projects.read", store.org_id)}
    else:
        query = restrict_projects(query, await visible_project_ids(db, who))
    rows = await db[kind].find(query, {"_id": 0}).sort("name", 1).to_list()
    key = KEYS[kind]
    ids = [row[key] for row in rows]
    # Only requirements of completed analyses count. Requirements of an analysis that is still
    # saving, or that failed and is being cleaned up, never reach these totals.
    statuses = await grouped(
        db,
        "requirements",
        {key: {"$in": ids}, "session_id": {"$in": await completed_sessions(db)}},
        key,
        "status",
    )
    if kind == "projects":
        features = await grouped(db, "features", {key: {"$in": ids}}, key, "project_id")
        releases = await grouped(db, "releases", {key: {"$in": ids}}, key, "project_id")
        analyses = await grouped(db, "analysis_sessions", {key: {"$in": ids}}, key, "status")
    # Seeing that a project, feature or release exists (projects.read) is not permission to see what
    # was generated inside it. Requirement totals need requirements.read and analysis totals need
    # discovery.read on that project; without them the figures are left out, never shown as zero.
    readable = await visible_project_ids(db, who, "requirements.read")
    generating = await visible_project_ids(db, who, "discovery.read")
    for row in rows:
        project = row["project_id"]
        found = statuses.get(row[key], {})
        counts = {s: found.get(s, 0) for s in ("pending", "approved", "rejected")}
        counts["total"] = sum(counts.values())
        hidden = []
        if readable is None or project in readable:
            row["counts"] = counts
        else:
            row["counts"] = {}
            hidden.append("requirements")
        if kind == "projects":
            runs = analyses.get(row[key], {})
            row["counts"].update(
                features=sum(features.get(row[key], {}).values()),
                releases=sum(releases.get(row[key], {}).values()),
            )
            if generating is None or project in generating:
                row["counts"].update(
                    analyses=runs.get("completed", 0),
                    failed=runs.get("failed", 0),
                    active=sum(runs.get(s, 0) for s in ("queued", "processing", "failing")),
                )
            else:
                hidden.append("analyses")
            row.setdefault("lifecycle_status", "active")
            row.setdefault("portfolio_id", None)
            row.setdefault("context", "")
            scope = ResourceScope(store.org_id, row.get("portfolio_id"), row["project_id"])
            row["permissions"] = sorted(who.permissions_at(scope))
        if hidden:
            row["restricted_counts"] = hidden
    return rows


@router.post("/{kind}", status_code=201)
async def create(kind: Kind, body: Creation, request: Request, who=Depends(Authorize())):
    store = request.app.state.store
    return await save(store.db, kind, body, store.org_id, who, request_id=_request_id(request))


def _request_id(request):
    return getattr(request.state, "request_id", None)


async def project_of(db, kind, identifier, org_id):
    """The project identifier a catalog record belongs to (itself for a project)."""
    if kind == "projects":
        return identifier
    row = await db[kind].find_one({KEYS[kind]: identifier, "organization_id": org_id}, {"project_id": 1})
    return (row or {}).get("project_id")


@router.get("/{kind}/{identifier}")
async def retrieve(kind: Kind, identifier: str, request: Request, who=Depends(Authorize())):
    store = request.app.state.store
    project = await project_of(store.db, kind, identifier, store.org_id)
    await authorize_project(store.db, who, project, "projects.read")
    row = await store.db[kind].find_one({KEYS[kind]: identifier, "organization_id": store.org_id}, {"_id": 0})
    if not row:
        raise Problem("Record was not found.", 404)
    if kind == "projects":
        row.setdefault("lifecycle_status", "active")
        row.setdefault("portfolio_id", None)
        row.setdefault("context", "")
        row["permissions"] = sorted(
            who.permissions_at(ResourceScope(store.org_id, row.get("portfolio_id"), identifier))
        )
    return row


@router.put("/{kind}/{identifier}")
async def update(kind: Kind, identifier: str, body: Metadata, request: Request, who=Depends(Authorize())):
    store = request.app.state.store
    return await save(store.db, kind, body, store.org_id, who, identifier, request_id=_request_id(request))


# Valid project lifecycle moves. Setup is where a project starts and it is left once: an active or
# archived project never returns to setup, because setup is when a project is still being defined
# and holds no generated work. Archiving is reversible by reactivating.
LIFECYCLE_TRANSITIONS = {
    "setup": ("active", "archived"),
    "active": ("archived",),
    "archived": ("active",),
}


class Activation(Strict):
    status: Literal["active", "archived", "setup"]


@router.post("/projects/{identifier}/lifecycle")
async def set_lifecycle(identifier: str, body: Activation, request: Request, who=Depends(Authorize())):
    """Confirm setup and activate a project, or archive it. Never happens automatically."""
    store = request.app.state.store
    db = store.db
    project, scope = await authorize_project(db, who, identifier, "projects.activate")
    before = project.get("lifecycle_status", "active")
    if before == body.status:
        return {"project_id": identifier, "lifecycle_status": before}
    if body.status not in LIFECYCLE_TRANSITIONS.get(before, ()):
        raise Problem(f"A {before} project cannot move to {body.status}.", 409)
    await db.projects.update_one(
        {"project_id": identifier}, {"$set": {"lifecycle_status": body.status, "updated_at": now()}}
    )
    await audit.record(
        db, who, "project.activate" if body.status == "active" else f"project.{body.status}",
        resource_type="project", resource_id=identifier, portfolio_id=scope.portfolio_id, project_id=identifier,
        before={"lifecycle_status": before}, after={"lifecycle_status": body.status},
        request_id=_request_id(request), scope=scope,
    )
    return {"project_id": identifier, "lifecycle_status": body.status}


class PortfolioAssignment(Strict):
    """Where the project goes, and where the caller last saw it.

    ``expected_portfolio_id`` is required (null means "unassigned") so that two people moving the
    same project cannot overwrite each other: the move applies only if the project is still where
    the caller saw it."""

    portfolio_id: str | None
    expected_portfolio_id: str | None


async def portfolio_label(db, org_id, portfolio_id):
    if portfolio_id is None:
        return None
    row = await db.portfolios.find_one({"portfolio_id": portfolio_id, "organization_id": org_id}, {"portfolio_id": 1, "name": 1})
    return {"portfolio_id": portfolio_id, "name": (row or {}).get("name", portfolio_id)}


async def portfolio_access(db, who, org_id, portfolio_id):
    """People whose access to every project in a portfolio comes from a portfolio-level membership.

    Project-scoped memberships are never part of this: they follow the project wherever it is.
    Names are shown only to a caller who may read that portfolio's users; others get a count."""
    if portfolio_id is None:
        return {"count": 0, "people": []}
    rows = await db.memberships.find(
        {"organization_id": org_id, "scope_type": "portfolio", "scope_id": portfolio_id, "current": True, "status": "active"},
        {"_id": 0, "account_id": 1, "role_id": 1},
    ).to_list()
    result = {"count": len({r["account_id"] for r in rows}), "people": []}
    if who.allows("portfolio_users.read", ResourceScope(org_id, portfolio_id)):
        names = {
            a["account_id"]: a
            async for a in db.accounts.find({"account_id": {"$in": [r["account_id"] for r in rows]}}, {"account_id": 1, "name": 1})
        }
        result["people"] = sorted(
            ({"name": (names.get(r["account_id"]) or {}).get("name") or "Unnamed account", "role_id": r["role_id"]} for r in rows),
            key=lambda x: (x["name"].casefold(), x["role_id"]),
        )
    return result


@router.get("/projects/{identifier}/portfolio-move")
async def preview_portfolio_move(identifier: str, request: Request, target: str | None = None, who=Depends(Authorize())):
    """What moving the project would change, before anyone confirms. Changes nothing.

    Moving never edits memberships. It does change which portfolio-level memberships apply to the
    project: those of the portfolio it leaves stop applying and those of the portfolio it joins start."""
    store = request.app.state.store
    db = store.db
    project, _ = await authorize_project(db, who, identifier, "projects.update")
    target = target or None
    await creation_scope(db, who, store.org_id, target)
    current = project.get("portfolio_id")
    return {
        "project_id": identifier,
        "from": await portfolio_label(db, store.org_id, current),
        "to": await portfolio_label(db, store.org_id, target),
        "changed": current != target,
        "access_ends": await portfolio_access(db, who, store.org_id, current) if current != target else {"count": 0, "people": []},
        "access_begins": await portfolio_access(db, who, store.org_id, target) if current != target else {"count": 0, "people": []},
    }


@router.post("/projects/{identifier}/portfolio")
async def assign_portfolio(identifier: str, body: PortfolioAssignment, request: Request, who=Depends(Authorize())):
    """Move a project into a portfolio, between portfolios, or back to unassigned.

    The caller needs ``projects.update`` where the project is now and ``projects.create`` where it
    is going, so nobody can push a project into a portfolio they cannot administer, or move one
    they cannot see. The change is one conditional update on the portfolio the caller expected,
    so it is atomic and race-safe; repeating a move that already happened changes nothing and
    writes no audit entry. Ownership, requirements, revisions, evidence and memberships are untouched."""
    store = request.app.state.store
    db = store.db
    project, scope = await authorize_project(db, who, identifier, "projects.update")
    target = await creation_scope(db, who, store.org_id, body.portfolio_id)
    current = project.get("portfolio_id")
    if current == body.portfolio_id:
        return {"project_id": identifier, "portfolio_id": current, "previous_portfolio_id": current, "changed": False}
    if current != body.expected_portfolio_id:
        raise Problem("This project was moved by someone else. Refresh and try again.", 409)
    result = await db.projects.update_one(
        {"project_id": identifier, "organization_id": store.org_id, "portfolio_id": body.expected_portfolio_id},
        {"$set": {"portfolio_id": body.portfolio_id, "legacy_unassigned": body.portfolio_id is None, "updated_at": now()}},
    )
    if not result.matched_count:
        raise Problem("This project was moved by someone else. Refresh and try again.", 409)
    await audit.record(
        db, who, "project.assign_portfolio", resource_type="project", resource_id=identifier,
        portfolio_id=body.portfolio_id, project_id=identifier,
        before={"portfolio_id": current}, after={"portfolio_id": body.portfolio_id},
        request_id=_request_id(request), scope=target,
    )
    return {"project_id": identifier, "portfolio_id": body.portfolio_id, "previous_portfolio_id": current, "changed": True}


class DeleteConfirmation(Strict):
    project_name: str


@router.delete("/{kind}/{identifier}")
async def delete_catalog_entry(
    kind: Kind, identifier: str, body: DeleteConfirmation, request: Request, who=Depends(Authorize())
):
    """Permanently delete one project, feature or release and the work created under it.

    The caller must repeat the exact name of the project, otherwise nothing is deleted. A project
    takes its features and releases with it; a feature or release leaves its project and the other
    kind in place. In every case the analyses under it go too, with their requirements, sources,
    segments, revisions and LLM usage. Nothing is deleted while one of those analyses is running.
    """
    store = request.app.state.store
    db = store.db
    # Both lookups apply the caller's access, so another team's record is "not found".
    parent = await project_of(db, kind, identifier, store.org_id)
    project, rscope = await authorize_project(db, who, parent, "projects.delete")
    row = await db[kind].find_one({KEYS[kind]: identifier, "organization_id": store.org_id}, {"_id": 0})
    if not row:
        raise Problem("Record was not found.", 404)
    if body.project_name != project["name"]:
        raise Problem("Type the exact project name to confirm deletion.", 422)
    scope = {"project_id": project["project_id"]}
    if kind != "projects":
        scope[KEYS[kind]] = identifier
    running = {**scope, "status": {"$in": ["queued", "processing", "failing"]}}
    if await db.analysis_sessions.find_one(running, {"_id": 1}):
        raise Problem("Wait for the affected analyses to finish before deleting.", 409)
    # The catalog record goes last: an interrupted deletion leaves it in place, so it can be retried.
    sessions = [s["session_id"] async for s in db.analysis_sessions.find(scope, {"session_id": 1})]
    for sid in sessions:
        await store.delete_session(sid)
    requirements = [r["requirement_id"] async for r in db.requirements.find(scope, {"requirement_id": 1})]
    for rid in requirements:
        await store.delete_requirement(rid)
    if kind == "projects":
        for child in ("features", "releases"):
            await db[child].delete_many(scope)
    await db[kind].delete_one({KEYS[kind]: identifier, "organization_id": store.org_id})
    if kind == "projects":
        # Access to a project that no longer exists must not linger as a dangling grant.
        await db.memberships.update_many(
            {"scope_type": "project", "scope_id": identifier, "current": True},
            {"$set": {"status": "removed", "current": False, "removed_at": now(), "updated_at": now()}},
        )
        await db.workflow_actions.delete_many({"project_id": identifier})
        await rbac_service.invalidate_for_scope(
            db, store.org_id, "project", identifier, "The invited project was deleted."
        )
    await audit.record(
        db, who, f"{kind.removesuffix('s')}.delete", resource_type=kind.removesuffix("s"), resource_id=identifier,
        portfolio_id=rscope.portfolio_id, project_id=project["project_id"], before={"name": row["name"]},
        request_id=_request_id(request), scope=rscope,
    )
    return {"status": "deleted"}
