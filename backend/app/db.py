from datetime import UTC, datetime
from uuid import uuid4

from pymongo import ASCENDING, AsyncMongoClient, ReturnDocument

from .evaluation import pending
from .models import Problem


def now():
    return datetime.now(UTC)


def uid(prefix):
    return prefix + "-" + uuid4().hex


class Store:
    def __init__(self, cfg):
        self.client = AsyncMongoClient(
            cfg.mongodb_uri.get_secret_value(), tz_aware=True, serverSelectionTimeoutMS=3500
        )
        self.db = self.client[cfg.mongodb_database]
        self.cfg = cfg

    async def setup(self):
        db = self.db
        await db.command("ping")
        # Expired sign-in sessions are also rejected at lookup; the TTL index only tidies up.
        await db.auth_sessions.create_index("expires_at", expireAfterSeconds=0)
        for collection, key in [
            ("requirements", "requirement_id"),
            ("analysis_sessions", "session_id"),
            ("sources", "source_id"),
            ("source_segments", "segment_id"),
        ]:
            await db[collection].create_index(
                key, unique=True, partialFilterExpression={key: {"$type": "string"}}
            )
        for name in ["session_id", "status", "category"]:
            await db.requirements.create_index(name)
        await db.analysis_sessions.create_index("created_at")
        await db.sources.create_index("session_id")
        await db.source_segments.create_index("session_id")
        await db.llm_requests.create_index("session_id")
        await db.requirements.create_index("evaluation.alignment_score")
        await db.requirement_revisions.create_index(
            [("requirement_id", ASCENDING), ("sequence", ASCENDING)], unique=True
        )
        await db.requirements.create_index(
            [("session_id", 1), ("session_number", 1)],
            unique=True,
            partialFilterExpression={"session_number": {"$type": "number"}},
        )
        async for session in db.analysis_sessions.find({}, {"session_id": 1, "session_title": 1}):
            sid = session["session_id"]
            query = {"session_id": sid}
            title = session.get("session_title")
            if not title:
                first = await db.requirements.find_one(
                    query, {"title": 1}, sort=[("created_at", 1), ("_id", 1)]
                )
                source = await db.sources.find_one(query, {"filename": 1}, sort=[("position", 1)])
                title = (first or {}).get("title") or (source or {}).get("filename") or "Untitled analysis"
                await db.analysis_sessions.update_one(
                    {"_id": session["_id"]}, {"$set": {"session_title": title}}
                )
            last = await db.requirements.find_one(query, {"session_number": 1}, sort=[("session_number", -1)])
            number = (last or {}).get("session_number", 0)
            async for row in db.requirements.find(
                dict(query, session_number={"$exists": False}), {"_id": 1}
            ).sort([("created_at", 1), ("_id", 1)]):
                number += 1
                await db.requirements.update_one(
                    {"_id": row["_id"]}, {"$set": {"session_number": number, "session_title": title}}
                )
        high = 0
        async for row in db.requirements.find(
            {"requirement_id": {"$regex": r"^REQ-[0-9]+$"}}, {"requirement_id": 1}
        ):
            high = max(high, int(row["requirement_id"][4:]))
        await db.counters.update_one({"_id": "requirements"}, {"$max": {"value": high}}, upsert=True)

    async def prefs(self):
        """Non-secret preferences only. Credentials stay in server configuration."""
        doc = await self.db.preferences.find_one({"_id": "active"}, {"_id": 0}) or {}
        cfg = self.cfg
        provider = doc.get("provider") or cfg.legacy_provider
        models = {k: v for k, v in (doc.get("models") or {}).items() if isinstance(v, str)}
        return {
            "provider": provider,
            "model": models.get(provider) or doc.get("model") or cfg.provider_model(provider),
            "models": models,
            "beam_size": doc.get("beam_size", cfg.whisper_beam_size),
            "vad_filter": doc.get("vad_filter", cfg.whisper_vad_filter),
        }

    async def add(self, session, content, sources, number, title, evaluation=None):
        count = await self.db.counters.find_one_and_update(
            {"_id": "requirements"}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        session_context = await self.db.analysis_sessions.find_one({"session_id": session})
        t = now()
        record = dict(
            content,
            **{key: session_context[key] for key in ("project_id", "feature_id", "release_id")},
            requirement_id=f"REQ-{count['value']:06d}",
            session_id=session,
            session_number=number,
            session_title=title,
            sources=sources,
            status="pending",
            version=1,
            sequence=1,
            created_at=t,
            updated_at=t,
            approved_at=None,
            clarification_required=bool(content["clarification_notes"]),
            evaluation=evaluation or pending(1, "This requirement has not been evaluated."),
        )
        event = dict(
            sequence=1,
            version=1,
            action="extracted",
            at=t,
            content=content,
            evaluation=record["evaluation"],
        )
        await self.db.requirements.insert_one(dict(record, history=[event]))
        await self.mirror(record["requirement_id"], event)

    async def mirror(self, rid, event):
        key = {"requirement_id": rid, "sequence": event["sequence"]}
        await self.db.requirement_revisions.update_one(
            key,
            {"$setOnInsert": dict(key, **{k: v for k, v in event.items() if k != "sequence"})},
            upsert=True,
        )

    async def get(self, rid, history=False):
        item = await self.db.requirements.find_one(
            {"requirement_id": rid}, {"_id": 0} if history else {"_id": 0, "history": 0}
        )
        if not item:
            raise Problem("Requirement was not found.", 404)
        return item

    async def change(self, rid, guard, status, content=None):
        old = await self.get(rid)
        if old["status"] == "approved" and (content is not None or status != "approved"):
            raise Problem("Approved requirements are frozen.", 409)
        if old["version"] != guard.version:
            raise Problem("A newer revision exists. Refresh and review again.", 409)
        if not content and old["status"] == status:
            return old
        if old["status"] != guard.expected_status or old["sequence"] != guard.sequence:
            raise Problem("Review status changed. Refresh and review again.", 409)
        t = now()
        updates = dict(status=status, updated_at=t, approved_at=t if status == "approved" else None)
        version = old["version"]
        if content:
            version += 1
            updates.update(
                **content, version=version, clarification_required=bool(content["clarification_notes"])
            )
            updates["evaluation"] = pending(version)
        event = dict(
            sequence=old["sequence"] + 1, version=version, action="revised" if content else status, at=t
        )
        if content:
            event["content"] = content
            event["evaluation"] = updates["evaluation"]
            event["previous_evaluation"] = old.get("evaluation")
        query = dict(
            requirement_id=rid, version=guard.version, status=guard.expected_status, sequence=guard.sequence
        )
        result = await self.db.requirements.find_one_and_update(
            query,
            {"$set": updates, "$inc": {"sequence": 1}, "$push": {"history": event}},
            projection={"_id": 0, "history": 0},
            return_document=ReturnDocument.AFTER,
        )
        if result is None:
            latest = await self.get(rid)
            if not content and latest["status"] == status and latest["version"] == guard.version:
                return latest
            raise Problem("Another reviewer changed this record. Refresh and review again.", 409)
        await self.mirror(rid, event)
        return result

    async def apply_evaluation(self, rid, guard, evaluation):
        """Persist an evaluation only if the record still matches the guard it was computed for."""
        result = await self.db.requirements.find_one_and_update(
            {
                "requirement_id": rid,
                "version": guard.version,
                "sequence": guard.sequence,
                "status": guard.expected_status,
            },
            {"$set": {"evaluation": evaluation, "updated_at": now()}},
            projection={"_id": 0, "history": 0},
            return_document=ReturnDocument.AFTER,
        )
        if result is None:
            raise Problem(
                "Requirement changed while it was being evaluated. Refresh and evaluate again.", 409
            )
        return result

    async def reconcile(self):
        async for row in self.db.requirements.find(
            {"history": {"$exists": True}}, {"requirement_id": 1, "history": 1}
        ):
            for event in row["history"]:
                await self.mirror(row["requirement_id"], event)

    async def delete_requirement(self, rid):
        row = await self.db.requirements.find_one({"requirement_id": rid})
        await self.db.deletions.update_one(
            {"_id": "requirement:" + rid},
            {
                "$setOnInsert": {
                    "kind": "requirement",
                    "target": rid,
                    "session_id": (row or {}).get("session_id"),
                }
            },
            upsert=True,
        )
        await self.db.requirement_revisions.delete_many({"requirement_id": rid})
        await self.db.requirements.delete_one({"requirement_id": rid})
        job = await self.db.deletions.find_one({"_id": "requirement:" + rid})
        if job.get("session_id"):
            count = await self.db.requirements.count_documents({"session_id": job["session_id"]})
            await self.db.analysis_sessions.update_one(
                {"session_id": job["session_id"]}, {"$set": {"count": count}}
            )
        await self.db.deletions.delete_one({"_id": "requirement:" + rid})

    async def delete_session(self, sid):
        row = await self.db.analysis_sessions.find_one({"session_id": sid})
        if row and row["status"] in {"queued", "processing", "failing"}:
            raise Problem("Wait for processing to finish before deleting this session.", 409)
        await self.db.deletions.update_one(
            {"_id": "session:" + sid}, {"$set": {"kind": "session", "target": sid}}, upsert=True
        )
        async for req in self.db.requirements.find({"session_id": sid}, {"requirement_id": 1}):
            await self.delete_requirement(req["requirement_id"])
        for name in ("sources", "source_segments", "llm_requests"):
            await self.db[name].delete_many({"session_id": sid})
        await self.db.analysis_sessions.delete_one({"session_id": sid})
        await self.db.deletions.delete_one({"_id": "session:" + sid})

    async def recover_deletions(self):
        async for job in self.db.deletions.find():
            if job["kind"] == "session":
                await self.delete_session(job["target"])
            else:
                await self.delete_requirement(job["target"])
                if job.get("session_id"):
                    sid = job["session_id"]
                    await self.db.analysis_sessions.update_one(
                        {"session_id": sid},
                        {"$set": {"count": await self.db.requirements.count_documents({"session_id": sid})}},
                    )
