"""The authenticated caller and what they may do, resolved from stored memberships.

A :class:`Principal` is built fresh for every request from the account and its *active*
memberships, so revoking access takes effect on the next request even for a session that was
issued before the revocation. Nothing is read from the session, the token or the frontend.

Authorization = identity + active account + active membership + role + effective permission +
resource scope. A permission held at one resource scope is never combined with another's:
only memberships at the resource itself or at one of its ancestors apply.
"""

from dataclasses import dataclass, field

from . import permissions as p

ACTIVE = "active"

LOCAL_OPERATOR = "local_operator"
SYSTEM = "system"
ACCOUNT = "account"


@dataclass(frozen=True)
class Grant:
    """One active membership, reduced to what authorization needs."""

    membership_id: str
    role_id: str
    scope_type: str
    scope_id: str
    organization_id: str
    permissions: frozenset


@dataclass(frozen=True)
class ResourceScope:
    """Where a resource sits: its organization and, where they exist, portfolio and project."""

    organization_id: str
    portfolio_id: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class Reach:
    """Which resources a permission covers, for building list queries."""

    everything: bool = False
    portfolios: frozenset = frozenset()
    projects: frozenset = frozenset()


NOTHING = "\x00none"


@dataclass(frozen=True)
class Principal:
    account_id: str | None
    email: str | None
    name: str
    organization_id: str
    status: str = ACTIVE
    grants: tuple = ()
    kind: str = ACCOUNT
    # Why a trusted non-account principal exists, for the audit trail ("test", "job:analysis").
    purpose: str = ""
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    # --- construction ---------------------------------------------------------------------

    @classmethod
    def local_operator(cls, organization_id):
        """The explicit context used when ``AUTH_REQUIRED=false`` (single-user local mode).

        It is created by the server, never inferred from a missing caller, and it is visible in
        the audit trail as a local operator.
        """
        grant = Grant("LOCAL", p.SUPER_USER, p.ORGANIZATION, organization_id, organization_id, p.ALL_PERMISSIONS)
        return cls("LOCAL-OPERATOR", None, "Local operator", organization_id, ACTIVE, (grant,), LOCAL_OPERATOR)

    @classmethod
    def system(cls, organization_id, purpose, actor_account_id=None, project_id=None, portfolio_id=None, allow=()):
        """A trusted background context limited to one project and an explicit permission list."""
        allowed = frozenset(allow) & p.ALL_PERMISSIONS
        grant = Grant(
            f"SYSTEM:{purpose}", p.SUPER_USER, p.PROJECT, project_id or NOTHING, organization_id, allowed
        )
        return cls(
            actor_account_id,
            None,
            f"System ({purpose})",
            organization_id,
            ACTIVE,
            (grant,) if project_id else (),
            SYSTEM,
            purpose,
            {"portfolio_id": portfolio_id},
        )

    # --- evaluation -----------------------------------------------------------------------

    @property
    def trusted(self):
        return self.kind != ACCOUNT

    @property
    def active(self):
        return self.status == ACTIVE

    @property
    def pending(self):
        """Signed in with an active account but holding no active membership at all."""
        return self.active and not self.grants

    def _applies(self, grant, scope):
        if grant.organization_id != scope.organization_id:
            return False
        if grant.scope_type == p.ORGANIZATION:
            return grant.scope_id == scope.organization_id
        if grant.scope_type == p.PORTFOLIO:
            return scope.portfolio_id is not None and grant.scope_id == scope.portfolio_id
        return scope.project_id is not None and grant.scope_id == scope.project_id

    def grants_at(self, scope):
        if not self.active:
            return ()
        return tuple(g for g in self.grants if self._applies(g, scope))

    def permissions_at(self, scope):
        """Permissions that apply at exactly this resource (itself and its ancestors)."""
        found = frozenset()
        for grant in self.grants_at(scope):
            found |= grant.permissions
        return found

    def allows(self, permission, scope):
        if permission not in p.ALL_PERMISSIONS:
            return False
        return permission in self.permissions_at(scope)

    def reach(self, permission, organization_id):
        """Where ``permission`` applies, as organization-wide, portfolio ids and project ids."""
        if permission not in p.ALL_PERMISSIONS or not self.active:
            return Reach()
        portfolios, projects = set(), set()
        for grant in self.grants:
            if grant.organization_id != organization_id or permission not in grant.permissions:
                continue
            if grant.scope_type == p.ORGANIZATION:
                if grant.scope_id == organization_id:
                    return Reach(everything=True)
            elif grant.scope_type == p.PORTFOLIO:
                portfolios.add(grant.scope_id)
            else:
                projects.add(grant.scope_id)
        return Reach(False, frozenset(portfolios), frozenset(projects))

    def project_query(self, permission, organization_id):
        """A MongoDB filter over ``projects`` limited to projects where ``permission`` holds."""
        reach = self.reach(permission, organization_id)
        if reach.everything:
            return {"organization_id": organization_id}
        clauses = []
        if reach.projects:
            clauses.append({"project_id": {"$in": sorted(reach.projects)}})
        if reach.portfolios:
            clauses.append({"portfolio_id": {"$in": sorted(reach.portfolios)}})
        if not clauses:
            return {"organization_id": organization_id, "project_id": NOTHING}
        return {"organization_id": organization_id, "$or": clauses}

    # --- presentation ---------------------------------------------------------------------

    def role_ids(self):
        return sorted({g.role_id for g in self.grants})

    def workspaces(self):
        """One entry per role held, in the fixed order of the eight supported roles."""
        held = {g.role_id for g in self.grants}
        return [
            {"role_id": r, "label": p.ROLES[r].label}
            for r in p.WORKSPACE_ORDER
            if r in held
        ]

    def personas(self):
        found = {p.PERSONA[g.role_id] for g in self.grants if g.role_id in p.PERSONA}
        return [x for x in p.PERSONA_ORDER if x in found]


