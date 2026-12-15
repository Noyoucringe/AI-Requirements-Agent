"""Organization structure: clients, business units and portfolios.

The hierarchy is Organization -> Client / Business Unit -> Portfolio -> Project. Whether a
portfolio hangs under a client or a business unit is configurable: both links are optional,
because the reference does not make either mandatory.
"""

import unicodedata
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from pymongo.errors import DuplicateKeyError

from ..access import Authorize, principal_of
from ..db import now
from ..models import Problem, Short, Strict
from ..rbac import ResourceScope, audit, service
from ..rbac import permissions as p

router = APIRouter(prefix="/api/organization")


def normalized(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def rid(request):
    return getattr(request.state, "request_id", None)


def org_scope(who):
    return ResourceScope(who.organization_id)


class Named(Strict):
    name: Short
    description: str = ""
    status: Literal["active", "inactive"] = "active"


class BusinessUnit(Named):
    client_id: str | None = None


class PortfolioBody(Strict):
    name: Short
    description: str = ""
    client_id: str | None = None
    business_unit_id: str | None = None


class PortfolioUpdate(PortfolioBody):
    status: Literal["setup", "active", "archived"] = "setup"


@router.get("/structure", dependencies=[Depends(Authorize(member=True))])
async def structure(request: Request):
    """The organization, its clients and business units, and the portfolios the caller may see."""
    who = principal_of(request)
    store = request.app.state.store
    db = store.db
    scope = org_scope(who)
    can_structure = who.allows("organization.read", scope)
    clients = (
        await db.clients.find({"organization_id": who.organization_id}, {"_id": 0}).sort("name", 1).to_list()
        if can_structure
        else []
    )
    units = (
        await db.business_units.find({"organization_id": who.organization_id}, {"_id": 0}).sort("name", 1).to_list()
        if can_structure
        else []
    )
    return {
        "organization": {
            k: store.organization.get(k) for k in ("organization_id", "name", "description", "status")
        },
        "clients": clients,
        "business_units": units,
        "portfolios": await portfolios(request),
        "can": {
            "manage_structure": who.allows("organization.manage_structure", scope),
            "create_portfolio": who.allows("portfolios.create", scope),
        },
    }


async def _keyed(db, collection, key, value, org):
    if value is None:
        return None
    row = await db[collection].find_one({key: value, "organization_id": org}, {"_id": 1})
    if not row:
        raise Problem("That client or business unit does not exist.", 422)
    return value


async def _create(request, collection, key, body, prefix, extra=None):
    who = principal_of(request)
    if not who.allows("organization.manage_structure", org_scope(who)):
        raise Problem("You do not have permission to manage the organization structure.", 403)
    db = request.app.state.store.db
    t = now()
    row = {
        key: f"{prefix}-{uuid4().hex}",
        "organization_id": who.organization_id,
        "name": body.name,
        "normalized_name": normalized(body.name),
        "description": body.description,
        "status": body.status,
        "created_by": who.account_id,
        "created_at": t,
        "updated_at": t,
        **(extra or {}),
    }
    try:
        await db[collection].insert_one(dict(row))
    except DuplicateKeyError:
        raise Problem("That name is already in use.", 409) from None
    await audit.record(
        db, who, f"{collection[:-1]}.create", resource_type=collection[:-1], resource_id=row[key],
        after={"name": row["name"], "status": row["status"]}, request_id=rid(request),
    )
    return {k: v for k, v in row.items() if k != "_id"}


async def _update(request, collection, key, identifier, body, extra=None):
    who = principal_of(request)
    if not who.allows("organization.manage_structure", org_scope(who)):
        raise Problem("You do not have permission to manage the organization structure.", 403)
    db = request.app.state.store.db
    values = {
        "name": body.name,
        "normalized_name": normalized(body.name),
        "description": body.description,
        "status": body.status,
        "updated_at": now(),
        **(extra or {}),
    }
    try:
        result = await db[collection].update_one(
            {key: identifier, "organization_id": who.organization_id}, {"$set": values}
        )
    except DuplicateKeyError:
        raise Problem("That name is already in use.", 409) from None
    if not result.matched_count:
        raise Problem("Record was not found.", 404)
    await audit.record(
        db, who, f"{collection[:-1]}.update", resource_type=collection[:-1], resource_id=identifier,
        after={"name": body.name, "status": body.status}, request_id=rid(request),
    )
    return await db[collection].find_one({key: identifier}, {"_id": 0})


@router.post("/clients", status_code=201, dependencies=[Depends(Authorize())])
async def create_client(body: Named, request: Request):
    return await _create(request, "clients", "client_id", body, "CLIENT")


@router.put("/clients/{client_id}", dependencies=[Depends(Authorize())])
async def update_client(client_id: str, body: Named, request: Request):
    return await _update(request, "clients", "client_id", client_id, body)


@router.post("/business-units", status_code=201, dependencies=[Depends(Authorize())])
async def create_unit(body: BusinessUnit, request: Request):
    who = principal_of(request)
    client = await _keyed(request.app.state.store.db, "clients", "client_id", body.client_id, who.organization_id)
    return await _create(request, "business_units", "business_unit_id", body, "UNIT", {"client_id": client})


@router.put("/business-units/{unit_id}", dependencies=[Depends(Authorize())])
async def update_unit(unit_id: str, body: BusinessUnit, request: Request):
    who = principal_of(request)
    client = await _keyed(request.app.state.store.db, "clients", "client_id", body.client_id, who.organization_id)
    return await _update(request, "business_units", "business_unit_id", unit_id, body, {"client_id": client})


async def portfolios(request):
    """Portfolios the caller may read, with counts limited to what they may see."""
    who = principal_of(request)
    db = request.app.state.store.db
    reach = who.reach("portfolios.read", who.organization_id)
    query = {"organization_id": who.organization_id}
    if not reach.everything:
        query["portfolio_id"] = {"$in": sorted(reach.portfolios) or ["\x00none"]}
    rows = await db.portfolios.find(query, {"_id": 0}).sort("name", 1).to_list()
    owners = {
        r["account_id"]: r
        async for r in db.accounts.find(
            {"account_id": {"$in": [x["owner_account_id"] for x in rows if x.get("owner_account_id")]}},
            {"account_id": 1, "name": 1},
        )
    }
    for row in rows:
        scope = ResourceScope(who.organization_id, row["portfolio_id"])
        visible = {"organization_id": who.organization_id, "portfolio_id": row["portfolio_id"],
                   **({} if who.allows("projects.read", scope) else {"project_id": "\x00none"})}
        row["project_count"] = await db.projects.count_documents(visible)
        row["owner_name"] = (owners.get(row.get("owner_account_id")) or {}).get("name")
        row["can"] = {
            "update": who.allows("portfolios.update", scope),
            "assign_owner": who.allows("portfolios.assign_owner", scope),
            "manage_users": who.allows("portfolio_users.create", scope),
        }
        if who.allows("portfolio_users.read", scope):
            row["user_count"] = await db.memberships.count_documents(
                {"organization_id": who.organization_id, "scope_type": "portfolio",
                 "scope_id": row["portfolio_id"], "current": True, "status": "active"}
            )
    return rows


@router.get("/portfolios", dependencies=[Depends(Authorize(member=True))])
async def list_portfolios(request: Request):
    return await portfolios(request)


@router.post("/portfolios", status_code=201, dependencies=[Depends(Authorize("portfolios.create"))])
async def create_portfolio(body: PortfolioBody, request: Request):
    who = principal_of(request)
    db = request.app.state.store.db
    client = await _keyed(db, "clients", "client_id", body.client_id, who.organization_id)
    unit = await _keyed(db, "business_units", "business_unit_id", body.business_unit_id, who.organization_id)
    t = now()
    row = {
        "portfolio_id": "PORTFOLIO-" + uuid4().hex,
        "organization_id": who.organization_id,
        "name": body.name,
        "normalized_name": normalized(body.name),
        "description": body.description,
        "client_id": client,
        "business_unit_id": unit,
        "owner_account_id": None,
        "status": "setup",
        "created_by": who.account_id,
        "created_at": t,
        "updated_at": t,
    }
    try:
        await db.portfolios.insert_one(dict(row))
    except DuplicateKeyError:
        raise Problem("A portfolio with that name already exists.", 409) from None
    await audit.record(
        db, who, "portfolio.create", resource_type="portfolio", resource_id=row["portfolio_id"],
        portfolio_id=row["portfolio_id"], after={"name": row["name"], "status": "setup"}, request_id=rid(request),
    )
    return {k: v for k, v in row.items() if k != "_id"}


@router.put("/portfolios/{portfolio_id}", dependencies=[Depends(Authorize(member=True))])
async def update_portfolio(portfolio_id: str, body: PortfolioUpdate, request: Request):
    who = principal_of(request)
    db = request.app.state.store.db
    scope = ResourceScope(who.organization_id, portfolio_id)
    row = await db.portfolios.find_one({"portfolio_id": portfolio_id, "organization_id": who.organization_id})
    if not row or not who.allows("portfolios.read", scope):
        raise Problem("Portfolio was not found.", 404)
    if not who.allows("portfolios.update", scope):
        raise Problem("You do not have permission to change this portfolio.", 403)
    client = await _keyed(db, "clients", "client_id", body.client_id, who.organization_id)
    unit = await _keyed(db, "business_units", "business_unit_id", body.business_unit_id, who.organization_id)
    values = {
        "name": body.name, "normalized_name": normalized(body.name), "description": body.description,
        "client_id": client, "business_unit_id": unit, "status": body.status, "updated_at": now(),
    }
    try:
        await db.portfolios.update_one({"portfolio_id": portfolio_id}, {"$set": values})
    except DuplicateKeyError:
        raise Problem("A portfolio with that name already exists.", 409) from None
    await audit.record(
        db, who, "portfolio.update", resource_type="portfolio", resource_id=portfolio_id, portfolio_id=portfolio_id,
        before={"name": row["name"], "status": row["status"]}, after={"name": body.name, "status": body.status},
        request_id=rid(request), scope=scope,
    )
    return await db.portfolios.find_one({"portfolio_id": portfolio_id}, {"_id": 0})


class OwnerBody(Strict):
    name: Short
    email: Short


@router.post("/portfolios/{portfolio_id}/owner", dependencies=[Depends(Authorize(member=True))])
async def assign_owner(portfolio_id: str, body: OwnerBody, request: Request):
    """Make a person the portfolio's owner: a Portfolio Owner membership plus the primary-owner link."""
    who = principal_of(request)
    store = request.app.state.store
    db = store.db
    scope = ResourceScope(who.organization_id, portfolio_id)
    row = await db.portfolios.find_one({"portfolio_id": portfolio_id, "organization_id": who.organization_id})
    if not row or not who.allows("portfolios.read", scope):
        raise Problem("Portfolio was not found.", 404)
    if not who.allows("portfolios.assign_owner", scope):
        raise Problem("You do not have permission to assign portfolio owners.", 403)
    result = await service.grant_access(
        db, who, store.organization, email=body.email, name=body.name, role_id=p.PORTFOLIO_OWNER,
        scope_type=p.PORTFOLIO, scope_id=portfolio_id, request_id=rid(request),
    )
    account = await db.accounts.find_one({"_id": service.normalize_email(body.email)}, {"account_id": 1})
    if account and not row.get("owner_account_id"):
        await db.portfolios.update_one(
            {"portfolio_id": portfolio_id, "owner_account_id": None},
            {"$set": {"owner_account_id": account["account_id"], "updated_at": now()}},
        )
    return result
