"""API for functional test plans and runs. Mounted only when FUNCTIONAL_TESTS_ENABLED is true.

A request carries an instruction, a plan identifier, a project and the name of a registered
environment: never an address, script, selector or database. A run starts only from a plan its
requester was shown.

Scope. A run or plan either belongs to one project, and is governed by the caller's permissions on
that project, or to the whole organization, and then needs the permission at organization scope.
The project decides who may start and see a run; the run itself never touches that project's data.
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from ..app.access import FORBIDDEN, Authorize, authorize_project, principal_of, visible_project_ids
from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from . import diagnostics, environments, reports, sessions
from .access_routes import may_run
from .runner import EVIDENCE_ROOT, EVIDENCE_TYPES, PREVIEW
from .scenarios import SCENARIOS, unavailable
from .storage import BLOCKED, CANCELLED, FAILED, FINISHED, PASSED, QUEUED, READY, RUNNING, Busy

# What exploring needs on this server is what a scripted scenario needs, with its own browser script.
EXPLORER = SimpleNamespace(script="frontend/tests/functional/explore.mjs")
RunId = Annotated[str, Path(pattern=r"^FTR-[0-9a-f]{32}$")]
PlanId = Annotated[str, Path(pattern=r"^FTP-[0-9a-f]{32}$")]
SessionId = Annotated[str, Path(pattern=r"^FTS-[0-9a-f]{32}$")]
ProjectId = Annotated[str | None, Field(min_length=1, max_length=80)]

router = APIRouter(prefix="/api/functional-tests", tags=["functional tests"])


class Holds:
    """A route guard: the caller holds one of the permissions somewhere. Each handler then checks the
    scope of the particular plan or run."""

    guarded = True

    def __init__(self, *permissions):
        self.permissions = permissions

    async def __call__(self, request: Request):
        who = principal_of(request)
        for permission in self.permissions:
            reach = who.reach(permission, who.organization_id)
            if reach.everything or reach.portfolios or reach.projects:
                return who
        raise Problem(FORBIDDEN, 403)


class Granted(Holds):
    """Holds the permission somewhere, or has been granted functional testing on a project. Each handler still
    decides for the particular run or session."""

    async def __call__(self, request: Request):
        try:
            return await super().__call__(request)
        except Problem:
            who = principal_of(request)
            if who.account_id and await asyncio.to_thread(
                    service(request).access.any_granted, who.organization_id, who.account_id):
                return who
            raise


READ = Granted("functional_tests.read")
RUN = Granted("functional_tests.run")
REVIEW = Holds("functional_tests.review")
REPORT_PERMISSIONS = ("functional_tests.report", "functional_tests.read")
REPORT = Granted(*REPORT_PERMISSIONS)
RUN_ALL = Authorize("functional_tests.run_all")
# Sessions on an authorized application are open to whoever may run tests on that project; every handler checks.
SESSIONS = Granted("functional_tests.run")


class PlanRequest(BaseModel):
    """Either an instruction for the planner or the name of a registered scenario."""

    model_config = ConfigDict(extra="forbid")
    instruction: str = Field("", max_length=2000)
    scenario_id: str | None = Field(None, min_length=1, max_length=64)
    project_id: ProjectId = None
    environment_id: str = Field(environments.ISOLATED, min_length=1, max_length=40)


class RunRequest(BaseModel):
    """How the person wants to watch. Nothing about what runs can be changed here."""

    model_config = ConfigDict(extra="forbid")
    mode: Literal["live", "visible", "headless"] = "live"


class SessionRequest(BaseModel):
    """Only the strategy and how to watch. No targets or actions from the client."""

    strategy: Literal["regression", "autonomous", "environment", "smoke"] = "regression"
    environment_id: str | None = Field(None, pattern=r"^TE-[0-9a-f]{32}$")
    suite_id: str | None = Field(None, pattern=r"^SMK-[0-9a-f]{24}$")
    device: Literal["desktop", "android", "iphone", "tablet"] = "desktop"

    model_config = ConfigDict(extra="forbid")
    mode: Literal["live", "visible", "headless"] = "live"


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accepted", "needs_attention"]
    comment: str = Field("", max_length=2000)


def service(request):
    return request.app.state.functional


def database(request):
    return request.app.state.store.db


async def scope_for(request, who, project_id, permission):
    """The project (or None) and scope in which ``who`` holds ``permission``; otherwise 403/404."""
    if project_id:
        return await authorize_project(database(request), who, project_id, permission)
    scope = ResourceScope(who.organization_id)
    if not who.allows(permission, scope):
        raise Problem("Choose the project this test is for.", 403)
    return None, scope


async def owned(request, who, run_id):
    """A run the caller may read; anything else is indistinguishable from a missing one."""
    run = await asyncio.to_thread(service(request).runs.get, run_id, who.organization_id)
    scope = None
    if run and run["scenario"] == "autonomous" and not is_operator(who):
        # A session on an authorized application belongs to whoever started it, for as long as they may run there.
        session = await asyncio.to_thread(service(request).runs.get_session, run.get("session_id"), who.organization_id) \
            if run.get("session_id") else None
        if session and await session_owner(request, who, session):
            scope = ResourceScope(who.organization_id, None, session["project_id"])
        else:
            run = None
    elif run is not None:
        try:
            _, scope = await scope_for(request, who, run.get("project_id"), "functional_tests.read")
        except Problem:
            run = None
    if run is None:
        raise Problem("Test run not found.", 404)
    return run, scope


async def own_plan(request, who, plan_id):
    """Plans can quote a project's requirements, so only the person who asked may read or run one."""
    plan = await asyncio.to_thread(service(request).runs.get_plan, plan_id, who.organization_id)
    if plan is None or plan["requested_by"]["account_id"] != who.account_id:
        raise Problem("Test plan not found.", 404)
    project, scope = await scope_for(request, who, plan["project_id"], "functional_tests.run")
    if plan["reference_criteria"] and not who.allows("requirements.read", scope):
        plan = {**plan, "reference_criteria": []}
    return plan, scope


