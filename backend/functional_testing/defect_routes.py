"""Review, publication and Excel export of the defects an autonomous testing session reported.

A defect an automated session reports is a suspicion. Reviewing, rejecting, asking for investigation and publishing to
the issue tracker are decisions of a person with the permission to make them; each is audited, none contacts the
tracker before approval, and publishing twice never creates a second issue.
"""

import asyncio
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from . import consolidated as joined
from . import defects as store_module
from .external import safety
from .jira import Jira, JiraError
from .router import FINISHED, REVIEW, SESSIONS, SessionId, own_session, service

DefectId = Annotated[str, Path(pattern=r"^BUG-[0-9]{1,4}$")]
router = APIRouter(prefix="/api/functional-tests/sessions/{session_id}", tags=["functional testing defects"])


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected", "needs_investigation"]
    note: str = Field("", max_length=600)
    version: int = Field(0, ge=0, le=10000)


def reviews_of(request):
    return service(request).defects


def person(who):
    return {"account_id": who.account_id, "name": who.name}


async def record(request, who, action, session_id, detail):
    await audit.record(request.app.state.store.db, who, action, resource_type="functional_test_defect",
                       resource_id=session_id, after=detail, scope=ResourceScope(who.organization_id))


async def finished(request, who, session_id):
    session = await own_session(request, who, session_id)
    if session["status"] not in FINISHED or not session.get("exploration"):
        raise Problem("Defects can be reviewed when the testing session has finished.", 409)
    return session


def listing(session, rows):
    out = []
    for d in (session.get("exploration") or {}).get("defects", []):
        row = rows.get(d["id"]) or {}
        out.append({**d, "review": {"state": row.get("state", store_module.PENDING), "version": row.get("version", 0),
                                    "history": [{**h, "at": h["at"].isoformat()} for h in row.get("history", [])],
                                    "issue": _issue(row.get("issue"))}})
    return out


def _issue(issue):
    if not issue:
        return None
    return {"key": issue.get("key"), "url": issue.get("url"), "published_at": issue["published_at"].isoformat()
            if issue.get("published_at") else None}


@router.get("/defects")
async def list_defects(request: Request, session_id: SessionId, who=Depends(SESSIONS)):
    session = await finished(request, who, session_id)
    rows = await asyncio.to_thread(reviews_of(request).for_session, who.organization_id, session_id)
    return {"session_id": session_id, "defects": listing(session, rows)}


@router.post("/defects/{defect_id}/review")
async def review_defect(request: Request, session_id: SessionId, defect_id: DefectId, body: Decision,
                        who=Depends(REVIEW)):
    session = await finished(request, who, session_id)
    if not who.allows("functional_tests.review", ResourceScope(who.organization_id)):
        raise Problem("You do not have permission to review defects.", 403)
    if not any(d["id"] == defect_id for d in session["exploration"].get("defects", [])):
        raise Problem("Defect not found.", 404)
    try:
        version = await asyncio.to_thread(
            reviews_of(request).decide, who.organization_id, session, defect_id, body.decision, body.note,
            person(who), body.version)
    except store_module.Conflict as exc:
        raise Problem(str(exc), 409) from None
    await record(request, who, "functional_test.defect_reviewed", session_id,
                 {"defect": defect_id, "decision": body.decision, "version": version, "note": body.note[:200]})
    return {"defect_id": defect_id, "state": body.decision, "version": version}


def jira_from(request):
    cfg = service(request).cfg
    if not (cfg.functional_tests_jira_url and cfg.functional_tests_jira_project
            and cfg.functional_tests_jira_credential):
        raise Problem("Jira publishing is not configured on this server.", 409)
    try:
        return Jira(cfg.functional_tests_jira_url, cfg.functional_tests_jira_project,
                    safety.credentials(cfg.functional_tests_jira_credential),
                    allow_loopback=cfg.functional_tests_jira_allow_loopback)
    except (JiraError, safety.Unsafe) as exc:
        raise Problem(str(exc), 409) from None


def publish_now(request, who, session, defect):
    """Find or create the issue of one approved defect. Runs in a thread; the tracker may be slow."""
    label = store_module.label_of(who.organization_id, session["session_id"], defect["id"])
    issue = store_module.issue_of(defect, session, label)
    client = jira_from(request)
    try:
        key, url, created = client.publish(issue, label)
    finally:
        client.close()
    return {"key": key, "url": url, "created": created}


