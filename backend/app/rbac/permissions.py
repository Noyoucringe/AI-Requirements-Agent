"""The permission registry, role definitions and delegation rules.

This module is pure data and pure functions: no database, no request. Everything that decides
who may do what is derived from the tables here, so the permission matrix in
``docs/ROLE_PERMISSION_MATRIX.md`` is generated from the same source the server enforces.

Authorization is fail-closed. A permission or role that is not in these tables does not exist,
so an unknown identifier grants nothing.
"""

from dataclasses import dataclass

ORGANIZATION = "organization"
PORTFOLIO = "portfolio"
PROJECT = "project"
SCOPE_TYPES = (ORGANIZATION, PORTFOLIO, PROJECT)

# Role identifiers (stable; stored in memberships).
SUPER_USER = "organization_super_user"
ORG_USER = "organization_user"
QCOE_LEADER = "qcoe_leader"
PORTFOLIO_OWNER = "portfolio_owner"
BUSINESS_ANALYST = "business_analyst"
QUALITY_ENGINEER = "quality_engineer"
#: Retired role. The identifier survives only so that stored memberships can be found and converted.
RETIRED_QE_LEAD = "qe_lead"
REVIEWER = "reviewer"
PROJECT_MEMBER = "project_member"

PROJECT_ROLES = (BUSINESS_ANALYST, QUALITY_ENGINEER, REVIEWER, PROJECT_MEMBER)

# Permission groups. Each permission is declared once with a one-line meaning.
_GROUPS = {
    "Organization": {
        "organization.read": "View the organization and its structure.",
        "organization.manage_structure": "Manage clients, business units and the organization hierarchy.",
        "organization_users.read": "View organization users and their access.",
        "organization_users.create": "Create organization users.",
        "organization_users.update_permissions": "Change organization users' permissions.",
        "organization_users.revoke": "Revoke organization users' access or deactivate accounts.",
        "organization_users.restore": "Restore revoked organization users.",
        "organization_users.remove_access": "Remove organization users' access.",
    },
    "Portfolio": {
        "portfolios.read": "View portfolios.",
        "portfolios.create": "Create portfolios.",
        "portfolios.update": "Edit portfolio details and status.",
        "portfolios.assign_owner": "Assign portfolio owners.",
        "portfolio_users.read": "View portfolio users (portfolio owners, QCoE leaders).",
        "portfolio_users.create": "Create portfolio users.",
        "portfolio_users.update_permissions": "Change portfolio users' permissions.",
        "portfolio_users.revoke": "Revoke portfolio users' access.",
        "portfolio_users.restore": "Restore revoked portfolio users.",
        "portfolio_users.remove_access": "Remove portfolio users' access.",
    },
    "Project": {
        "projects.read": "View project metadata, features and releases.",
        "projects.create": "Create projects.",
        "projects.update": "Edit project, feature and release metadata.",
        "projects.activate": "Confirm project setup and activate or archive a project.",
        "projects.assign_users": "Open the project's user assignment workflow.",
        "projects.delete": "Permanently delete a project, feature or release and its work.",
        "project_users.read": "View project users.",
        "project_users.create": "Create project users.",
        "project_users.update_permissions": "Change project users' permissions.",
        "project_users.revoke": "Revoke project users' access.",
        "project_users.restore": "Restore revoked project users.",
        "project_users.remove_access": "Remove project users' access.",
    },
    "Requirement intelligence": {
        "discovery.read": "View discovery sessions, sources and candidate requirements.",
        "discovery.create": "Add source material to a discovery session.",
        "discovery.generate": "Run AI extraction (uses the shared model budget).",
        "discovery.promote": "Promote reviewed candidates to the Requirements Register.",
        "requirements.read": "View requirements, evidence, evaluations and history.",
        "requirements.create": "Create requirements manually.",
        "requirements.edit": "Edit requirement content and clarifications.",
        "requirements.import": "Import requirements.",
        "requirements.export": "Export requirements.",
        "requirements.submit_review": "Submit requirements for review.",
        "requirements.review": "Review assigned requirements and add review comments.",
        "requirements.approve": "Approve any requirement in scope (direct authority).",
        "requirements.reject": "Reject any requirement in scope (direct authority).",
        "requirements.request_changes": "Request changes on any requirement in scope (direct authority).",
        "requirements.rewrite": "Request an AI rewrite proposal (uses the shared model budget).",
        "requirements.reevaluate": "Re-run AI evaluation (uses the shared model budget).",
        "requirements.delete": "Permanently delete requirements and analyses.",
    },
    "Quality engineering": {
        "test_scenarios.read": "View test scenarios.",
        "test_scenarios.generate": "Generate test scenarios.",
        "test_scenarios.edit": "Edit test scenarios.",
        "test_scenarios.review": "Review test scenarios.",
        "test_scenarios.approve": "Approve test scenarios.",
        "test_cases.read": "View test cases.",
        "test_cases.generate": "Generate test cases.",
        "test_cases.edit": "Edit test cases.",
        "test_cases.review": "Review test cases.",
        "test_cases.approve": "Approve test cases.",
        "coverage.read": "View coverage intelligence.",
        "coverage.evaluate": "Evaluate coverage.",
        "traceability.read": "View traceability links.",
        "traceability.confirm": "Confirm traceability links.",
        "quality.read": "View the project quality snapshot.",
        "project_ask.use": "Ask questions of the project.",
        "reports.read": "View reports.",
        "reports.export": "Export reports.",
    },
    "Functional testing": {
        "functional_tests.read": "View functional test runs, their results and evidence.",
        "functional_tests.run": "Start functional test runs against an isolated test environment.",
        "functional_tests.review": "Record a review of a finished functional test result.",
        "functional_tests.report": "View functional test quality reports: outcomes, without evidence.",
        "functional_tests.run_all": "Run every functional test scenario in one action and read its session report.",
        "functional_tests.publish": "Publish an approved defect to the issue tracker.",
        "testing_environments.read": "View the authorized testing environments of a project, without credentials.",
        "testing_environments.manage": "Create, change and archive testing environments.",
        "testing_environments.validate": "Check an environment's address, resolution and credential reference without browsing.",
        "testing_environments.authorize": "Authorize or withdraw a testing environment for automated testing.",
    },
    "Governance": {
        "actions.read": "View assigned actions and approvals.",
        "actions.assign": "Assign review and approval actions.",
        "actions.review": "Comment on assigned actions.",
        "actions.approve": "Decide assigned actions (approve, reject, request changes).",
        "integrations.read": "View enterprise integrations.",
        "integrations.manage": "Configure enterprise integrations.",
        "audit.read": "View audit events in scope.",
        "settings.manage": "Change shared provider settings and spending limits.",
    },
}