def require_environment(request, environment_id):
    if environment_id not in environments.ENVIRONMENTS:
        raise Problem("Unknown test environment.", 422)
    reason = environments.unavailable(environment_id, service(request).uri)
    if reason:  # refused before a model is asked about a test that could not run
        raise Problem(reason, 409)


def public(plan):
    expired = plan["status"] == READY and plan["expires_at"] <= datetime.now(UTC)
    hidden = {"organization_id", "requested_by"}
    return {
        **{key: value for key, value in plan.items() if key not in hidden},
        "status": "expired" if expired else plan["status"],
    }


async def record(request, who, action, scope, resource_type, resource_id, detail):
    await audit.record(
        database(request), who, action, resource_type=resource_type, resource_id=resource_id,
        after=detail, scope=scope,
    )


async def chosen_projects(request, who, project_id, permissions):
    """The projects whose records ``who`` may see under any of ``permissions``; None means all."""
    db = database(request)
    found = set()
    for permission in permissions:
        ids = await visible_project_ids(db, who, permission)
        if ids is None:
            found = None
            break
        found.update(ids)
    if not project_id:
        return None if found is None else sorted(found)
    if found is None:
        await authorize_project(db, who, project_id, "projects.read")
    elif project_id not in found:
        raise Problem("Project not found.", 404)
    return [project_id]


async def project_names(request, who, ids):
    rows = database(request).projects.find(
        {"organization_id": who.organization_id, "project_id": {"$in": [i for i in ids if i]}},
        {"_id": 0, "project_id": 1, "name": 1},
    )
    return {row["project_id"]: row["name"] async for row in rows}


def title_of(scenario_id):
    scenario = SCENARIOS.get(scenario_id)
    return scenario.title if scenario else scenario_id


def latest_review(run):
    reviews = run.get("reviews") or []
    if not reviews:
        return None
    return {key: reviews[-1][key] for key in ("decision", "comment", "name", "at")}


@router.get("/config")
async def configuration(request: Request, who=Depends(RUN)):
    """What the planning screen needs: where a test can run, the limits, and what has been spent."""
    cfg = service(request).cfg
    return {
        "environments": environments.describe(service(request).uri),
        "modes": environments.modes(),
        "limits": {
            "run_timeout_seconds": cfg.functional_tests_timeout_seconds,
            "plan_timeout_seconds": cfg.functional_tests_plan_timeout_seconds,
            "plan_max_requests": cfg.functional_tests_plan_max_requests,
            "plan_max_cost_usd": cfg.functional_tests_plan_max_cost_usd,
        },
        "spending": await service(request).spending(),
    }