@router.post("/defects/{defect_id}/publish")
async def publish_defect(request: Request, session_id: SessionId, defect_id: DefectId, who=Depends(REVIEW)):
    session = await finished(request, who, session_id)
    if not who.allows("functional_tests.publish", ResourceScope(who.organization_id)):
        raise Problem("You do not have permission to publish defects.", 403)
    defect = next((d for d in session["exploration"].get("defects", []) if d["id"] == defect_id), None)
    if defect is None:
        raise Problem("Defect not found.", 404)
    reviews = reviews_of(request)
    row = await asyncio.to_thread(reviews.get, who.organization_id, session_id, defect_id)
    if not row or row["state"] != store_module.APPROVED:
        raise Problem("Only an approved defect can be published.", 409)
    if row.get("issue"):
        return {"defect_id": defect_id, "issue": _issue(row["issue"]), "created": False}
    try:
        found = await asyncio.to_thread(publish_now, request, who, session, defect)
    except JiraError as exc:
        await record(request, who, "functional_test.defect_publish_failed", session_id,
                     {"defect": defect_id, "reason": str(exc)})
        raise Problem(str(exc), 502) from None
    await asyncio.to_thread(reviews.record_issue, who.organization_id, session_id, defect_id,
                            {"key": found["key"], "url": found["url"]}, person(who))
    await record(request, who, "functional_test.defect_published", session_id,
                 {"defect": defect_id, "issue": found["key"], "created": found["created"]})
    return {"defect_id": defect_id, "issue": {"key": found["key"], "url": found["url"]}, "created": found["created"]}


@router.get("/report.xlsx")
async def excel_report(request: Request, session_id: SessionId, who=Depends(SESSIONS)):
    session = await finished(request, who, session_id)
    rows = await asyncio.to_thread(reviews_of(request).for_session, who.organization_id, session_id)
    data = await asyncio.to_thread(joined.workbook_bytes, [(session, rows)])
    await record(request, who, "functional_test.excel_downloaded", session_id, {})
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="functional-testing-{session_id}.xlsx"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


consolidated = APIRouter(prefix="/api/functional-tests/reports", tags=["functional testing reports"])
MOST_DEVICES = 4


async def chosen(request, who, session_ids):
    """The finished sessions asked for, all of one application and each on a different device profile."""
    ids = list(dict.fromkeys(session_ids))
    if not 1 <= len(ids) <= MOST_DEVICES:
        raise Problem(f"Choose between 1 and {MOST_DEVICES} sessions.", 422)
    entries = []
    for session_id in ids:
        if not re.fullmatch(r"FTS-[0-9a-f]{32}", session_id):
            raise Problem("Testing session not found.", 404)
        session = await finished(request, who, session_id)
        rows = await asyncio.to_thread(reviews_of(request).for_session, who.organization_id, session_id)
        entries.append((session, rows))
    if len({(e[0].get("environment") or {}).get("environment_id") for e in entries}) != 1:
        raise Problem("A report covers one application.", 422)
    devices_used = [joined.device_of(e[0]) for e in entries]
    if len(set(devices_used)) != len(devices_used):
        raise Problem("A report holds one session for each device profile.", 422)
    return entries


@consolidated.get("/consolidated.xlsx")
async def consolidated_excel(request: Request, sessions: Annotated[list[str], Query()], who=Depends(SESSIONS)):
    entries = await chosen(request, who, sessions)
    data = await asyncio.to_thread(joined.workbook_bytes, entries)
    await record(request, who, "functional_test.consolidated_excel_downloaded", entries[0][0]["session_id"],
                 {"sessions": [e[0]["session_id"] for e in entries]})
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="functional-testing-consolidated.xlsx"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@consolidated.get("/consolidated.pdf")
async def consolidated_pdf(request: Request, sessions: Annotated[list[str], Query()], who=Depends(SESSIONS)):
    entries = await chosen(request, who, sessions)
    data = await asyncio.to_thread(joined.pdf_bytes, entries)
    await record(request, who, "functional_test.consolidated_report_downloaded", entries[0][0]["session_id"],
                 {"sessions": [e[0]["session_id"] for e in entries]})
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="functional-testing-report.pdf"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
