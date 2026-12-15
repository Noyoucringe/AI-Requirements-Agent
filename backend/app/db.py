from datetime import UTC, datetime
from uuid import uuid4

from pymongo import AsyncMongoClient, ReturnDocument

from . import quality, schema
from .evaluation import pending
from .models import Problem

CONTENT = (
    "title",
    "description",
    "acceptance_criteria",
    "clarification_notes",
    "template",
    "sections",
)
HISTORY = {"$each": [], "$slice": -schema.EMBEDDED_HISTORY_LIMIT}


def now():
    return datetime.now(UTC)


def uid(prefix):
    return prefix + "-" + uuid4().hex


def settle(held, attempt):
    """The assessment to store after a re-check.

    A re-check that fails keeps the result already held for this version of the content and
    notes the failure beside it. Nothing crosses versions: an edit replaces both assessments,
    and a result recorded for another version is never kept.
    """
    if (
        attempt.get("evaluation_status") != "evaluated"
        and held
        and held.get("evaluation_status") == "evaluated"
        and held.get("content_version") == attempt.get("content_version")
    ):
        return dict(held, last_failure=attempt.get("error") or attempt.get("explanation"))
    return attempt


APPROVED_UNASSESSED = "Approved before this content was assessed."


def closed_on_approval(old):
    """Assessments still waiting for this content become unavailable once approval freezes it.

    Nothing can run them afterwards, so leaving them "required" would ask for a re-check that
    the frozen record refuses.
    """
    closed = {}
    evaluation = old.get("evaluation") or {}
    if evaluation.get("evaluation_status") == "required":
        closed["evaluation"] = dict(
            evaluation, evaluation_status="unavailable", alignment_reason="", error=APPROVED_UNASSESSED
        )
    block = old.get("quality_evaluation") or {}
    if block.get("evaluation_status") == "required":
        closed["quality_evaluation"] = dict(
            block, evaluation_status="unavailable", explanation=APPROVED_UNASSESSED
        )
    return closed


