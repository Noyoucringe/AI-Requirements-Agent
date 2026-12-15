import asyncio
import logging
import multiprocessing as mp
import re
import shutil
from contextlib import suppress
from time import perf_counter

from .ai import Usage, analyze
from .budget import Budget
from .config import STATE
from .db import now
from .evaluation import assess, related_for, retrieved, unavailable
from .models import Problem
from .processors import extract
from .rag import Retriever
from .rbac.principal import ResourceScope, resolve

log = logging.getLogger("requirements_studio.jobs")

# Below this, starting an evaluation request is pointless: it cannot finish before the
# persistence reserve is reached.
MIN_EVALUATION_SECONDS = 1.0


def evaluation_allowance(cfg, spent):
    """Seconds evaluation may run, or None when it must be skipped.

    The allowance never exceeds the time left before the overall analysis deadline minus the
    persistence reserve, so extracted requirements are always saved.
    """
    remaining = cfg.analysis_timeout_seconds - spent - cfg.persistence_reserve_seconds
    allowance = min(float(cfg.evaluation_timeout_seconds), remaining)
    return allowance if allowance >= MIN_EVALUATION_SECONDS else None


def _serve(pipe):
    try:
        while True:
            path, src, cfg, prefs = pipe.recv()
            try:
                pipe.send((True, extract(path, src, cfg, prefs)))
            except Problem as exc:
                pipe.send((False, exc.message))
            except Exception:
                pipe.send(
                    (False, "Could not read this source. Check that its contents match the selected format.")
                )
    except (EOFError, BrokenPipeError):
        pass
    finally:
        pipe.close()


class Processor:
    """A reusable, killable process keeps Whisper warm and enforces source timeouts."""

    def __init__(self):
        self.process = None
        self.pipe = None

    def close(self):
        if self.pipe:
            self.pipe.close()
        if self.process:
            self.process.terminate()
            self.process.join(5)
            self.process.close()
        self.process = self.pipe = None

    async def read(self, path, source, cfg, prefs):
        if not self.process or not self.process.is_alive():
            self.close()
            ctx = mp.get_context("spawn")
            self.pipe, child = ctx.Pipe()
            self.process = ctx.Process(target=_serve, args=(child,), daemon=True)
            self.process.start()
            child.close()
        self.pipe.send((path, source, cfg, prefs))
        end = asyncio.get_running_loop().time() + cfg.processor_timeout_seconds
        while not self.pipe.poll():
            if asyncio.get_running_loop().time() >= end or not self.process.is_alive():
                self.close()
                raise Problem("Source processing stopped or exceeded its time limit.")
            await asyncio.sleep(0.1)
        ok, data = await asyncio.to_thread(self.pipe.recv)
        if not ok:
            raise Problem(data)
        return data


