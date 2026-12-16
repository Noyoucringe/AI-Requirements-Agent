"""API for functional test runs. Mounted only when FUNCTIONAL_TESTS_ENABLED is true.

A request names a scenario and nothing else: no address, script, selector or database.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from ..app.access import Authorize
from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from .runner import EVIDENCE_ROOT, EVIDENCE_TYPES
from .scenarios import SCENARIOS
from .storage import Busy

READ = Authorize("functional_tests.read")
RUN = Authorize("functional_tests.run")
RunId = Annotated[str, Path(pattern=r"^FTR-[0-9a-f]{32}$")]

router = APIRouter(prefix="/api/functional-tests", tags=["functional tests"])


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str = Field(min_length=1, max_length=60)


def service(request):
    return request.app.state.functional


async def owned(request, who, run_id):
    run = await asyncio.to_thread(service(request).runs.get, run_id, who.organization_id)
    if run is None:
        raise Problem("Test run not found.", 404)
    return run


@router.get("/scenarios", dependencies=[Depends(READ)])
async def scenarios():
    return [
        {"scenario_id": s.scenario_id, "title": s.title, "description": s.description, "steps": list(s.steps)}
        for s in SCENARIOS.values()
    ]


@router.post("/runs", status_code=202)
async def start_run(request: Request, body: RunRequest, who=Depends(RUN)):
    if body.scenario not in SCENARIOS:
        raise Problem("Unknown scenario.", 422)
    try:
        run = await service(request).submit(who, body.scenario)
    except Busy as exc:
        raise Problem(str(exc), 409) from None
    await audit.record(
        request.app.state.store.db,
        who,
        "functional_test.requested",
        resource_type="functional_test_run",
        resource_id=run["run_id"],
        after={"scenario": body.scenario},
        scope=ResourceScope(who.organization_id),
    )
    return {"run_id": run["run_id"], "status": run["status"]}


@router.get("/runs")
async def list_runs(request: Request, who=Depends(READ)):
    return await asyncio.to_thread(service(request).runs.list, who.organization_id)


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: RunId, who=Depends(READ)):
    run = await owned(request, who, run_id)
    return {**run, "steps": await asyncio.to_thread(service(request).runs.steps_of, run_id)}


@router.get("/runs/{run_id}/evidence/{name}")
async def evidence(request: Request, run_id: RunId, name: str, who=Depends(READ)):
    run = await owned(request, who, run_id)
    # Only a file recorded in this run's manifest is served; the name is never used as a path otherwise.
    if name not in {row["name"] for row in run["evidence"]}:
        raise Problem("Evidence not found.", 404)
    path = EVIDENCE_ROOT / run_id / name
    if not path.is_file():
        raise Problem("This evidence file is no longer on the server.", 404)
    return FileResponse(path, media_type=EVIDENCE_TYPES[path.suffix], headers={"X-Content-Type-Options": "nosniff"})