@router.get("/scenarios", dependencies=[Depends(READ)])
async def scenarios():
    return [dict(s.describe(), unavailable=unavailable(s)) for s in SCENARIOS.values()]


@router.post("/plans", status_code=201)
async def make_plan(request: Request, body: PlanRequest, who=Depends(RUN)):
    project, scope = await scope_for(request, who, body.project_id, "functional_tests.run")
    if body.scenario_id is None and not body.instruction.strip():
        raise Problem("Describe what to test.", 422)
    if body.scenario_id is not None:
        if body.instruction.strip():
            raise Problem("Choose a scenario or describe the test, not both.", 422)
        if body.scenario_id not in SCENARIOS:
            raise Problem("Unknown test scenario.", 422)
    require_environment(request, body.environment_id)
    plan = await service(request).plan(who, body.instruction, project, scope, body.environment_id, body.scenario_id)
    await record(
        request, who, "functional_test.planned", scope, "functional_test_plan", plan["plan_id"],
        {
            "status": plan["status"],
            "scenario": (plan["scenario"] or {}).get("scenario_id"),
            "reason": (plan["blocked"] or {}).get("reason"),
        },
    )
    return public(plan)


@router.get("/plans/{plan_id}")
async def get_plan(request: Request, plan_id: PlanId, who=Depends(RUN)):
    plan, _ = await own_plan(request, who, plan_id)
    return public(plan)


@router.post("/plans/{plan_id}/run", status_code=202)
async def run_plan(request: Request, plan_id: PlanId, body: RunRequest | None = None, who=Depends(RUN)):
    """The person's confirmation of a plan they were shown."""
    plan, scope = await own_plan(request, who, plan_id)
    status = public(plan)["status"]
    if status != READY:
        reasons = {
            "blocked": "This plan is blocked and cannot be run.",
            "used": "This plan has already been run.",
            "expired": "This plan has expired. Plan the test again.",
        }
        raise Problem(reasons[status], 409)
    scenario = SCENARIOS.get(plan["scenario"]["scenario_id"])
    if scenario is None or scenario.version != plan["scenario"]["version"]:
        raise Problem("The scenario has changed since this plan was made. Plan the test again.", 409)
    require_environment(request, plan["environment"]["environment_id"])
    try:
        run = await service(request).run_plan(who, plan, (body or RunRequest()).mode)
    except Busy as exc:
        raise Problem(str(exc), 409) from None
    if run is None:
        raise Problem("This plan has already been run.", 409)
    await record(
        request, who, "functional_test.requested", scope, "functional_test_run", run["run_id"],
        {"scenario": scenario.scenario_id, "plan_id": plan_id},
    )
    return {"run_id": run["run_id"], "status": run["status"]}


@router.get("/runs")
async def list_runs(
    request: Request,
    who=Depends(READ),
    project_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
):
    ids = await chosen_projects(request, who, project_id, ["functional_tests.read"])
    return await asyncio.to_thread(service(request).runs.list, who.organization_id, 50, ids)


@router.get("/history")
async def history(
    request: Request,
    who=Depends(READ),
    project_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
):
    """Runs, and the instructions that were refused at planning, newest first."""
    ids = await chosen_projects(request, who, project_id, ["functional_tests.read"])
    runs = await asyncio.to_thread(service(request).runs.list, who.organization_id, 50, ids)
    refused = await asyncio.to_thread(service(request).runs.blocked_plans, who.organization_id, ids, 50)
    names = await project_names(request, who, {row["project_id"] for row in [*runs, *refused]})
    entries = [
        {
            "kind": "run", "id": run["run_id"], "project_id": run["project_id"],
            "project_name": names.get(run["project_id"]), "title": title_of(run["scenario"]),
            "instruction": run.get("instruction", ""), "status": run["status"], "summary": run["summary"],
            "requested_by": run["requested_by"]["name"], "requested_at": run["requested_at"],
            "review": latest_review(run), "blocked": None,
        }
        for run in runs
    ] + [
        {
            "kind": "plan", "id": plan["plan_id"], "project_id": plan["project_id"],
            "project_name": names.get(plan["project_id"]), "title": "Not planned",
            "instruction": plan["instruction"], "status": BLOCKED, "summary": plan["blocked"]["message"],
            "requested_by": plan["requested_by"]["name"], "requested_at": plan["created_at"],
            "review": None, "blocked": plan["blocked"],
        }
        for plan in refused
    ]
    return sorted(entries, key=lambda entry: entry["requested_at"], reverse=True)[:50]


