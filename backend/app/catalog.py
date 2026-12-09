"""Project metadata, server-owned context validation and legacy mapping."""

import unicodedata
from typing import Literal

from fastapi import APIRouter, Request
from pymongo.errors import DuplicateKeyError

from .access import account_id, project_filter, restrict_projects, visible_project_ids
from .db import now, uid
from .models import Problem, Short, Strict

Kind = Literal["projects", "features", "releases"]
KEYS = {"projects": "project_id", "features": "feature_id", "releases": "release_id"}
CONTEXT = tuple(KEYS.values())


class Metadata(Strict):
    name: Short
    description: str = ""


class Creation(Metadata):
    project_id: str | None = None


def normalized(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


async def validate(db, context, org_id):
    """Server-side ownership check: the project belongs to the workspace organization and the
    feature and release both belong to that project. MongoDB validators cannot enforce this."""
    if any(not isinstance(context.get(key), str) or not context[key] for key in CONTEXT):
        raise Problem("Select a project, feature and release.", 422)
    if not await db.projects.find_one(
        {"project_id": context["project_id"], "organization_id": org_id, **project_filter()}
    ):
        raise Problem("Project was not found.", 422)
    for kind in ("features", "releases"):
        if not await db[kind].find_one(
            {KEYS[kind]: context[KEYS[kind]], "project_id": context["project_id"]}
        ):
            raise Problem("Feature and release must belong to the selected project.", 422)
    return context


async def save(db, kind, body, org_id, identifier=None):
    key = KEYS[kind]
    reach = project_filter()
    values = body.model_dump(exclude={"project_id"})
    values.update(normalized_name=normalized(body.name), updated_at=now())
    if not values["normalized_name"]:
        raise Problem("Enter a name.", 422)
    if len(body.description) > 4000:
        raise Problem("Description is limited to 4,000 characters.", 422)
    try:
        if identifier:
            owned = reach if kind == "projects" else {}
            if kind != "projects" and reach:
                parent = await db[kind].find_one({key: identifier}, {"project_id": 1})
                if not parent or not await db.projects.find_one(
                    {"project_id": parent.get("project_id"), **reach}, {"_id": 1}
                ):
                    raise Problem("Record was not found.", 404)
            result = await db[kind].update_one(
                {key: identifier, "organization_id": org_id, **owned}, {"$set": values}
            )
            if not result.matched_count:
                raise Problem("Record was not found.", 404)
        else:
            if kind != "projects":
                if not isinstance(body.project_id, str) or not await db.projects.find_one(
                    {"project_id": body.project_id, "organization_id": org_id, **reach}
                ):
                    raise Problem("Select a valid parent project.", 422)
                values["project_id"] = body.project_id
            identifier = uid(key.removesuffix("_id").upper())
            # Ownership is assigned by the server, never taken from the request.
            values.update({key: identifier, "organization_id": org_id, "created_at": values["updated_at"]})
            if kind == "projects":
                # The owner comes from the authenticated session, never from the request body.
                values["owner_account_id"] = account_id()
            await db[kind].insert_one(values)
    except DuplicateKeyError:
        raise Problem("This name already exists in the selected scope.", 409) from None
    return await db[kind].find_one({key: identifier}, {"_id": 0})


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


@router.get("/migration")
async def migration_status(request: Request):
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
async def listing(kind: Kind, request: Request, project_id: str | None = None):
    store = request.app.state.store
    db = store.db
    query = {"organization_id": store.org_id}
    if project_id:
        query["project_id"] = project_id
    if kind == "projects":
        query.update(project_filter())
    else:
        query = restrict_projects(query, await visible_project_ids(db, store.org_id))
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
    for row in rows:
        found = statuses.get(row[key], {})
        counts = {s: found.get(s, 0) for s in ("pending", "approved", "rejected")}
        row["counts"] = {**counts, "total": sum(counts.values())}
        if kind == "projects":
            runs = analyses.get(row[key], {})
            row["counts"].update(
                features=sum(features.get(row[key], {}).values()),
                releases=sum(releases.get(row[key], {}).values()),
                analyses=runs.get("completed", 0),
                failed=runs.get("failed", 0),
                active=sum(runs.get(s, 0) for s in ("queued", "processing", "failing")),
            )
    return rows


@router.post("/{kind}", status_code=201)
async def create(kind: Kind, body: Creation, request: Request):
    store = request.app.state.store
    return await save(store.db, kind, body, store.org_id)


@router.get("/{kind}/{identifier}")
async def retrieve(kind: Kind, identifier: str, request: Request):
    store = request.app.state.store
    query = {KEYS[kind]: identifier, "organization_id": store.org_id}
    if kind == "projects":
        query.update(project_filter())
    else:
        query = restrict_projects(query, await visible_project_ids(store.db, store.org_id))
    row = await store.db[kind].find_one(query, {"_id": 0})
    if not row:
        raise Problem("Record was not found.", 404)
    return row


@router.put("/{kind}/{identifier}")
async def update(kind: Kind, identifier: str, body: Metadata, request: Request):
    store = request.app.state.store
    return await save(store.db, kind, body, store.org_id, identifier)


class DeleteConfirmation(Strict):
    project_name: str


@router.delete("/{kind}/{identifier}")
async def delete_catalog_entry(kind: Kind, identifier: str, body: DeleteConfirmation, request: Request):
    """Permanently delete one project, feature or release and the work created under it.

    The caller must repeat the exact name of the project, otherwise nothing is deleted. A project
    takes its features and releases with it; a feature or release leaves its project and the other
    kind in place. In every case the analyses under it go too, with their requirements, sources,
    segments, revisions and LLM usage. Nothing is deleted while one of those analyses is running.
    """
    store = request.app.state.store
    db = store.db
    # Both lookups apply the caller's project visibility, so another member's record is "not found".
    row = await retrieve(kind, identifier, request)
    project = row if kind == "projects" else await retrieve("projects", row["project_id"], request)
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
    return {"status": "deleted"}