PERMISSIONS = {p: text for group in _GROUPS.values() for p, text in group.items()}
PERMISSION_GROUPS = {name: tuple(group) for name, group in _GROUPS.items()}
ALL_PERMISSIONS = frozenset(PERMISSIONS)

ADMIN_PERMISSIONS = frozenset(
    p
    for p in PERMISSIONS
    if p.split(".")[0]
    in {"organization", "organization_users", "portfolios", "portfolio_users", "project_users"}
    or p
    in {
        "projects.read",
        "projects.create",
        "projects.update",
        "projects.activate",
        "projects.assign_users",
        "projects.delete",
        "integrations.read",
        "integrations.manage",
        "audit.read",
        "settings.manage",
        # One action that runs every scenario: held through the Super User role only, never granted.
        "functional_tests.run_all",
        # Pointing a browser at a client application is an administrative decision.
        "testing_environments.manage",
        "testing_environments.validate",
        "testing_environments.authorize",
        "functional_tests.publish",
    }
)
# Everything else is working content. These are the only permissions that may be granted
# explicitly to a membership beyond its role preset; administrative authority comes from roles.
CONTENT_PERMISSIONS = ALL_PERMISSIONS - ADMIN_PERMISSIONS

# Project-administration permissions that the legacy-owner migration may store as explicit
# grants on a project membership, preserving what a project owner could already do. The API
# never accepts them as explicit grants.
EXPLICIT_PROJECT_ADMIN = frozenset({"projects.update", "projects.delete"})


def _pick(*names):
    unknown = set(names) - ALL_PERMISSIONS
    if unknown:  # a typo in this file must fail at import, never silently grant nothing
        raise RuntimeError(f"Unknown permissions in role table: {sorted(unknown)}")
    return frozenset(names)


_READ_ONLY_WORK = _pick(
    "projects.read",
    "discovery.read",
    "requirements.read",
    "test_scenarios.read",
    "test_cases.read",
    "coverage.read",
    "traceability.read",
    "quality.read",
    "reports.read",
    "actions.read",
)

_PROJECT_USERS_ADMIN = _pick(
    "project_users.read",
    "project_users.create",
    "project_users.update_permissions",
    "project_users.revoke",
    "project_users.restore",
    "project_users.remove_access",
)
_PORTFOLIO_USERS_ADMIN = _pick(
    "portfolio_users.read",
    "portfolio_users.create",
    "portfolio_users.update_permissions",
    "portfolio_users.revoke",
    "portfolio_users.restore",
    "portfolio_users.remove_access",
)
_ORG_USERS_ADMIN = _pick(
    "organization_users.read",
    "organization_users.create",
    "organization_users.update_permissions",
    "organization_users.revoke",
    "organization_users.restore",
    "organization_users.remove_access",
)


