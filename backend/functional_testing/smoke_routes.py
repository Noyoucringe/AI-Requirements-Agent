"""Smoke-test import routes: preview a spreadsheet, save it as a pending suite, approve exactly what was imported.

Nothing here runs a browser. A saved suite waits for a person's approval; running approved suites is not built yet.
"""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Path, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from ..app.access import authorize_project
from ..app.models import Problem
from ..app.rbac import audit
from ..app.rbac.principal import ResourceScope
from . import smoke
from .router import RUN_ALL, service

SuiteId = Annotated[str, Path(pattern=r"^SMK-[0-9a-f]{24}$")]
router = APIRouter(prefix="/api/functional-tests/smoke", tags=["smoke tests"])
TEMPLATE = (
    "Case ID,Title,Steps,Expected result,Priority\n"
    'TC-1,Open the customer list,"open /customers\nexpect text ""Customers""",The list is shown,High\n'
    'TC-2,Register a customer,"open /customers/new\nfill ""First name"" with ""Test""\nclick ""Register customer""\n'
    'expect text ""Customer registered.""",A new customer is registered,Medium\n'
)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=10000)


def person(who):
    return {"account_id": who.account_id, "name": who.name}


async def read_upload(file):
    data = await file.read(smoke.MAX_BYTES + 1)
    return file.filename or "", data


def mapping_of(text):
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        raise Problem("The column mapping is not valid.", 422) from None
    if not isinstance(value, dict) or len(value) > 10:
        raise Problem("The column mapping is not valid.", 422)
    return value


async def checked_project(request, who, project_id):
    await authorize_project(request.app.state.store.db, who, project_id, "requirements.read")


@router.get("/template.csv")
async def template(who=Depends(RUN_ALL)):
    return Response(TEMPLATE, media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="smoke-test-template.csv"', "X-Content-Type-Options": "nosniff"})


@router.post("/preview")
async def preview(request: Request, project_id: Annotated[str, Form(max_length=80)],
                  file: Annotated[UploadFile, File()], mapping: Annotated[str, Form(max_length=2000)] = "",
                  who=Depends(RUN_ALL)):
    await checked_project(request, who, project_id)
    name, data = await read_upload(file)
    try:
        return await asyncio.to_thread(smoke.preview, name, data, mapping_of(mapping))
    except smoke.Refused as exc:
        raise Problem(str(exc), 422) from None


@router.post("", status_code=201)
async def save(request: Request, project_id: Annotated[str, Form(max_length=80)],
               file: Annotated[UploadFile, File()], mapping: Annotated[str, Form(max_length=2000)] = "",
               who=Depends(RUN_ALL)):
    await checked_project(request, who, project_id)
    name, data = await read_upload(file)
    try:
        shown = await asyncio.to_thread(smoke.preview, name, data, mapping_of(mapping))
        row = await asyncio.to_thread(
            service(request).suites.save, who.organization_id, project_id, name, shown["sha256"], shown["cases"],
            person(who))
    except smoke.Refused as exc:
        raise Problem(str(exc), 422 if "already" not in str(exc) else 409) from None
    await audit.record(request.app.state.store.db, who, "functional_test.smoke_imported",
                       resource_type="smoke_suite", resource_id=row["suite_id"],
                       after={"cases": len(row["cases"]), "with_problems": sum(bool(c["problems"]) for c in row["cases"])},
                       scope=ResourceScope(who.organization_id))
    return row


@router.get("/{suite_id}")
async def get_suite(request: Request, suite_id: SuiteId, who=Depends(RUN_ALL)):
    row = await asyncio.to_thread(service(request).suites.get, who.organization_id, suite_id)
    if row is None:
        raise Problem("Suite not found.", 404)
    await checked_project(request, who, row["project_id"])
    return row


@router.post("/{suite_id}/approve")
async def approve(request: Request, suite_id: SuiteId, body: Approval, who=Depends(RUN_ALL)):
    suites = service(request).suites
    row = await asyncio.to_thread(suites.get, who.organization_id, suite_id)
    if row is None:
        raise Problem("Suite not found.", 404)
    await checked_project(request, who, row["project_id"])
    if not await asyncio.to_thread(suites.approve, who.organization_id, suite_id, body.version, person(who)):
        raise Problem("The suite changed, was already decided, or has cases with problems. Reload it.", 409)
    await audit.record(request.app.state.store.db, who, "functional_test.smoke_approved",
                       resource_type="smoke_suite", resource_id=suite_id, after={"version": body.version + 1},
                       scope=ResourceScope(who.organization_id))
    return {"suite_id": suite_id, "state": suites.APPROVED, "version": body.version + 1}
