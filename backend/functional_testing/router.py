"""API for functional test plans and runs. Mounted only when FUNCTIONAL_TESTS_ENABLED is true.

A request carries an instruction, a scenario or plan identifier and a project: never an address,
script, selector or database.

Scope. A run or plan either belongs to one project, and is governed by the caller's permissions on
that project, or to the whole organization, and then needs the permission at organization scope.
The project decides who may start and see a run; the run itself never touches that project's data.
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from ..app.access import FORBIDDEN, authorize_project, principal_of, visible_project_ids
from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from .runner import EVIDENCE_ROOT, EVIDENCE_TYPES
from .scenarios import SCENARIOS, unavailable
from .storage import READY, Busy

RunId = Annotated[str, Path(pattern=r"^FTR-[0-9a-f]{32}$")]
PlanId = Annotated[str, Path(pattern=r"^FTP-[0-9a-f]{32}$")]
ProjectId = Annotated[str | None, Field(min_length=1, max_length=80)]

router = APIRouter(prefix="/api/functional-tests", tags=["functional tests"])


class Holds:
    """A route guard: the caller holds the permission somewhere. Each handler then checks the
    scope of the particular plan or run."""

    guarded = True

    def __init__(self, permission):
        self.permission = permission

    async def __call__(self, request: Request):
        who = principal_of(request)
        reach = who.reach(self.permission, who.organization_id)
        if not (reach.everything or reach.portfolios or reach.projects):
            raise Problem(FORBIDDEN, 403)
        return who


READ = Holds("functional_tests.read")
RUN = Holds("functional_tests.run")


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(min_length=1, max_length=2000)
    project_id: ProjectId = None


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str = Field(min_length=1, max_length=60)
    project_id: ProjectId = None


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
    if run is not None:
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


@router.get("/scenarios", dependencies=[Depends(READ)])
async def scenarios():
    return [dict(s.describe(), unavailable=unavailable(s)) for s in SCENARIOS.values()]


@router.post("/plans", status_code=201)
async def make_plan(request: Request, body: PlanRequest, who=Depends(RUN)):
    project, scope = await scope_for(request, who, body.project_id, "functional_tests.run")
    if not body.instruction.strip():
        raise Problem("Describe what to test.", 422)
    plan = await service(request).plan(who, body.instruction, project, scope)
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


async def queued(request, who, scope, run, detail):
    await record(request, who, "functional_test.requested", scope, "functional_test_run", run["run_id"], detail)
    return {"run_id": run["run_id"], "status": run["status"]}


@router.post("/plans/{plan_id}/run", status_code=202)
async def run_plan(request: Request, plan_id: PlanId, who=Depends(RUN)):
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
    try:
        run = await service(request).run_plan(who, plan)
    except Busy as exc:
        raise Problem(str(exc), 409) from None
    if run is None:
        raise Problem("This plan has already been run.", 409)
    return await queued(request, who, scope, run, {"scenario": scenario.scenario_id, "plan_id": plan_id})


@router.post("/runs", status_code=202)
async def start_run(request: Request, body: RunRequest, who=Depends(RUN)):
    """Run a registered scenario by name, without an instruction."""
    project, scope = await scope_for(request, who, body.project_id, "functional_tests.run")
    if body.scenario not in SCENARIOS:
        raise Problem("Unknown scenario.", 422)
    try:
        run = await service(request).submit(who, body.scenario, project["project_id"] if project else None)
    except Busy as exc:
        raise Problem(str(exc), 409) from None
    return await queued(request, who, scope, run, {"scenario": body.scenario})


@router.get("/runs")
async def list_runs(
    request: Request,
    who=Depends(READ),
    project_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
):
    if project_id:
        await authorize_project(database(request), who, project_id, "functional_tests.read")
        ids = [project_id]
    else:
        ids = await visible_project_ids(database(request), who, "functional_tests.read")
    return await asyncio.to_thread(service(request).runs.list, who.organization_id, 50, ids)


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: RunId, who=Depends(READ)):
    run, scope = await owned(request, who, run_id)
    scenario = SCENARIOS.get(run["scenario"])
    return {
        **run,
        "title": scenario.title if scenario else run["scenario"],
        "planned_steps": scenario.describe()["steps"] if scenario else [],
        "steps": await asyncio.to_thread(service(request).runs.steps_of, run_id),
        "can_stop": run["status"] in {"queued", "running"} and who.allows("functional_tests.run", scope),
    }


@router.post("/runs/{run_id}/stop", status_code=202)
async def stop_run(request: Request, run_id: RunId, who=Depends(RUN)):
    run, scope = await owned(request, who, run_id)
    if not who.allows("functional_tests.run", scope):
        raise Problem(FORBIDDEN, 403)
    if not await service(request).stop_run(who, run_id):
        raise Problem("This run has already finished.", 409)
    await record(
        request, who, "functional_test.stopped", scope, "functional_test_run", run_id, {"scenario": run["scenario"]}
    )
    return {"run_id": run_id, "stopping": True}


@router.get("/runs/{run_id}/evidence/{name}")
async def evidence(request: Request, run_id: RunId, name: str, who=Depends(READ)):
    run, _ = await owned(request, who, run_id)
    # Only a file recorded in this run's manifest is served; the name is never used as a path otherwise.
    if name not in {row["name"] for row in run["evidence"]}:
        raise Problem("Evidence not found.", 404)
    path = EVIDENCE_ROOT / run_id / name
    if not path.is_file():
        raise Problem("This evidence file is no longer on the server.", 404)
    return FileResponse(path, media_type=EVIDENCE_TYPES[path.suffix], headers={"X-Content-Type-Options": "nosniff"})