@router.get("/report")
async def report(
    request: Request,
    who=Depends(REPORT),
    project_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
):
    """Outcomes and criterion results. No evidence, instruction or screenshot is included."""
    ids = await chosen_projects(request, who, project_id, REPORT_PERMISSIONS)
    runs = service(request).runs
    counts = await asyncio.to_thread(runs.counts, who.organization_id, ids)
    results = await asyncio.to_thread(runs.results, who.organization_id, ids, 50)
    names = await project_names(request, who, {row[0] for row in counts} | {row["project_id"] for row in results})
    empty = dict.fromkeys((*FINISHED, QUEUED, RUNNING), 0)
    totals, projects = dict(empty), {}
    for project, status, count in counts:
        totals[status] = totals.get(status, 0) + count
        row = projects.setdefault(
            project, {"project_id": project, "project_name": names.get(project), "counts": dict(empty)}
        )
        row["counts"][status] = row["counts"].get(status, 0) + count

    def rate(tally):
        # Blocked and cancelled runs say nothing about the application, so they are not counted.
        judged = tally[PASSED] + tally[FAILED]
        return round(tally[PASSED] / judged, 4) if judged else None

    return {
        "generated_at": datetime.now(UTC),
        "totals": totals,
        "pass_rate": rate(totals),
        "projects": sorted(
            (dict(row, pass_rate=rate(row["counts"])) for row in projects.values()),
            key=lambda row: row["project_name"] or "",
        ),
        "results": [
            {
                "run_id": run["run_id"], "project_id": run["project_id"],
                "project_name": names.get(run["project_id"]), "title": title_of(run["scenario"]),
                "status": run["status"], "summary": run["summary"].split("\n")[0][:300],
                "requested_at": run["requested_at"], "finished_at": run["finished_at"],
                "criteria": [
                    {key: row[key] for key in ("criterion_id", "text", "verdict")} for row in run["criteria"]
                ],
                "review": latest_review(run),
            }
            for run in results
        ],
    }


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: RunId, who=Depends(READ)):
    run, scope = await owned(request, who, run_id)
    scenario = SCENARIOS.get(run["scenario"])
    steps = await asyncio.to_thread(service(request).runs.steps_of, run_id)
    # An exploration has no plan made in advance: each step is named as the agent takes it.
    planned = scenario.describe()["steps"] if scenario else [
        {"step_id": s["step_id"], "title": s["title"], "actor": s["actor"]} for s in steps]
    return {
        **run,
        "title": title_of(run["scenario"]),
        "planned_steps": planned,
        "steps": steps,
        "can_stop": run["status"] in {QUEUED, RUNNING} and may_stop(who, run, scope),
        "can_review": run["status"] in FINISHED and who.allows("functional_tests.review", scope),
    }


def may_stop(who, run, scope):
    """Stopping a run of a testing session stops the whole session, so it needs the session's permission. A person
    who started a session on an application they may still test on can stop their own."""
    if run.get("scenario") == "autonomous" and run.get("session_id") and not who.allows(
            "functional_tests.run_all", ResourceScope(who.organization_id)):
        return scope is not None and scope.project_id is not None
    needed = "functional_tests.run_all" if run.get("session_id") else "functional_tests.run"
    return who.allows(needed, scope)


@router.post("/runs/{run_id}/stop", status_code=202)
async def stop_run(request: Request, run_id: RunId, who=Depends(RUN)):
    run, scope = await owned(request, who, run_id)
    if not may_stop(who, run, scope):
        raise Problem(FORBIDDEN, 403)
    if not await service(request).stop_run(who, run_id):
        raise Problem("This run has already finished.", 409)
    await record(
        request, who, "functional_test.stopped", scope, "functional_test_run", run_id, {"scenario": run["scenario"]}
    )
    return {"run_id": run_id, "stopping": True, "status": CANCELLED}


