"""Administrator notifications: read the caller's own, mark them read. Nothing here approves anything."""

from fastapi import APIRouter, Depends, Query, Request

from .. import notifications
from ..access import Authorize, principal_of
from ..models import Problem

router = APIRouter(prefix="/api/notifications")


@router.get("", dependencies=[Depends(Authorize("organization_users.create"))])
async def listing(request: Request, limit: int = Query(30, ge=1, le=100)):
    who = principal_of(request)
    return await notifications.listing(request.app.state.store.db, who, limit)


@router.post("/read-all", dependencies=[Depends(Authorize("organization_users.create"))])
async def read_all(request: Request):
    who = principal_of(request)
    return {"read": await notifications.mark_all_read(request.app.state.store.db, who)}


@router.post("/{notification_id}/read", dependencies=[Depends(Authorize("organization_users.create"))])
async def read(notification_id: str, request: Request):
    who = principal_of(request)
    if not await notifications.mark_read(request.app.state.store.db, who, notification_id[:80]):
        raise Problem("That notification was not found or is already read.", 404)
    return {"read": True}
