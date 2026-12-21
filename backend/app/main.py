import asyncio
import logging
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from filelock import FileLock, Timeout
from pymongo.errors import PyMongoError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..functional_testing import access_routes as functional_access_routes
from ..functional_testing import defect_routes, smoke_routes
from ..functional_testing import router as functional_routes
from ..functional_testing.external import router as environment_routes
from ..functional_testing.service import FunctionalTests
from . import quality, testdesign
from .access import FORBIDDEN, Authorize, ProjectAccess, ProjectContext, principal_of
from .ai import Provider, Usage
from .auth import RequireSession, make_router
from .budget import EXHAUSTED, Budget, Ledger
from .catalog import CONTEXT, migrate, router, validate
from .config import STATE, settings
from .db import Store, now, uid
from .evaluation import assess, related_for, retrieved
from .federated import Verifier
from .jobs import Jobs
from .models import (
    Content,
    Decision,
    Guard,
    Instruction,
    Preferences,
    Problem,
    ProviderTest,
    Revision,
    Rewrite,
    Summary,
)
from .processors import FORMATS
from .providers import PROFILES, validate_model
from .rbac import onboarding
from .requirement_template import Template, add_note, cited, harmonize, keep_sources, restore
from .routers import access as access_routes
from .routers import notifications as notification_routes
from .routers import organization as organization_routes
from .template_sections import authoring_checklist, empty_sections

log = logging.getLogger("requirements_studio")


class LocalRequests:
    def __init__(self, app, cfg):
        self.app = app
        self.cfg = cfg

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])

        async def error(code, message):
            await JSONResponse({"detail": message}, status_code=code)(scope, receive, send)

        origin = headers.get(b"origin", b"").decode("latin1")
        if (
            origin
            and origin not in self.cfg.origins
            and origin != self.cfg.demo_origin
            and origin
            not in {f"http://{h}:{self.cfg.backend_port}" for h in ("localhost", "127.0.0.1")}
        ):
            return await error(403, "This origin is not allowed.")
        limit = self.cfg.max_total_upload_size_mb * 1024**2 + 1024**2
        if int(headers.get(b"content-length", 0)) > limit:
            return await error(413, "Request exceeds the total upload limit.")
        size = 0

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise HTTPException(413, "Request exceeds the total upload limit.")
            return message

        await self.app(scope, limited, send)


Project = Annotated[str, Query(min_length=1, max_length=80)]


def query_context(query):
    return {k: query[k] for k in ("organization_id", "project_id", "feature_id", "release_id") if k in query}


