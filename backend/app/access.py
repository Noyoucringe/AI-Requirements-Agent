"""Request-level authorization: the caller's principal and reusable FastAPI guards.

The authentication middleware resolves the signed-in account into a
:class:`~backend.app.rbac.Principal` from its stored, active memberships and stores it on the
request. Routes never read roles from the session, the token or the request body: they declare
what they need with :class:`Authorize` or :class:`ProjectAccess`, and a request with no
principal is refused. There is no "no caller means administrator" path.

Not-found versus forbidden: a project the caller cannot read is reported as *not found*, whatever
else is true, so identifiers cannot be probed. A project they can read but lack a permission on
is *forbidden*.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Query, Request

from .models import Problem
from .rbac import Principal, ResourceScope
from .rbac import permissions as p

NOT_FOUND = "Project was not found."
FORBIDDEN = "You do not have permission to do this."


def principal_of(request):
    """The caller's principal. Missing or inactive means unauthenticated: always refused."""
    found = getattr(request.state, "principal", None)
    if not isinstance(found, Principal) or not found.active:
        raise Problem("Sign in to continue.", 401)
    return found


class Authorize:
    """A route guard. With a permission, it must hold at the organization; with none, the caller
    only has to be signed in. Instances carry ``guarded`` so a test can prove every route has one."""

    guarded = True

    def __init__(self, permission=None, *, member=False):
        if permission is not None and permission not in p.ALL_PERMISSIONS:
            raise RuntimeError(f"Unknown permission {permission!r}")
        self.permission = permission
        # member=True: any active membership suffices (the caller is not merely signed in).
        self.member = member

    async def __call__(self, request: Request):
        who = principal_of(request)
        if self.member and not who.grants:
            raise Problem(FORBIDDEN, 403)
        if self.permission and not who.allows(self.permission, ResourceScope(who.organization_id)):
            raise Problem(FORBIDDEN, 403)
        return who


@dataclass
class ProjectContext:
    principal: Principal
    project: dict
    scope: ResourceScope


async def authorize_project(db, who, project_id, permission):
    """The project and its scope when ``who`` holds ``permission`` there; otherwise 404 or 403."""
    project = None
    if isinstance(project_id, str) and project_id:
        project = await db.projects.find_one(
            {"project_id": project_id, "organization_id": who.organization_id}, {"_id": 0}
        )
    if project is None:
        raise Problem(NOT_FOUND, 404)
    scope = ResourceScope(who.organization_id, project.get("portfolio_id"), project["project_id"])
    if not who.allows("projects.read", scope):
        raise Problem(NOT_FOUND, 404)
    if permission != "projects.read" and not who.allows(permission, scope):
        raise Problem(FORBIDDEN, 403)
    return project, scope


class ProjectAccess:
    """A route guard for ``?project_id=``: the caller must hold ``permission`` on that project."""

    guarded = True

    def __init__(self, permission):
        if permission not in p.ALL_PERMISSIONS:
            raise RuntimeError(f"Unknown permission {permission!r}")
        self.permission = permission

    async def __call__(
        self, request: Request, project_id: Annotated[str, Query(min_length=1, max_length=80)]
    ) -> ProjectContext:
        who = principal_of(request)
        project, scope = await authorize_project(
            request.app.state.store.db, who, project_id, self.permission
        )
        return ProjectContext(who, project, scope)


def project_filter(who, permission="projects.read"):
    """A ``projects`` collection filter for the projects where ``permission`` holds."""
    return who.project_query(permission, who.organization_id)


async def visible_project_ids(db, who, permission="projects.read"):
    """Identifiers of the projects where ``permission`` holds, or None when it holds everywhere."""
    reach = who.reach(permission, who.organization_id)
    if reach.everything:
        return None
    rows = await db.projects.find(who.project_query(permission, who.organization_id), {"project_id": 1}).to_list()
    return [row["project_id"] for row in rows]


def restrict_projects(query, ids):
    """Add a project restriction to a query unless the caller may use every project."""
    if ids is None:
        return query
    existing = query.get("project_id")
    if isinstance(existing, str):
        return query if existing in ids else {**query, "project_id": "\x00none"}
    return {**query, "project_id": {"$in": ids}}