def exclusive(grants, primary_role=None):
    """Reduce an account's grants to the one role it may operate under, and say whether they conflict.

    An account holds exactly one approved role (it may hold it at several scopes). The stored
    ``primary_role`` decides when it is set. Without one, an Organization Super User operates only
    as that, so a leftover operational membership never lets an administrator act as a Business
    Analyst. Any other account holding several roles is inconsistent and fails closed: it gets no
    grants at all until an administrator resolves it.
    """
    roles = {g.role_id for g in grants}
    if primary_role and primary_role in p.ROLES:
        kept = tuple(g for g in grants if g.role_id == primary_role)
        return kept, bool(roles - {primary_role}) and not kept
    if p.SUPER_USER in roles:
        return tuple(g for g in grants if g.role_id == p.SUPER_USER), False
    if len(roles) > 1:
        return (), True
    return tuple(grants), False


async def resolve(db, account, organization_id):
    """Build the principal for an authenticated account from its active memberships."""
    status = account.get("status") or ACTIVE
    grants = []
    # An assignment that has begun but not finished grants nothing: access appears only once
    # every record it needs exists and the activation is finalized.
    if status == ACTIVE and account.get("account_id") and not account.get("activation"):
        async for row in db.memberships.find(
            {
                "account_id": account["account_id"],
                "organization_id": organization_id,
                "status": ACTIVE,
                "current": True,
            }
        ):
            role = p.role(row.get("role_id"))
            scope_type = row.get("scope_type")
            if role is None or scope_type not in role.scope_types or not row.get("scope_id"):
                # An unknown role or a role held at a scope it does not support grants nothing.
                continue
            grants.append(
                Grant(
                    row["membership_id"],
                    row["role_id"],
                    scope_type,
                    row["scope_id"],
                    row["organization_id"],
                    p.effective(
                        row["role_id"],
                        scope_type,
                        row.get("permissions") or (),
                        row.get("restricted_permissions") or (),
                    ),
                )
            )
    kept, conflicting = exclusive(grants, account.get("primary_role"))
    return Principal(
        account.get("account_id"),
        account["_id"],
        account.get("name") or account["_id"].split("@")[0],
        organization_id,
        status,
        kept,
        extra={"inconsistent": conflicting, "dominated": len(grants) - len(kept)},
    )