class Store:
    def __init__(self, cfg):
        self.client = AsyncMongoClient(
            cfg.mongodb_uri.get_secret_value(), tz_aware=True, serverSelectionTimeoutMS=3500
        )
        self.db = self.client[cfg.mongodb_database]
        self.cfg = cfg

    async def setup(self, migrate_context=None):
        """Idempotent schema, index, organization and legacy initialization. Never deletes data."""
        self.organization, migration = await schema.initialize(self.db, self.cfg, migrate_context)
        return migration

    @property
    def org_id(self):
        return self.organization["organization_id"]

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

    async def add(self, session, content, sources, number, title, evaluation=None, quality_evaluation=None):
        count = await self.db.counters.find_one_and_update(
            {"_id": "requirements"}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        session_context = await self.db.analysis_sessions.find_one({"session_id": session})
        t = now()
        record = dict(
            content,
            **{key: session_context[key] for key in ("project_id", "feature_id", "release_id")},
            organization_id=session_context.get("organization_id") or self.org_id,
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
            approved_by=None,
            clarification_required=bool(content["clarification_notes"]),
            quality_evaluation=quality_evaluation or quality.blank(
                content, "unavailable", (evaluation or {}).get("error") or "Quality has not been evaluated."
            ),
            evaluation=evaluation or pending(1, "This requirement has not been evaluated."),
        )
        event = dict(
            sequence=1,
            version=1,
            action="extracted",
            status="pending",
            actor=session_context.get("created_by"),
            at=t,
            content=content,
            evaluation=record["evaluation"],
            quality_evaluation=record["quality_evaluation"],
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

    async def change(self, rid, guard, status, content=None, actor=None, reason=None):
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
        approved = status == "approved"
        updates = dict(
            status=status,
            updated_at=t,
            approved_at=t if approved else None,
            approved_by=actor if approved else None,
        )
        # The reason belongs to the current rejection; any other state clears it.
        if status != "rejected":
            updates["rejection_reason"] = None
        elif reason:
            updates["rejection_reason"] = reason
        version = old["version"]
        if content:
            version += 1
            updates.update(
                **content, version=version, clarification_required=bool(content["clarification_notes"])
            )
            updates["evaluation"] = pending(version)
            updates["quality_evaluation"] = quality.blank(dict(content, version=version))
        if approved:
            updates.update(closed_on_approval(old))
        event = dict(
            sequence=old["sequence"] + 1,
            version=version,
            action="revised" if content else status,
            status=status,
            actor=actor,
            at=t,
        )
        if status == "rejected" and reason:
            event["reason"] = reason
        if content:
            event["content"] = content
            event["evaluation"] = updates["evaluation"]
            event["previous_evaluation"] = old.get("evaluation")
            event["previous_quality_evaluation"] = old.get("quality_evaluation")
        else:
            # Review decisions snapshot the content and evaluation they were made on.
            event["content"] = {k: old[k] for k in CONTENT if k in old}
            event["evaluation"] = updates.get("evaluation", old.get("evaluation"))
        event["quality_evaluation"] = updates.get("quality_evaluation", old.get("quality_evaluation"))
        query = dict(
            requirement_id=rid, version=guard.version, status=guard.expected_status, sequence=guard.sequence
        )
        result = await self.db.requirements.find_one_and_update(
            query,
            {"$set": updates, "$inc": {"sequence": 1}, "$push": {"history": dict(HISTORY, **{"$each": [event]})}},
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

    async def apply_evaluation(self, rid, guard, evaluation, actor=None, record=True, quality_evaluation=None):
        """Persist an evaluation only if the record still matches the guard it was computed for.

        A reevaluation is a review event: it advances the sequence and is recorded in the
        revision history with the evaluation it replaced.
        """
        if any(
            result.get("content_version") != guard.version
            for result in (evaluation, quality_evaluation) if result is not None
        ):
            raise Problem("Assessment content version does not match the review version.", 409)
        query = {
            "requirement_id": rid,
            "version": guard.version,
            "sequence": guard.sequence,
            "status": guard.expected_status,
        }
        t = now()
        # Read under the same guard the write uses, so what is kept is what is replaced.
        old = await self.db.requirements.find_one(query, {"evaluation": 1, "quality_evaluation": 1}) or {}
        evaluation = settle(old.get("evaluation"), evaluation)
        if quality_evaluation is not None:
            quality_evaluation = settle(old.get("quality_evaluation"), quality_evaluation)
        update = {"$set": {"evaluation": evaluation, "updated_at": t}}
        if quality_evaluation is not None:
            update["$set"]["quality_evaluation"] = quality_evaluation
        event = None
        if record:
            event = dict(
                sequence=guard.sequence + 1,
                version=guard.version,
                action="reevaluated",
                status=guard.expected_status,
                actor=actor,
                at=t,
                evaluation=evaluation,
                previous_evaluation=old.get("evaluation"),
                quality_evaluation=quality_evaluation or old.get("quality_evaluation"),
                previous_quality_evaluation=old.get("quality_evaluation"),
            )
            update["$inc"] = {"sequence": 1}
            update["$push"] = {"history": dict(HISTORY, **{"$each": [event]})}
        result = await self.db.requirements.find_one_and_update(
            query, update, projection={"_id": 0, "history": 0}, return_document=ReturnDocument.AFTER
        )
        if result is None:
            raise Problem(
                "Requirement changed while it was being evaluated. Refresh and evaluate again.", 409
            )
        if event:
            await self.mirror(rid, event)
        return result

    async def history(self, rid):
        """Complete history: the revision collection plus any embedded event not yet mirrored."""
        row = await self.db.requirements.find_one({"requirement_id": rid}, {"history": 1})
        if not row:
            raise Problem("Requirement was not found.", 404)
        events = {
            e["sequence"]: e
            async for e in self.db.requirement_revisions.find(
                {"requirement_id": rid}, {"_id": 0, "requirement_id": 0}
            )
        }
        for event in row.get("history") or []:
            if event["sequence"] not in events:
                await self.mirror(rid, event)
                events[event["sequence"]] = event
        return [events[k] for k in sorted(events)]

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
        # Test design written against a deleted requirement goes with it; nothing is orphaned.
        await self.db.test_cases.delete_many({"requirement_id": rid})
        await self.db.test_scenarios.delete_many({"requirement_id": rid})
        await self.db.requirements.delete_one({"requirement_id": rid})
        # The analysis keeps its generated count; current counts are computed from requirements.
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
        for name in ("sources", "source_segments", "source_embeddings", "llm_requests"):
            await self.db[name].delete_many({"session_id": sid})
        await self.db.analysis_sessions.delete_one({"session_id": sid})
        await self.db.deletions.delete_one({"_id": "session:" + sid})

    async def recover_deletions(self):
        async for job in self.db.deletions.find():
            if job["kind"] == "session":
                await self.delete_session(job["target"])
            else:
                await self.delete_requirement(job["target"])