@router.post("/runs/{run_id}/review", status_code=201)
async def review_run(request: Request, run_id: RunId, body: ReviewRequest, who=Depends(REVIEW)):
    run, scope = await owned(request, who, run_id)
    if not who.allows("functional_tests.review", scope):
        raise Problem(FORBIDDEN, 403)
    comment = body.comment.strip()
    if body.decision == "needs_attention" and not comment:
        raise Problem("Say what needs attention.", 422)
    review = {
        "account_id": who.account_id, "name": who.name, "decision": body.decision, "comment": comment,
        "at": datetime.now(UTC),
    }
    if not await asyncio.to_thread(service(request).runs.add_review, run_id, review):
        raise Problem("Only a finished run can be reviewed.", 409)
    await record(
        request, who, "functional_test.reviewed", scope, "functional_test_run", run_id,
        {"decision": body.decision, "status": run["status"]},
    )
    return {"run_id": run_id, "decision": body.decision}


@router.get("/runs/{run_id}/live")
async def live(request: Request, run_id: RunId, who=Depends(READ)):
    """What the run's browser is doing now: the latest action, frame number and step."""
    run, _ = await owned(request, who, run_id)
    runs = service(request).runs
    state = await asyncio.to_thread(runs.live, run_id)
    steps = await asyncio.to_thread(runs.steps_of, run_id)
    events = await asyncio.to_thread(runs.recent_events, run_id)
    step = steps[-1] if steps else None
    return {
        "active": run["status"] in {QUEUED, RUNNING},
        "status": run["status"],
        "mode": run.get("mode", "headless"),
        "mode_note": run.get("mode_note", ""),
        "frame": state.get("frame", 0),
        "actor": state.get("actor") or "",
        "actors": state.get("actors") or [],
        "path": state.get("path") or "",
        "viewport": state.get("viewport"),
        "action": state.get("action"),
        "step": step and {key: step.get(key) for key in ("seq", "title", "status", "actor")},
        "events": events,
        "error": run["summary"] if run["status"] == BLOCKED else "",
    }