@dataclass(frozen=True)
class Role:
    role_id: str
    label: str
    description: str
    # The scope types the role may be held at, with the preset granted at each.
    presets: dict
    # The family decides which *_users.* permissions administer a holder of this role.
    family: str
    protected: bool = False
    # Roles this role may assign, and the explicit content permissions it may delegate. None
    # means "no delegation": the role administers nobody.
    assignable: frozenset = frozenset()
    delegable: frozenset = frozenset()

    @property
    def scope_types(self):
        return tuple(self.presets)


ROLES = {}


def _define(role):
    ROLES[role.role_id] = role
    return role


_BA = _pick(
    "projects.read",
    "discovery.read",
    "discovery.create",
    "discovery.generate",
    "discovery.promote",
    "requirements.read",
    "requirements.create",
    "requirements.edit",
    "requirements.import",
    "requirements.export",
    "requirements.submit_review",
    "requirements.rewrite",
    "requirements.reevaluate",
    "test_scenarios.read",
    "test_cases.read",
    "coverage.read",
    "traceability.read",
    "quality.read",
    "project_ask.use",
    "reports.read",
    "actions.read",
)
_QE = _pick(
    "projects.read",
    "requirements.read",
    "test_scenarios.read",
    "test_scenarios.generate",
    "test_scenarios.edit",
    "test_cases.read",
    "test_cases.generate",
    "test_cases.edit",
    # Runs use a throwaway copy of the application, never the project's own records.
    "functional_tests.read",
    "functional_tests.run",
    "testing_environments.read",
    "coverage.read",
    "coverage.evaluate",
    "traceability.read",
    "quality.read",
    "project_ask.use",
    "reports.read",
    "actions.read",
)
#: What the retired QE Lead role added to Quality Engineer. It is no longer a role preset; the
#: permissions stay grantable one by one so that an existing QE Lead membership can be converted
#: to Quality Engineer with exactly this authority (see migration.convert_qe_lead).
QE_LEAD_AUTHORITY = (
    "test_scenarios.review", "test_cases.review", "traceability.confirm", "reports.export", "actions.review"
)
_QE_LEAD_EXTRAS = _pick(*QE_LEAD_AUTHORITY)
_REVIEWER = _READ_ONLY_WORK | _pick(
    "requirements.review",
    "test_scenarios.review",
    "test_cases.review",
    "project_ask.use",
    "actions.review",
    "functional_tests.read",
    "functional_tests.review",
    "testing_environments.read",
    # Deciding an assigned action is never part of the Reviewer preset: it is granted explicitly
    # per membership (provisional policy: "Reviewers must receive explicit decision permissions").
)
_MEMBER = _READ_ONLY_WORK
_QCOE = _READ_ONLY_WORK | _pick(
    "functional_tests.report",
    "testing_environments.read",
    "requirements.review",
    "test_scenarios.review",
    "test_cases.review",
    "project_ask.use",
    "reports.export",
    "actions.review",
)
_PORTFOLIO_OWNER_PROJECT = _READ_ONLY_WORK | _pick(
    "requirements.review",
    "test_scenarios.review",
    "test_cases.review",
    "project_ask.use",
    "reports.export",
    "actions.assign",
    "actions.review",
    "actions.approve",
    "projects.update",
    "projects.activate",
    "projects.assign_users",
    "audit.read",
) | _PROJECT_USERS_ADMIN

_PRESET_UNION = _BA | _QE | _QE_LEAD_EXTRAS | _REVIEWER | _MEMBER | _QCOE | _pick("actions.assign", "actions.approve")