class Jobs:
    def __init__(self, store, provider):
        self.store = store
        self.provider = provider
        self.processor = Processor()
        self.retriever = Retriever(store.db, store.cfg)
        self.queue = asyncio.Queue(maxsize=4)
        self.uploads = 0
        self.base = STATE / "uploads" / store.cfg.mongodb_database
        self.task = None

    async def start(self):
        db = self.store.db
        self.base.mkdir(parents=True, exist_ok=True)
        async for session in db.analysis_sessions.find(
            {"status": {"$in": ["queued", "processing", "failing"]}}
        ):
            await self.fail(
                session["session_id"], "Processing was interrupted. Submit the original sources again."
            )
        for path in self.base.iterdir():
            if path.is_dir() and re.fullmatch(r"SESSION-[0-9a-f]{32}", path.name):
                shutil.rmtree(path)
        self.task = asyncio.create_task(self.loop())

    async def stop(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        self.processor.close()

    async def fail(self, sid, message):
        db = self.store.db
        claim = await db.analysis_sessions.update_one(
            {"session_id": sid, "status": {"$in": ["queued", "processing", "failing"]}},
            {"$set": {"status": "failing", "stage": "Cleaning up", "error": message, "updated_at": now()}},
        )
        if not claim.matched_count:
            return
        async for req in db.requirements.find({"session_id": sid}, {"requirement_id": 1}):
            await db.requirement_revisions.delete_many({"requirement_id": req["requirement_id"]})
        await db.requirements.delete_many({"session_id": sid})
        await db.source_embeddings.delete_many({"session_id": sid})
        await db.sources.update_many(
            {"session_id": sid, "status": {"$in": ["queued", "processing"]}}, {"$set": {"status": "failed"}}
        )
        await db.analysis_sessions.update_one(
            {"session_id": sid}, {"$set": {"status": "failed", "stage": "Failed", "updated_at": now()}}
        )

    async def loop(self):
        while True:
            sid = await self.queue.get()
            try:
                try:
                    async with asyncio.timeout(self.store.cfg.analysis_timeout_seconds):
                        await self.run(sid)
                except TimeoutError:
                    self.processor.close()
                    raise Problem(
                        "Analysis exceeded its time limit. Split the sources or increase ANALYSIS_TIMEOUT_SECONDS."
                    ) from None
            except Exception as exc:
                # If Mongo is temporarily offline, keep the worker alive and retry the terminal write.
                while True:
                    try:
                        await self.fail(
                            sid,
                            exc.message
                            if isinstance(exc, Problem)
                            else "Analysis failed. Check the local database and resubmit the sources.",
                        )
                        break
                    except Exception:
                        await asyncio.sleep(2)
            finally:
                shutil.rmtree(self.base / sid, ignore_errors=True)
                self.queue.task_done()

    async def authorize(self, session):
        """Re-check that whoever submitted this analysis may still generate in its project.

        Submission was authorized when the request arrived, but a queued job can outlive that
        decision: the account may since have been deactivated or its membership revoked or
        narrowed. The check rebuilds the submitter's principal from current memberships, exactly as
        a request would, and refuses with a failure that cleans the analysis up. It runs before any
        work, before the (paid) generation calls, and before results are persisted.

        This is deliberately minimal: the job still carries only the submitter's identifier, not a
        propagated principal, and an analysis already past its last check finishes. See
        docs/RBAC_ARCHITECTURE.md ("Background jobs")."""
        db, cfg = self.store.db, self.store.cfg
        submitter = session.get("created_by")
        if not submitter:
            if cfg.auth_required:
                raise Problem("Access was withdrawn: the submitting account is not recorded.")
            return  # single-user local mode records no submitter, as before
        account = await db.accounts.find_one({"account_id": submitter})
        project = await db.projects.find_one(
            {"project_id": session.get("project_id"), "organization_id": self.store.org_id}, {"portfolio_id": 1}
        )
        if account is None or project is None:
            raise Problem("Access was withdrawn: the submitting account or project no longer exists.")
        who = await resolve(db, account, self.store.org_id)
        scope = ResourceScope(self.store.org_id, project.get("portfolio_id"), session["project_id"])
        if not who.active or not who.allows("discovery.generate", scope):
            raise Problem("Access was withdrawn: the submitting account may no longer generate in this project.")

    async def run(self, sid):
        db = self.store.db
        session = await db.analysis_sessions.find_one({"session_id": sid})
        cfg = self.store.cfg
        await self.authorize(session)
        prefs = session["configuration"]
        clock = perf_counter()
        # The analysis keeps the provider configuration captured when it was submitted, so a
        # later settings change cannot switch a queued or running job to another model.
        target = cfg.restore(prefs)
        usage = Usage(target.provider, sid)
        usage.budget = Budget.configured(cfg)

        async def stage(name):
            await db.analysis_sessions.update_one(
                {"session_id": sid}, {"$set": {"status": "processing", "stage": name, "updated_at": now()}}
            )

        sources = {}
        segments = []
        async for src in db.sources.find({"session_id": sid}, {"_id": 0}).sort("position", 1):
            key = src["source_id"]
            sources[key] = src
            await stage("Extracting " + src["filename"])
            await db.sources.update_one({"source_id": key}, {"$set": {"status": "processing"}})
            rows = await self.processor.read(self.base / sid / (key + src["extension"]), src, cfg, prefs)
            for row in rows:
                row["session_id"] = sid
            for i in range(0, len(rows), 250):
                await db.source_segments.insert_many([dict(row) for row in rows[i : i + 250]])
            segments.extend(rows)
            await db.sources.update_one(
                {"source_id": key}, {"$set": {"status": "extracted", "segments": len(rows)}}
            )
        corpus = None
        if cfg.rag_enabled and segments:
            await stage("Indexing sources for retrieval")
            try:
                corpus = await self.retriever.corpus(session)
                usage.retrieval = corpus.metrics
            except Exception as exc:
                # Retrieval only adds context, so its failure never costs the analysis.
                log.warning("retrieval indexing failed: %s", type(exc).__name__)
        hybrid = corpus is not None and corpus.metrics["mode"] == "hybrid"
        await self.authorize(session)  # before any model call is made on the submitter's behalf
        try:
            summary, rows = await analyze(
                self.provider, target, segments, sources, target.chunk_characters, stage, usage,
                similarity=self.retriever.similarity if hybrid else None,
            )
        finally:
            generation_requests = len(usage.records)
            if generation_requests:
                await db.llm_requests.insert_many([dict(row) for row in usage.records])
        # Scoring never gates extraction: a failed evaluation still yields reviewable requirements.
        # A bounded evaluation deadline reserves time for persistence, so a slow evaluator can
        # never cost the analysis its extracted and consolidated requirements.
        evaluations = [None] * len(rows)
        qualities = [None] * len(rows)
        related = None
        if corpus and cfg.rag_top_k and rows:
            try:
                related = await asyncio.to_thread(
                    lambda: [related_for(corpus, content, refs, cfg) for content, refs in rows]
                )
            except Exception as exc:
                log.warning("supplemental retrieval failed: %s", type(exc).__name__)
        allowance = evaluation_allowance(cfg, perf_counter() - clock)
        expired = None
        try:
            if allowance is None:
                raise TimeoutError
            async with asyncio.timeout(allowance):
                await assess(
                    self.provider,
                    target,
                    rows,
                    {row["segment_id"]: row for row in segments},
                    target.evaluation_batch_characters,
                    stage,
                    usage,
                    evaluations,
                    quality_results=qualities,
                    related=related,
                )
        except TimeoutError:
            # Only the evaluation deadline is absorbed here. Shutdown cancellation and database
            # failures still propagate.
            expired = (
                "Evaluation was skipped because too little time remained before the analysis "
                "deadline. The requirements were saved without alignment scores."
                if allowance is None
                else "Evaluation exceeded its time limit. The requirements were saved without "
                "complete alignment scores."
            )
        finally:
            assessment_requests = usage.records[generation_requests:]
            if assessment_requests:
                await db.llm_requests.insert_many([dict(row) for row in assessment_requests])
        for i, result in enumerate(evaluations):
            if result is None:
                evaluations[i] = unavailable(
                    rows[i][0].get("version", 1),
                    "unavailable",
                    expired or "Evaluation did not run.",
                )
        for passages, result in zip(related or [], evaluations):
            if passages and result["evaluation_status"] == "evaluated":
                result["retrieved_references"] = retrieved(passages, sources)
        if usage.budget.exhausted:
            missed = sum(1 for row in evaluations if row["evaluation_status"] != "evaluated")
            if missed:
                usage.incomplete.append(f"{missed} requirements were not evaluated. " + usage.budget.exhausted)
        await self.authorize(session)  # before anything is persisted for the submitter
        await stage("Saving requirements")
        for number, ((content, refs), evaluation) in enumerate(zip(rows, evaluations, strict=True), 1):
            await self.store.add(
                sid, content, refs, number, summary["session_title"], evaluation, qualities[number - 1]
            )
        evaluated = sum(1 for row in evaluations if row["evaluation_status"] == "evaluated")
        totals = usage.totals()
        totals["analysis_seconds"] = round(perf_counter() - clock, 3)
        prompt_versions = {
            row["prompt_id"]: {"version": row["prompt_version"], "hash": row["prompt_hash"]}
            for row in usage.records if "prompt_id" in row
        }
        await db.analysis_sessions.update_one(
            {"session_id": sid},
            {
                "$set": {
                    "status": "completed",
                    "stage": "Ready for review",
                    **summary,
                    "count": len(rows),
                    "generated_count": len(rows),
                    "completed_at": now(),
                    "usage": totals,
                    "prompt_versions": prompt_versions,
                    "evaluated_count": evaluated,
                    "unevaluated_count": len(rows) - evaluated,
                    "evaluation_error": expired or (" ".join(usage.incomplete) or None),
                    "processing_incomplete": usage.incomplete or None,
                    "updated_at": now(),
                }
            },
        )
