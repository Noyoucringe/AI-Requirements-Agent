import asyncio
import multiprocessing as mp
import re
import shutil
from contextlib import suppress
from time import perf_counter

from .ai import Usage, analyze
from .config import STATE
from .db import now
from .evaluation import assess
from .models import Problem
from .processors import extract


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

    async def run(self, sid):
        db = self.store.db
        session = await db.analysis_sessions.find_one({"session_id": sid})
        cfg = self.store.cfg
        prefs = session["configuration"]
        clock = perf_counter()
        usage = Usage(session.get("provider") or cfg.llm_provider, sid)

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
        summary, rows = await analyze(
            self.provider, prefs["model"], segments, sources, cfg.chunk_characters, stage, usage
        )
        # Scoring never gates extraction: a failed evaluation still yields reviewable requirements.
        evaluations = await assess(
            self.provider,
            prefs["model"],
            rows,
            {row["segment_id"]: row for row in segments},
            cfg.chunk_characters,
            stage,
            usage,
        )
        await stage("Saving requirements")
        for number, ((content, refs), evaluation) in enumerate(
            zip(rows, evaluations, strict=True), 1
        ):
            await self.store.add(
                sid, content, refs, number, summary["session_title"], evaluation
            )
        evaluated = sum(1 for row in evaluations if row["evaluation_status"] == "evaluated")
        totals = usage.totals()
        totals["analysis_seconds"] = round(perf_counter() - clock, 3)
        if usage.records:
            await db.llm_requests.insert_many([dict(row) for row in usage.records])
        await db.analysis_sessions.update_one(
            {"session_id": sid},
            {
                "$set": {
                    "status": "completed",
                    "stage": "Ready for review",
                    **summary,
                    "count": len(rows),
                    "usage": totals,
                    "evaluated_count": evaluated,
                    "unevaluated_count": len(rows) - evaluated,
                    "updated_at": now(),
                }
            },
        )