_define(
    Role(
        SUPER_USER,
        "Organization Super User",
        "Full authority across the organization: administers people, structure and access, and can "
        "also do everything every other role can do, in every portfolio and project.",
        # Every registered permission, administrative and working. Other roles are unchanged.
        {ORGANIZATION: ALL_PERMISSIONS},
        "organization_users",
        protected=True,
        assignable=frozenset({ORG_USER, PORTFOLIO_OWNER, QCOE_LEADER, *PROJECT_ROLES}),
        delegable=CONTENT_PERMISSIONS,
    )
)
_define(
    Role(
        ORG_USER,
        "Organization User",
        "Administers the portfolios and projects assigned to them. Cannot create, change or "
        "remove other organization users.",
        {
            ORGANIZATION: _pick("organization.read", "organization_users.read", "integrations.read"),
            PORTFOLIO: _PORTFOLIO_USERS_ADMIN
            | _PROJECT_USERS_ADMIN
            | _pick(
                "portfolios.read",
                "portfolios.update",
                "projects.read",
                "projects.create",
                "projects.update",
                "projects.activate",
                "projects.assign_users",
                "actions.read",
                "actions.assign",
                "integrations.read",
                "audit.read",
            ),
            PROJECT: _PROJECT_USERS_ADMIN
            | _pick(
                "projects.read",
                "projects.update",
                "projects.activate",
                "projects.assign_users",
                "actions.read",
                "actions.assign",
                "audit.read",
            ),
        },
        "organization_users",
        protected=True,
        assignable=frozenset({PORTFOLIO_OWNER, QCOE_LEADER, *PROJECT_ROLES}),
        delegable=CONTENT_PERMISSIONS,
    )
)
_define(
    Role(
        PORTFOLIO_OWNER,
        "Portfolio Owner",
        "Manages an assigned portfolio, its users and project access; takes part in governed "
        "reviews of its projects.",
        {
            PORTFOLIO: _PORTFOLIO_USERS_ADMIN
            | _PROJECT_USERS_ADMIN
            | _PORTFOLIO_OWNER_PROJECT
            | _pick("portfolios.read", "portfolios.update", "projects.create"),
        },
        "portfolio_users",
        assignable=frozenset({QCOE_LEADER, *PROJECT_ROLES}),
        delegable=_PRESET_UNION & CONTENT_PERMISSIONS,
    )
)
_define(
    Role(
        QCOE_LEADER,
        "QCoE Leader / Client / Stakeholder",
        "Views and reviews explicitly assigned projects. Never administers users, and holds no "
        "creation, editing, generation or approval right unless it is granted.",
        {PROJECT: _QCOE},
        "portfolio_users",
    )
)
_define(
    Role(
        BUSINESS_ANALYST,
        "Business Analyst",
        "Discovery, requirement authoring, clarifications and submission for review.",
        {PROJECT: _BA},
        "project_users",
    )
)
_define(
    Role(
        QUALITY_ENGINEER,
        "Quality Engineer",
        "Reads requirements; generates and maintains test scenarios and cases; inspects "
        "coverage and traceability.",
        {PROJECT: _QE},
        "project_users",
    )
)
_define(
    Role(
        REVIEWER,
        "Reviewer",
        "Reviews and decides assigned requirement and test-design work; cannot edit.",
        {PROJECT: _REVIEWER},
        "project_users",
    )
)
_define(
    Role(
        PROJECT_MEMBER,
        "Project Member",
        "Read-only project access unless more is granted.",
        {PROJECT: _MEMBER},
        "project_users",
    )
)

FAMILY_PERMISSION_PREFIX = {
    "organization_users": "organization_users",
    "portfolio_users": "portfolio_users",
    "project_users": "project_users",
}

# Navigation personas (the "workspace" a person works in). Used for defaults only; the
# permissions behind a persona always come from memberships.
PERSONA = {
    SUPER_USER: "organization_admin",
    ORG_USER: "organization_admin",
    PORTFOLIO_OWNER: "portfolio_owner",
    QCOE_LEADER: "qcoe_leader",
    **dict.fromkeys(PROJECT_ROLES, "project_user"),
}
#: The eight supported roles, in the order their workspaces are offered.
WORKSPACE_ORDER = (
    SUPER_USER,
    ORG_USER,
    PORTFOLIO_OWNER,
    QCOE_LEADER,
    BUSINESS_ANALYST,
    QUALITY_ENGINEER,
    REVIEWER,
    PROJECT_MEMBER,
)
PERSONA_ORDER = ("organization_admin", "portfolio_owner", "qcoe_leader", "project_user")


def role(role_id):
    """The role definition, or None for an unknown identifier. Unknown roles grant nothing."""
    return ROLES.get(role_id) if isinstance(role_id, str) else None


def preset(role_id, scope_type):
    definition = role(role_id)
    if definition is None:
        return frozenset()
    return definition.presets.get(scope_type, frozenset())


def effective(role_id, scope_type, granted=(), restricted=()):
    """Role preset plus explicit grants minus restrictions, limited to registered permissions.

    Explicit grants outside the registry, or administrative permissions that a role does not
    already carry, are ignored: administrative authority comes from a role, never from a list.
    """
    base = preset(role_id, scope_type)
    if not base and role(role_id) is None:
        return frozenset()
    allowed = CONTENT_PERMISSIONS | (EXPLICIT_PROJECT_ADMIN if scope_type == PROJECT else frozenset())
    extra = frozenset(x for x in granted if x in allowed)
    return (base | extra) - frozenset(restricted)


def family_permission(role_id, operation):
    """The administration permission needed to ``read|create|update_permissions|revoke|restore|
    remove_access`` a membership of this role, e.g. ``project_users.revoke``."""
    definition = role(role_id)
    if definition is None:
        return None
    return f"{definition.family}.{operation}"