def make_app(cfg=None, provider=None, verifier=None):
    cfg = cfg or settings()
    provider = provider or Provider(cfg)
    # Federated verification is created once; tests replace app.state.verifier with a stub.
    verifier = verifier or Verifier(cfg)

    @asynccontextmanager
    async def lifespan(app):
        STATE.mkdir(exist_ok=True)
        lock = FileLock(STATE / (cfg.mongodb_database + ".lock"))
        try:
            lock.acquire(timeout=0)
        except Timeout:
            raise RuntimeError(
                "Requirements Studio already has an active worker for this database."
            ) from None
        store = Store(cfg)
        jobs = Jobs(store, provider)
        app.state.store = store
        app.state.jobs = jobs
        functional = FunctionalTests(store, provider) if cfg.functional_tests_enabled else None
        app.state.functional = functional
        if functional:
            functional.embedder = jobs.retriever.embedder
        try:
            app.state.migration = await store.setup(migrate)
            provider.ledger = Ledger(store.db, cfg.llm_spend_allowance_usd)
            await provider.ledger.open()
            await store.recover_deletions()
            await store.reconcile()
            # Finish any role assignment that was interrupted, and recreate missing notifications.
            await onboarding.recover_activations(store.db, store.org_id, everything=True)
            await onboarding.pending_accounts(store.db, store.org_id)
            await jobs.start()
            if functional:
                await functional.start()
            yield
        finally:
            if functional:
                await functional.stop()
            await jobs.stop()
            await provider.close()
            await store.client.close()
            lock.release()

    app = FastAPI(title="Requirements Studio", version="1.0", lifespan=lifespan)
    # Available before startup finishes: the sign-in screen asks which providers are offered.
    app.state.verifier = verifier
    app.include_router(router)
    app.include_router(make_router(cfg))
    app.include_router(access_routes.router)
    app.include_router(organization_routes.router)
    app.include_router(notification_routes.router)
    app.include_router(testdesign.router)
    if cfg.functional_tests_enabled:
        app.include_router(functional_routes.router)
        app.include_router(environment_routes.router)
        app.include_router(defect_routes.router)
        app.include_router(defect_routes.consolidated)
        app.include_router(smoke_routes.router)
        app.include_router(functional_access_routes.router)
    # Authorization runs inside the origin and size checks.
    app.add_middleware(RequireSession, cfg=cfg)
    app.add_middleware(LocalRequests, cfg=cfg)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.exception_handler(Problem)
    async def problem(request, exc):
        return JSONResponse({"detail": exc.message}, status_code=exc.code)

    @app.exception_handler(PyMongoError)
    async def database_error(request, exc):
        return JSONResponse(
            {"detail": "Database operation failed. Check the native MongoDB service."},
            status_code=503,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Invalid fields. Check the submitted values and version."}, status_code=422
        )

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/workspace", dependencies=[Depends(Authorize(member=True))])
    async def workspace():
        """The workspace organization shown in the application shell."""
        org = app.state.store.organization
        return {k: org.get(k) for k in ("organization_id", "name", "description", "status")}

    @app.get("/api/health/database", dependencies=[Depends(Authorize("settings.manage"))])
    async def db_health():
        await app.state.store.db.command("ping")
        return {"status": "connected", "database": cfg.mongodb_database}

    @app.get("/api/settings", dependencies=[Depends(Authorize(member=True))])
    async def config():
        prefs = await app.state.store.prefs()
        name = prefs["provider"]
        return {
            **prefs,
            "provider_label": PROFILES[name].label if name in PROFILES else name,
            "base_url": cfg.provider_base_url(name) if name in PROFILES else "",
            "local": cfg.provider_local(name) if name in PROFILES else False,
            "configured": cfg.configured(name) if name in PROFILES else False,
            "output_mode": cfg.provider_output_mode(name),
            "providers": cfg.summaries(),
            "speech_model": cfg.whisper_model,
            "device": cfg.whisper_device,
            "compute": cfg.whisper_compute_type,
            "max_files": cfg.max_files_per_analysis,
            "max_file_mb": cfg.max_upload_size_mb,
            "max_total_mb": cfg.max_total_upload_size_mb,
        }

    def choose(name):
        if name not in PROFILES:
            raise Problem("Unsupported provider.", 422)
        return name

    async def selection(body=None):
        """Resolve a provider and model from a request body, falling back to saved preferences."""
        prefs = await app.state.store.prefs()
        name = choose((body.provider if body and body.provider else prefs["provider"]) or "")
        model = (
            (body.model if body and body.model else None)
            or prefs["models"].get(name)
            or cfg.provider_model(name)
        )
        return name, (model or "").strip(), prefs

    @app.get("/api/settings/providers", dependencies=[Depends(Authorize(member=True))])
    async def provider_list():
        return cfg.summaries()

    @app.get("/api/settings/models", dependencies=[Depends(Authorize("settings.manage"))])
    async def provider_models(name: Annotated[str, Query(max_length=40)] = ""):
        name, model, _prefs = await selection(ProviderTest(provider=name or None))
        if not cfg.configured(name):
            return {
                "provider": name,
                "models": [],
                "reachable": False,
                "source": "manual",
                "detail": "Not configured. Add this provider's API key to the local .env file.",
            }
        try:
            found = await provider.models(cfg.resolve(name, model))
        except Problem as exc:
            return {
                "provider": name,
                "models": [],
                "reachable": False,
                "source": "manual",
                "detail": exc.message,
            }
        return {
            "provider": name,
            "models": found,
            "reachable": True,
            "source": "discovery" if found else "manual",
            "detail": "" if found else "This provider listed no models. Enter one manually.",
        }

    @app.put("/api/settings", dependencies=[Depends(Authorize("settings.manage"))])
    async def update(body: Preferences):
        # Shared provider configuration and credentials need settings.manage.
        store = app.state.store
        current = await store.prefs()
        name = choose(body.provider or current["provider"])
        if not cfg.configured(name):
            raise Problem(
                "This provider is not configured on the server. Add its API key to the local "
                ".env file and restart the backend.",
                422,
            )
        model = validate_model(body.model.strip())
        models = dict(current["models"], **{name: model})
        await store.db.preferences.update_one(
            {"_id": "active"},
            {
                "$set": {
                    "provider": name,
                    "model": model,
                    "models": models,
                    "beam_size": body.beam_size,
                    "vad_filter": body.vad_filter,
                }
            },
            upsert=True,
        )
        return await config()

    @app.post("/api/settings/test", dependencies=[Depends(Authorize("settings.manage"))])
    async def connection(body: ProviderTest | None = None):
        """Basic connectivity and structured-output compatibility are reported separately."""
        name, model, _prefs = await selection(body)
        target = cfg.resolve(name, validate_model(model))
        usage = Usage(target.provider)
        usage.budget = Budget.configured(cfg)
        try:
            await provider.reachable(target, usage)
            structured, detail = "ok", ""
            try:
                await provider.ask(
                    target,
                    "Return a one-sentence JSON summary.",
                    {"text": "Synthetic connection check."},
                    Summary,
                    usage,
                    "connection_test",
                )
            except Problem as exc:
                # A refused request says nothing about what the model supports.
                if exc.category == EXHAUSTED:
                    raise
                structured, detail = "unsupported", exc.message
        finally:
            if usage.records:
                await app.state.store.db.llm_requests.insert_many(
                    [dict(row, kind="connection_test") for row in usage.records]
                )
        return {
            "status": "connected",
            "provider": name,
            "model": model,
            "local": target.local,
            "connectivity": "ok",
            "structured_output": structured,
            "detail": detail,
        }

    @app.post(
        "/api/analyses",
        status_code=202,
        # Any member may reach the handler; validate() then requires discovery.generate on the project.
        dependencies=[Depends(Authorize(member=True))],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "project_id": {"type": "string"},
                                "feature_id": {"type": "string"},
                                "release_id": {"type": "string"},
                                "context": {"type": "string"},
                                "files": {
                                    "type": "array",
                                    "items": {"type": "string", "format": "binary"},
                                },
                                "kinds": {"type": "array", "items": {"type": "string"}},
                            },
                        }
                    }
                },
            }
        },
    )
    async def create(request: Request):
        who = principal_of(request)
        jobs = app.state.jobs
        store = app.state.store
        selected = await store.prefs()
        chosen = selected["provider"]
        if chosen not in PROFILES or not cfg.configured(chosen):
            raise Problem(
                f"Set {chosen.upper()}_API_KEY or LLM_API_KEY in the local .env file and "
                "restart the backend.",
                503,
            )
        target = cfg.resolve(chosen, validate_model(selected["model"]))
        if jobs.uploads + jobs.queue.qsize() >= jobs.queue.maxsize:
            raise Problem(
                "Local processing queue is full. Try again after an analysis finishes.", 429
            )
        jobs.uploads += 1
        sid = uid("SESSION")
        directory = jobs.base / sid
        keep = False
        try:
            directory.mkdir()
            async with request.form(
                max_files=cfg.max_files_per_analysis,
                max_fields=cfg.max_files_per_analysis + 5,
                max_part_size=512 * 1024,
            ) as form:
                association = await validate(
                    store.db, {key: form.get(key) for key in CONTEXT}, store.org_id, who
                )
                files = form.getlist("files")
                kinds = form.getlist("kinds")
                context = form.get("context", "")
                if not isinstance(context, str) or len(context) > 120000:
                    raise Problem("Text context is limited to 120,000 characters.", 422)
                if not context.strip() and not files:
                    raise Problem("Add text or at least one file.", 422)
                if len(kinds) != len(files):
                    raise Problem("Supply one source kind for each file.", 422)
                sources = []
                total = 0

                def add(kind, name, ext):
                    src = dict(
                        source_id=uid("SOURCE"),
                        session_id=sid,
                        source_type=kind,
                        filename=name,
                        extension=ext,
                        position=len(sources),
                        status="queued",
                        size=0,
                    )
                    sources.append(src)
                    return src, directory / (src["source_id"] + ext)

                if context.strip():
                    src, path = add("text", "Text context", ".txt")
                    src["size"] = path.write_bytes(context.encode("utf8"))
                    total += src["size"]
                for file, kind in zip(files, kinds, strict=True):
                    if (
                        not isinstance(file, UploadFile)
                        or not isinstance(kind, str)
                        or kind not in FORMATS
                    ):
                        raise Problem("Unknown file source type.", 422)
                    name = file.filename or ""
                    if (
                        len(name) > 240
                        or not name
                        or any(c in name for c in "/\\:")
                        or any(ord(c) < 32 for c in name)
                    ):
                        raise Problem("Invalid filename.", 422)
                    ext = Path(name).suffix.lower()
                    if ext not in FORMATS[kind]:
                        raise Problem(f"Unsupported {kind} file extension.", 415)
                    src, path = add(kind, name, ext)
                    with path.open("xb") as output:
                        while block := await file.read(1024 * 1024):
                            total += len(block)
                            src["size"] += len(block)
                            if (
                                src["size"] > cfg.max_upload_size_mb * 1024**2
                                or total > cfg.max_total_upload_size_mb * 1024**2
                            ):
                                raise Problem("Upload size limit exceeded.", 413)
                            await asyncio.to_thread(output.write, block)
                    if not src["size"]:
                        raise Problem("Empty file received.", 422)
            t = now()
            session = dict(
                **association,
                organization_id=store.org_id,
                session_id=sid,
                created_by=who.account_id if who.kind == "account" else getattr(request.state, "account", None),
                completed_at=None,
                created_at=t,
                updated_at=t,
                status="queued",
                stage="Queued",
                summary="",
                count=0,
                generated_count=0,
                source_count=len(sources),
                configuration={
                    **target.snapshot(),
                    "beam_size": selected["beam_size"],
                    "vad_filter": selected["vad_filter"],
                },
                provider=target.provider,
                model=target.model,
            )
            await store.db.analysis_sessions.insert_one(session.copy())
            try:
                await store.db.sources.insert_many(sources)
                jobs.queue.put_nowait(sid)
                keep = True
            except Exception:
                await jobs.fail(sid, "Could not stage the uploaded sources. Submit again.")
                raise
            return session
        finally:
            jobs.uploads -= 1
            if not keep:
                shutil.rmtree(directory, ignore_errors=True)

    async def coverage(ids):
        """Evaluation coverage counted from the records that exist now.

        Stored totals describe the original analysis, so rewrites, reevaluations and deletions
        would otherwise leave stale counts on screen.
        """
        cursor = await app.state.store.db.requirements.aggregate(
            [
                {"$match": {"session_id": {"$in": list(ids)}}},
                {
                    "$group": {
                        "_id": "$session_id",
                        "total": {"$sum": 1},
                        "scored": {
                            "$sum": {
                                "$cond": [
                                    {"$gt": ["$evaluation.alignment_score", None]},
                                    1,
                                    0,
                                ]
                            }
                        },
                    }
                },
            ]
        )
        return {row["_id"]: row for row in await cursor.to_list()}

    def counted(item, found):
        row = found.get(item["session_id"]) or {}
        scored = row.get("scored", 0)
        return {
            **item,
            "evaluated_count": scored,
            "unevaluated_count": max(row.get("total", 0) - scored, 0),
        }

    async def scope(access, feature_id=None, release_id=None):
        """The query for one authorized project of the workspace organization, optionally narrowed
        to a feature and release that belong to it. The route guard has already authorized the
        project, so a project the caller cannot read never gets this far: it is simply not found,
        whatever identifier the request carries."""
        store = app.state.store
        project_id = access.project["project_id"]
        query = {"organization_id": store.org_id, "project_id": project_id}
        for kind, key, value in (("features", "feature_id", feature_id), ("releases", "release_id", release_id)):
            if value:
                if not await store.db[kind].find_one({key: value, "project_id": project_id}, {"_id": 1}):
                    raise Problem("Feature and release must belong to the selected project.", 422)
                query[key] = value
        return query

    def need(access, permission):
        """Refuse unless the caller holds ``permission`` on the already-authorized project."""
        if not access.principal.allows(permission, access.scope):
            raise Problem(FORBIDDEN, 403)

    async def owned_session(sid, project_id, required=True):
        store = app.state.store
        item = await store.db.analysis_sessions.find_one(
            {"session_id": sid, "project_id": project_id, "organization_id": store.org_id}, {"_id": 0}
        )
        if not item and required:
            raise Problem("Analysis was not found in this project.", 404)
        return item

    @app.get("/api/analyses")
    async def history(
        access: Annotated[ProjectContext, Depends(ProjectAccess("discovery.read"))],
        feature_id: str | None = None,
        release_id: str | None = None,
    ):
        query = await scope(access, feature_id, release_id)
        items = (
            await app.state.store.db.analysis_sessions.find(query, {"_id": 0})
            .sort("created_at", -1)
            .to_list()
        )
        found = await coverage([item["session_id"] for item in items])
        return [counted(item, found) for item in items]

    @app.get("/api/analyses/{sid}")
    async def session(sid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("discovery.read"))]):
        db = app.state.store.db
        project_id = access.project["project_id"]
        item = await owned_session(sid, project_id)
        item["sources"] = (
            await db.sources.find({"session_id": sid}, {"_id": 0, "extension": 0})
            .sort("position", 1)
            .to_list()
        )
        return counted(item, await coverage([sid]))

    @app.get("/api/analyses/{sid}/inputs")
    async def analysis_inputs(sid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("discovery.read"))]):
        """What the model was given: each source with the extracted text segments it was sent."""
        db = app.state.store.db
        project_id = access.project["project_id"]
        await owned_session(sid, project_id)
        sources = await db.sources.find({"session_id": sid}, {"_id": 0, "extension": 0}).sort("position", 1).to_list()
        segments = {}
        async for row in db.source_segments.find({"session_id": sid}, {"_id": 0, "session_id": 0}).sort("_id", 1):
            segments.setdefault(row["source_id"], []).append(row)
        return [dict(source, segments=segments.get(source["source_id"], [])) for source in sources]

    @app.get("/api/requirements")
    async def requirements(
        access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.read"))],
        session_id: str | None = None,
        approved: bool = False,
        feature_id: str | None = None,
        release_id: str | None = None,
        status: str | None = None,
        q: Annotated[str, Query(max_length=240)] = "",
    ):
        project_id = access.project["project_id"]
        query = await scope(access, feature_id, release_id)
        if status:
            query["status"] = status
        completed = await app.state.store.db.analysis_sessions.distinct(
            "session_id", {**query_context(query), "status": "completed"}
        )
        query["session_id"] = {"$in": completed}
        if session_id:
            item = await owned_session(session_id, project_id)
            if item["status"] != "completed":
                return []
            query["session_id"] = session_id
        if approved:
            query["status"] = "approved"
        if q:
            query["$or"] = [
                {field: {"$regex": re.escape(q), "$options": "i"}}
                for field in ("requirement_id", "title", "description")
            ]
        return (
            await app.state.store.db.requirements.find(query, {"_id": 0, "history": 0})
            .sort("updated_at", -1)
            .to_list()
        )

    mutation_lock = asyncio.Lock()

    @app.middleware("http")
    async def serialize_review(request, call_next):
        path = request.url.path
        # Catalog changes and new analyses join the review mutations, so deleting a project, feature
        # or release can never race an analysis that is being created inside it.
        if request.method in {"POST", "PUT", "DELETE"} and (
            request.method == "DELETE"
            or path == "/api/analyses"
            or path.startswith(("/api/catalog/", "/api/requirements/"))
        ):
            async with mutation_lock:
                return await call_next(request)
        return await call_next(request)

    @app.delete("/api/analyses/{sid}")
    async def delete_session(sid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.delete"))]):
        project_id = access.project["project_id"]
        db = app.state.store.db
        # Idempotent within the project; an analysis of another project is never touched.
        if await db.analysis_sessions.find_one({"session_id": sid}, {"_id": 1}):
            await owned_session(sid, project_id)
        await app.state.store.delete_session(sid)
        return {"status": "deleted"}

    @app.delete("/api/requirements/{rid}")
    async def delete_requirement(rid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.delete"))]):
        row = await app.state.store.db.requirements.find_one({"requirement_id": rid})
        if row:
            await ready(rid, access)
        await app.state.store.delete_requirement(rid)
        return {"status": "deleted"}

    async def ready(rid, access):
        store = app.state.store
        project_id = access.project["project_id"]
        # The project was authorized first by the route guard: an unauthorized project is not
        # found, so a guessed requirement identifier cannot be probed against another workspace.
        item = await store.get(rid)
        if item.get("project_id") != project_id or item.get("organization_id") != store.org_id:
            raise Problem("Requirement was not found in this project.", 404)
        if not await app.state.store.db.analysis_sessions.find_one(
            {"session_id": item["session_id"], "status": "completed"}, {"_id": 1}
        ):
            raise Problem("Analysis is not ready for review.", 409)
        return item

    @app.get("/api/requirements/{rid}")
    async def record(rid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.read"))]):
        return await ready(rid, access)

    @app.get("/api/requirements/{rid}/history")
    async def revisions(rid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.read"))]):
        await ready(rid, access)
        return await app.state.store.history(rid)

    def actor(request):
        return getattr(request.state, "account", None)

    @app.post("/api/requirements/{rid}/decision")
    async def decision(
        rid: str,
        access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.read"))],
        body: Decision,
        request: Request,
    ):
        await ready(rid, access)
        # Deciding is a separate, explicitly granted authority for each outcome.
        need(access, "requirements.approve" if body.status == "approved" else "requirements.reject")
        return await app.state.store.change(
            rid, body, body.status, actor=actor(request), reason=body.reason
        )

    @app.post("/api/requirements/{rid}/proposal")
    async def proposal(
        rid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.rewrite"))], body: Instruction
    ):
        item = await ready(rid, access)
        if item["status"] == "approved":
            raise Problem("Approved requirements are frozen.", 409)
        if (
            item["version"] != body.version
            or item["status"] != body.expected_status
            or item["sequence"] != body.sequence
        ):
            raise Problem("Requirement changed. Refresh and try again.", 409)
        name, model, _prefs = await selection()
        target = cfg.resolve(name, validate_model(model))
        usage = Usage(target.provider, item["session_id"])
        usage.budget = Budget.configured(cfg)
        passages = await supplements(item, usage)
        try:
            proposed = await provider.template(
                target,
                "rewrite",
                {
                    # Legacy records have no template; the rewrite then stays flat rather
                    # than inventing one, and the reviewer sees it as unrecorded.
                    # The people-authored sections are not part of what a model rewrites.
                    "original": {k: item.get(k) for k in Content.model_fields if k != "sections"},
                    "sources": item["sources"],
                    "instructions": body.instructions,
                    # Read-only background from the same analysis; it cannot be cited.
                    "context": [
                        {"segment_id": p["segment_id"], "segment_text": p["segment_text"]} for p in passages
                    ],
                },
                Rewrite,
                usage,
                "rewrite",
            )
            return proposal_content(item, proposed)
        finally:
            await metrics(usage, rid, "rewrite")

    def proposal_content(item, proposed):
        content = proposed.model_dump()
        # A rewrite never touches the people-authored sections; confirming it keeps them.
        content["sections"] = item.get("sections")
        if item.get("template") is None:
            # A rewrite never creates a template for a record that was written without one.
            content["template"] = None
            return content
        sections = set(Template.model_fields) - {"template_version"}
        if proposed.template is None or sections - proposed.template.model_fields_set:
            raise Problem("The provider returned an incomplete requirement template. Try again.", 502)
        # Anything the rewrite left out is kept from the stored requirement, not erased.
        content["template"] = restore(item["template"], proposed.template)
        harmonize(content)
        if keep_sources(content, evidence_ids(item)):
            add_note(content, "An unrecognized source reference was removed from the template.")
        return content

    def evidence_ids(item):
        """The references a requirement may cite: its evidence and what it already holds."""
        return {s.get("segment_id") for s in item["sources"]} | cited(item.get("template"))

    async def supplements(item, usage):
        """Retrieved passages of this requirement's own, already authorized analysis."""
        if not cfg.rag_enabled or not cfg.rag_top_k:
            return []
        session = await app.state.store.db.analysis_sessions.find_one(
            {"session_id": item["session_id"], "project_id": item["project_id"],
             "organization_id": item["organization_id"]}
        )
        if not session:
            return []
        try:
            corpus = await app.state.jobs.retriever.corpus(session)
            passages = await asyncio.to_thread(related_for, corpus, item, item["sources"], cfg)
        except Exception as exc:
            log.warning("retrieval failed: %s", type(exc).__name__)
            return []
        usage.retrieval = corpus.metrics
        return passages

    async def metrics(usage, rid, kind):
        if usage.records:
            await app.state.store.db.llm_requests.insert_many(
                [dict(row, requirement_id=rid, kind=kind) for row in usage.records]
            )

    @app.post("/api/requirements/{rid}/reevaluation")
    async def reevaluation(
        rid: str,
        access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.reevaluate"))],
        body: Guard,
        request: Request,
    ):
        store = app.state.store
        item = await ready(rid, access)
        if item["status"] == "approved":
            raise Problem("Approved requirements are frozen.", 409)
        if (
            item["version"] != body.version
            or item["status"] != body.expected_status
            or item["sequence"] != body.sequence
        ):
            raise Problem("Requirement changed. Refresh and try again.", 409)
        name, model, _prefs = await selection()
        target = cfg.resolve(name, validate_model(model))
        usage = Usage(target.provider, item["session_id"])
        usage.budget = Budget.configured(cfg)
        content = {k: item.get(k) for k in Content.model_fields}
        content["version"] = item["version"]
        ids = {s["segment_id"] for s in item["sources"] if s.get("segment_id")}
        ids.update(cited(item.get("template")))
        segments = {
            row["segment_id"]: row
            # Evidence is read only from the requirement's own analysis.
            async for row in store.db.source_segments.find(
                {"segment_id": {"$in": list(ids)}, "session_id": item["session_id"]}, {"_id": 0}
            )
        }
        passages = await supplements(item, usage)
        try:
            qualities = [None]
            evaluation = (
                await assess(
                    provider,
                    target,
                    [(content, item["sources"])],
                    segments,
                    target.evaluation_batch_characters,
                    usage=usage,
                    quality_results=qualities,
                    related=[passages],
                )
            )[0]
        finally:
            await metrics(usage, rid, "reevaluation")
        if passages and evaluation["evaluation_status"] == "evaluated":
            names = {s["source_id"]: s for s in item["sources"]}
            async for source in store.db.sources.find({"session_id": item["session_id"]}):
                names[source["source_id"]] = source
            evaluation["retrieved_references"] = retrieved(passages, names)
        # Guards are rechecked here so a concurrent review change cannot store a stale score.
        return await store.apply_evaluation(
            rid, body, evaluation, actor=actor(request),
            quality_evaluation=qualities[0] or quality.blank(
                content, "failed", evaluation.get("error") or "Quality unavailable."
            ),
        )

    @app.post("/api/requirements/{rid}/revision")
    async def revision(
        rid: str,
        access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.edit"))],
        body: Revision,
        request: Request,
    ):
        item = await ready(rid, access)
        # An approved record answers that it is frozen, whatever the payload holds.
        dropped = item.get("template") is not None and body.content.template is None
        if dropped and item["status"] != "approved":
            raise Problem("A standardized requirement keeps its template.", 422)
        # The template is authoritative: the stored flat criteria and notes are derived from
        # it, so an edited template and the fields read elsewhere cannot drift apart.
        content = harmonize(body.content.model_dump())
        held = item.get("sections") is not None
        if content.get("sections") is not None and not held:
            raise Problem("Upgrade this requirement to template 2.0 before adding its sections.", 422)
        if held and content.get("sections") is None and item["status"] != "approved":
            raise Problem("An upgraded requirement keeps its template 2.0 sections.", 422)
        if not held:
            # A version 1.0 requirement stays exactly as it was: no empty sections key is added.
            content.pop("sections", None)
        elif content.get("sections") is not None:
            refs = {c["ref"] for c in (content["template"] or {}).get("criteria", [])}
            stray = [e["criterion_ref"] for e in content["sections"]["exceptions"] if e["criterion_ref"] and e["criterion_ref"] not in refs]
            if stray:
                raise Problem("An exception scenario names an unknown acceptance criterion: " + ", ".join(sorted(set(stray))) + ".", 422)
        if item["status"] != "approved" and keep_sources(content, evidence_ids(item)):
            raise Problem("The template may only cite this requirement's source evidence.", 422)
        return await app.state.store.change(rid, body, "pending", content, actor=actor(request))

    @app.post("/api/requirements/{rid}/upgrade")
    async def upgrade(
        rid: str,
        access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.edit"))],
        body: Guard,
        request: Request,
    ):
        """Add the template 2.0 sections, blank, as a new version-guarded revision.

        Controlled on purpose: an approved requirement is frozen, a requirement with no template
        has nothing to build on, and one already upgraded is refused. Nothing is filled in: every
        new field starts unknown, and the existing content is carried over unchanged.
        """
        item = await ready(rid, access)
        if item["status"] == "approved":
            raise Problem("Approved requirements are frozen.", 409)
        if item.get("template") is None:
            raise Problem(
                "This requirement was written before the standardized template. It cannot be upgraded without inventing content.",
                409,
            )
        if item.get("sections") is not None:
            raise Problem("This requirement already uses template 2.0.", 409)
        content = {k: item[k] for k in ("title", "description", "acceptance_criteria", "clarification_notes", "template")}
        content["sections"] = empty_sections()
        return await app.state.store.change(rid, body, "pending", content, actor=actor(request))

    @app.get("/api/requirements/{rid}/checklist")
    async def checklist(rid: str, access: Annotated[ProjectContext, Depends(ProjectAccess("requirements.read"))]):
        item = await ready(rid, access)
        covered = None
        if access.principal.allows("test_cases.read", access.scope):
            covered = await testdesign.covered_share(app.state.store.db, access, item)
        return authoring_checklist(item, covered)

    return app


app = make_app()