@router.get("/runs/{run_id}/live/frame")
async def frame(request: Request, run_id: RunId, who=Depends(READ)):
    run, _ = await owned(request, who, run_id)
    if run["status"] == RUNNING:
        try:
            data = await asyncio.to_thread((EVIDENCE_ROOT / run_id / PREVIEW / "frame.jpg").read_bytes)
        except OSError:
            data = b""
        if data:
            return Response(data, media_type="image/jpeg",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    raise Problem("No preview picture is available.", 404)


@router.get("/runs/{run_id}/diagnostics")
async def run_diagnostics(request: Request, run_id: RunId, who=Depends(READ)):
    """Requests, console errors, exceptions, screen outlines and what they suggest."""
    run, scope = await owned(request, who, run_id)
    runs = service(request).runs
    events = await asyncio.to_thread(runs.diagnostics_of, run_id)
    steps = await asyncio.to_thread(runs.steps_of, run_id)
    finished = run["status"] in FINISHED
    return {
        "network": [e for e in events if e["kind"] == "network"],
        "console": [e for e in events if e["kind"] in ("console", "exception")],
        "elements": [e for e in events if e["kind"] == "dom"],
        "findings": diagnostics.findings(run, steps, events, SCENARIOS.get(run["scenario"])) if finished else [],
        "analysis": run.get("analysis"),
        "can_analyze": (
            run["scenario"] != "autonomous" and run["status"] == FAILED and not run.get("analysis") and who.allows("functional_tests.run", scope)
        ),
    }


@router.post("/runs/{run_id}/analysis", status_code=201)
async def analyze_run(request: Request, run_id: RunId, who=Depends(RUN)):
    """Ask the configured model for suspected causes. It can cost money, so only on request, once."""
    run, scope = await owned(request, who, run_id)
    if not who.allows("functional_tests.run", scope):
        raise Problem(FORBIDDEN, 403)
    if run["status"] != FAILED or run["scenario"] == "autonomous":
        raise Problem("Only a failed registered scenario can be investigated here.", 409)
    agent = service(request)
    if run.get("analysis") or run_id in agent.investigating:
        raise Problem("This run has already been investigated.", 409)
    agent.investigating.add(run_id)
    try:
        result = await agent.investigate(who, run)
    finally:
        agent.investigating.discard(run_id)
    await record(
        request, who, "functional_test.analyzed", scope, "functional_test_run", run_id,
        {"requests": result["requests"], "causes": len(result["hypotheses"])},
    )
    return result


@router.get("/runs/{run_id}/report.pdf")
async def report_pdf(request: Request, run_id: RunId, who=Depends(REPORT)):
    """The execution report. Whoever may read the run gets it in full; a holder of the report
    permission alone gets the summary, which carries no evidence."""
    run = await asyncio.to_thread(service(request).runs.get, run_id, who.organization_id)
    if run and run["scenario"] == "autonomous":
        return await session_report(request, run["session_id"], who)
    detailed, scope = None, None
    for permission, full in (("functional_tests.read", True), ("functional_tests.report", False)):
        if run is None:
            break
        try:
            _, scope = await scope_for(request, who, run.get("project_id"), permission)
        except Problem:
            continue
        detailed = full
        break
    if detailed is None:
        raise Problem("Test run not found.", 404)
    if run["status"] not in FINISHED:
        raise Problem("The report is available when the run has finished.", 409)
    names = await project_names(request, who, {run.get("project_id")})
    path = await asyncio.to_thread(
        reports.ensure, service(request).runs, run_id, names.get(run.get("project_id")), detailed
    )
    await record(request, who, "functional_test.report_downloaded", scope, "functional_test_run", run_id,
                 {"detailed": detailed})
    return FileResponse(
        path, media_type="application/pdf", filename=f"functional-test-report-{run_id}.pdf",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.get("/runs/{run_id}/evidence/{name}")
async def evidence(request: Request, run_id: RunId, name: str, who=Depends(READ)):
    run, _ = await owned(request, who, run_id)
    # Only a file recorded in this run's manifest is served; the name is never used as a path otherwise.
    if name not in {row["name"] for row in run["evidence"]}:
        raise Problem("Evidence not found.", 404)
    path = EVIDENCE_ROOT / run_id / name
    if not path.is_file():
        raise Problem("This evidence file is no longer on the server.", 404)
    return FileResponse(
        path, media_type=EVIDENCE_TYPES[path.suffix],
        filename=name if path.suffix == ".zip" else None,  # a trace is saved and opened locally
        headers={"X-Content-Type-Options": "nosniff"},
    )


# Testing sessions: every scenario in one action. Held through the Super User role only.


def is_operator(who):
    return not who.trusted and who.allows("functional_tests.run_all", ResourceScope(who.organization_id))


async def own_session(request, who, session_id):
    session = await asyncio.to_thread(service(request).runs.get_session, session_id, who.organization_id)
    if session is None or not (is_operator(who) or await session_owner(request, who, session)):
        raise Problem("Testing session not found.", 404)
    return session


async def session_owner(request, who, session):
    """A session on an authorized application, started by this person, on a project they may still test."""
    return (session.get("strategy") in ("autonomous", "smoke") and bool(session.get("environment"))
            and session["requested_by"].get("account_id") == who.account_id and who.account_id is not None
            and await may_run(request, who, session.get("project_id")))


def session_blocker(request):
    """Why no scenario at all can run on this server now, or an empty string."""
    reason = environments.unavailable(environments.ISOLATED, service(request).uri)
    if reason:
        return reason
    problems = [unavailable(s) for s in SCENARIOS.values()]
    return problems[0] if problems and all(problems) else ""


async def autonomous_blocker(request, who, external=False):
    """Why autonomous testing cannot start now, or an empty string. No model is contacted. ``external`` asks about
    an authorized application, which needs no throwaway copy of this one and is open to a person who may test there."""
    agent = service(request)
    if not external and not is_operator(who):
        return "Autonomous testing is for the signed-in Organization Super User."
    if not agent.cfg.functional_tests_autonomous:
        return "Autonomous testing is off. Set FUNCTIONAL_TESTS_AUTONOMOUS=true and restart the server."
    if reason := (None if external else environments.unavailable(environments.ISOLATED, agent.uri)) or unavailable(EXPLORER):
        return reason
    from .exploration.execution import provider_target

    try:
        target = provider_target(agent, await agent.app_store.prefs())
    except Problem as exc:
        return exc.message
    setting = used_up(await agent.spending(), target.local)
    return f"The spending allowance ({setting}) is used up." if setting else ""


def used_up(spending, local):
    """The setting whose cumulative allowance leaves nothing for a paid request, or an empty string."""
    if local:  # a loopback provider costs nothing, so no allowance can run out for it
        return ""
    for kind, setting in (("planning", "FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD"),
                          ("application", "LLM_SPEND_ALLOWANCE_USD")):
        row = spending[kind]
        if row["allowance_usd"] is not None and row["spent_usd"] >= row["allowance_usd"]:
            return setting
    return ""


@router.get("/sessions")
async def list_sessions(request: Request, who=Depends(SESSIONS)):
    """What one action would run now, and the latest sessions."""
    agent = service(request)
    operator = is_operator(who)
    rows = await asyncio.to_thread(agent.runs.list_sessions, who.organization_id, 10 if operator else 50)
    blocked = await autonomous_blocker(request, who)
    external = await autonomous_blocker(request, who, external=True)
    rows = [row for row in rows if operator or await session_owner(request, who, row)][:10]
    return {
        "unavailable": session_blocker(request),
        "autonomous": not blocked,
        "autonomous_unavailable": blocked,
        "environment_unavailable": external,
        "cost_limit": agent.cfg.functional_tests_agent_cost_usd,
        "modes": environments.modes(),
        "scenarios": [
            {"scenario_id": s.scenario_id, "title": s.title, "unavailable": unavailable(s)} for s in SCENARIOS.values()
        ],
        "investigate": agent.cfg.functional_tests_auto_investigate,
        "sessions": [sessions.brief(row) for row in rows],
    }


async def environment_for(request, who, environment_id, model=True):
    """What a session on an authorized environment is bound to, or the reason it cannot start. No model and
    no application is contacted."""
    agent = service(request)
    if not environment_id:
        raise Problem("Choose the testing environment.", 422)
    from .external import config

    row = await asyncio.to_thread(agent.environments.get, environment_id, who.organization_id)
    # Another project's environment is indistinguishable from a missing one; having been given the right to test
    # on a project never skips the environment's own authorization checked just below.
    if row is None or not await may_run(request, who, row["project_id"]):
        raise Problem("Testing environment not found.", 404)
    await authorize_project(database(request), who, row["project_id"], "requirements.read")
    if reason := config.usable(row):
        raise Problem(reason, 409)
    if reason := unavailable(EXPLORER):
        raise Problem(reason, 409)
    if model:  # a smoke run asks no model, so it needs neither the autonomous switch nor an allowance
        if not agent.cfg.functional_tests_autonomous:
            raise Problem("Autonomous testing is off. Set FUNCTIONAL_TESTS_AUTONOMOUS=true and restart the server.", 409)
        from .exploration.execution import provider_target

        try:
            target = provider_target(agent, await agent.app_store.prefs())
        except Problem as exc:
            raise Problem(exc.message, 409) from None
        if setting := used_up(await agent.spending(), target.local):
            raise Problem(f"The spending allowance ({setting}) is used up.", 409)
    return {"environment_id": row["environment_id"], "name": row["name"], "type": row["type"],
            "project_id": row["project_id"], "fingerprint": row["authorization"]["fingerprint"]}


@router.post("/sessions", status_code=202)
async def start_session(request: Request, body: SessionRequest | None = None, who=Depends(SESSIONS)):
    body = body or SessionRequest()
    agent = service(request)
    environment = suite = None
    if body.strategy == "autonomous":
        if not is_operator(who):
            raise Problem(FORBIDDEN, 403)
        if reason := await autonomous_blocker(request, who):
            raise Problem(reason, 409)
    elif body.strategy in ("environment", "smoke"):
        environment = await environment_for(request, who, body.environment_id, model=body.strategy != "smoke")
        if body.strategy == "smoke":
            suite = await asyncio.to_thread(agent.suites.get, who.organization_id, body.suite_id or "")
            if suite is None or suite["project_id"] != environment["project_id"]:
                raise Problem("Smoke suite not found for this application's project.", 404)
            if suite["state"] != agent.suites.APPROVED:
                raise Problem("A smoke suite is run only after a person has approved it.", 409)
    elif not is_operator(who):
        raise Problem(FORBIDDEN, 403)
    elif reason := session_blocker(request):
        raise Problem(reason, 409)
    if environment and body.strategy != "smoke" and (reason := await autonomous_blocker(request, who, external=True)):  # a smoke run needs no model
        raise Problem(reason, 409)
    try:
        session = await agent.start_session(who, body.mode, body.strategy, environment=environment, device=body.device,
                                          suite=suite)
    except Busy as exc:
        raise Problem(str(exc), 409) from None
    await record(
        request, who, "functional_test.session_requested", ResourceScope(who.organization_id),
        "functional_test_session", session["session_id"],
        {"strategy": body.strategy, "scenarios": [entry["scenario_id"] for entry in session["scenarios"]],
         "device": body.device, **({"suite_id": suite["suite_id"]} if suite else {}),
         **({"environment_id": environment["environment_id"]} if environment else {})},
    )
    return {"session_id": session["session_id"], "status": session["status"]}


def recorded_actions(history, test_id):
    """The actions that lead through a test. None for the first load, which is checked before any action."""
    for i, action in enumerate(history):
        if action["test"] == test_id:
            return history[: i + 1]
    return []


@router.post("/sessions/{session_id}/tests/{test_id}/{operation}")
async def generated_test(request: Request, session_id: SessionId,
                         test_id: Annotated[str, Path(pattern=r"^T[0-9]{3}$")],
                         operation: Literal["approve", "rerun"], who=Depends(SESSIONS)):
    if not is_operator(who):
        raise Problem("Only the Organization Super User approves a test for reuse.", 403)
    session = await own_session(request, who, session_id)
    data = session.get("exploration") or {}
    test = next((t for t in data.get("tests", []) if t["id"] == test_id), None)
    if not test or session.get("strategy") != "autonomous" or session["status"] not in FINISHED:
        raise Problem("Finished generated test not found.", 404)
    if test["status"] not in ("passed", "failed"):
        raise Problem("Only a test with a verified assertion can be approved.", 409)
    agent = service(request)
    result = {"session_id": session_id}
    if operation == "approve":
        await asyncio.to_thread(agent.runs.approve, session, test_id, who)
    else:
        if test_id not in session.get("approvals", {}):
            raise Problem("Review and approve the generated test first.", 409)
        actions = recorded_actions(data["history"], test_id)
        if not actions:
            raise Problem("Every run checks the first page load. Start testing again to check it.", 409)
        try:
            replay = await agent.start_session(who, strategy="replay", replay={
                "source": session_id, "test": test_id, "actions": actions, "version": data["version"],
            })
        except Busy as exc:
            raise Problem(str(exc), 409) from None
        result = {"session_id": replay["session_id"]}
    await record(request, who, "functional_test." + operation, ResourceScope(who.organization_id),
                 "functional_test_session", session_id, {"test": test_id, **result})
    return result


@router.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: SessionId, who=Depends(SESSIONS)):
    session = await own_session(request, who, session_id)
    return await asyncio.to_thread(sessions.view, service(request).runs, session)


@router.post("/sessions/{session_id}/stop", status_code=202)
async def stop_session(request: Request, session_id: SessionId, who=Depends(SESSIONS)):
    await own_session(request, who, session_id)
    if not await service(request).stop_session(who, session_id):
        raise Problem("This testing session has already finished.", 409)
    await record(
        request, who, "functional_test.session_stopped", ResourceScope(who.organization_id),
        "functional_test_session", session_id, {},
    )
    return {"session_id": session_id, "stopping": True}


@router.get("/sessions/{session_id}/report.pdf")
async def session_report(request: Request, session_id: SessionId, who=Depends(SESSIONS)):
    """One report of everything the session did."""
    session = await own_session(request, who, session_id)
    if session["status"] not in FINISHED:
        raise Problem("The report is available when the testing session has finished.", 409)
    path = await asyncio.to_thread(reports.ensure_session, service(request).runs, session_id)
    await record(
        request, who, "functional_test.report_downloaded", ResourceScope(who.organization_id),
        "functional_test_session", session_id, {"detailed": True},
    )
    return FileResponse(
        path, media_type="application/pdf", filename=f"functional-testing-report-{session_id}.pdf",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )
