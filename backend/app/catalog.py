"""Project metadata, server-owned context validation and legacy mapping."""

import unicodedata
from typing import Literal

from fastapi import APIRouter, Request
from pymongo.errors import DuplicateKeyError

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


async def validate(db, context):
    if any(not isinstance(context.get(key), str) or not context[key] for key in CONTEXT):
        raise Problem("Select a project, feature and release.", 422)
    if not await db.projects.find_one({"project_id": context["project_id"]}):
        raise Problem("Project was not found.", 422)
    for kind in ("features", "releases"):
        if not await db[kind].find_one(
            {KEYS[kind]: context[KEYS[kind]], "project_id": context["project_id"]}
        ):
            raise Problem("Feature and release must belong to the selected project.", 422)
    return context


async def save(db, kind, body, identifier=None):
    key = KEYS[kind]
    values = body.model_dump(exclude={"project_id"})
    values.update(normalized_name=normalized(body.name), updated_at=now())
    if not values["normalized_name"]:
        raise Problem("Enter a name.", 422)
    if len(body.description) > 4000:
        raise Problem("Description is limited to 4,000 characters.", 422)
    try:
        if identifier:
            result = await db[kind].update_one({key: identifier}, {"$set": values})
            if not result.matched_count:
                raise Problem("Record was not found.", 404)
        else:
            if kind != "projects":
                if not await db.projects.find_one({"project_id": body.project_id}):
                    raise Problem("Select a valid parent project.", 422)
                values["project_id"] = body.project_id
            identifier = uid(key.removesuffix("_id").upper())
            values.update({key: identifier, "created_at": now()})
            await db[kind].insert_one(values)
    except DuplicateKeyError:
        raise Problem("This name already exists in the selected scope.", 409) from None
    return await db[kind].find_one({key: identifier}, {"_id": 0})


async def migrate(db):
    for kind, key in KEYS.items():
        await db[kind].create_index(key, unique=True)
        scope = [] if kind == "projects" else [("project_id", 1)]
        await db[kind].create_index(scope + [("normalized_name", 1)], unique=True)
    for name in ("requirements", "analysis_sessions"):
        await db[name].create_index([(key, 1) for key in CONTEXT])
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


@router.get("/{kind}")
async def listing(kind: Kind, request: Request, project_id: str | None = None):
    db = request.app.state.store.db
    query = {"project_id": project_id} if project_id else {}
    rows = await db[kind].find(query, {"_id": 0}).sort("name", 1).to_list()
    key = KEYS[kind]
    for row in rows:
        # Requirements exist only once an analysis completes, so failed or unfinished analyses
        # never inflate these counts.
        scope = {key: row[key]}
        counts = {
            s: await db.requirements.count_documents(dict(scope, status=s))
            for s in ("pending", "approved", "rejected")
        }
        row["counts"] = {**counts, "total": sum(counts.values())}
        if kind == "projects":
            row["counts"].update(
                features=await db.features.count_documents(scope),
                releases=await db.releases.count_documents(scope),
                analyses=await db.analysis_sessions.count_documents(
                    dict(scope, status="completed")
                ),
                failed=await db.analysis_sessions.count_documents(dict(scope, status="failed")),
                active=await db.analysis_sessions.count_documents(
                    dict(scope, status={"$in": ["queued", "processing", "failing"]})
                ),
            )
    return rows


@router.post("/{kind}", status_code=201)
async def create(kind: Kind, body: Creation, request: Request):
    return await save(request.app.state.store.db, kind, body)


@router.get("/{kind}/{identifier}")
async def retrieve(kind: Kind, identifier: str, request: Request):
    row = await request.app.state.store.db[kind].find_one({KEYS[kind]: identifier}, {"_id": 0})
    if not row:
        raise Problem("Record was not found.", 404)
    return row


@router.put("/{kind}/{identifier}")
async def update(kind: Kind, identifier: str, body: Metadata, request: Request):
    return await save(request.app.state.store.db, kind, body, identifier)
