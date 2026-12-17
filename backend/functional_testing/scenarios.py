"""The scenarios a run may execute, what each one is expected to show, and the second opinion taken
from the database.

A scenario is fixed code: a browser script that reports named steps, and checks made afterwards
directly against the test database, so a screen that merely looks right is not enough. Every
acceptance criterion names the steps and checks that verify it; nothing is claimed that no step or
check looks at. The planner may only choose among these; it never supplies code, selectors or
addresses.
"""

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from ..app.config import ROOT
from ..app.rbac import permissions as p

COLLEAGUE, BYSTANDER = "colleague@example.test", "third@example.test"
SUPER_USER_EMAIL = "su@example.test"
PROJECTS = ("Library Catalogue", "Member Loans")
PRIMARY_PROJECT = PROJECTS[0]
HARNESS = "frontend/tests/functional/harness.mjs"  # shared by every browser script

# Database check names. Criteria refer to these, so they are declared once.
ACTIVE_WITH_ROLE = "colleague account is active with the assigned primary role"
ONE_MEMBERSHIP = "colleague holds exactly one membership: Business Analyst on Library Catalogue"
BYSTANDER_HOLDS_NOTHING = "an unassigned second registrant still holds nothing"
SUPER_USER_UNCHANGED = "the Super User still holds only that role"
NOTIFICATION_COMPLETED = "the new-user notification exists once and is completed"
ASSIGNED_ONCE = "the role was assigned exactly once"
NO_MODEL_CALL = "no model was called"
AUDITED = {
    action: f"audit trail records {action}"
    for action in ("account.register", "account.pending_role", "access.assign_role", "account.activated")
}


def check(name, passed, detail=""):
    return {"check": name, "passed": bool(passed), "detail": str(detail)[:500]}


CRITICAL, HIGH, MEDIUM, LOW = "critical", "high", "medium", "low"
SEVERITIES = (CRITICAL, HIGH, MEDIUM, LOW)  # worst first
# How bad it is when an acceptance criterion fails. One that is not listed is HIGH: a core function or
# a stored record is wrong.
SEVERITY = {
    # Access control, separation of duties and isolation between people and projects.
    **dict.fromkeys(("ONB-AC1", "ONB-AC2", "ONB-AC3", "ONB-AC5", "ONB-AC7", "PFL-AC4", "PFL-AC5",
                     "DEC-AC1", "TDS-AC2", *(f"ROL-AC{number}" for number in range(1, 11))), CRITICAL),
    # Supporting behaviour: notifications, explanations, figures and cost.
    **dict.fromkeys(("ONB-AC4", "ONB-AC6", "ONB-AC9", "ONB-AC11", "PFL-AC6", "DEC-AC2", "DEC-AC5",
                     "TDS-AC4", "TDS-AC5", "ROL-AC11"), MEDIUM),
    # Presentation and layout.
    **dict.fromkeys(("ONB-AC8", "ONB-AC10"), LOW),
}


def verify_onboarding(db, final):
    """What must be true in the database after the colleague has been onboarded."""
    checks = []
    person = db.accounts.find_one({"_id": COLLEAGUE}) or {}
    checks.append(check(ACTIVE_WITH_ROLE,
                        person.get("status") == "active" and person.get("primary_role") == p.BUSINESS_ANALYST,
                        f"status={person.get('status')} primary_role={person.get('primary_role')}"))
    project = db.projects.find_one({"name": "Library Catalogue"}) or {}
    held = list(db.memberships.find({"account_id": person.get("account_id"), "current": True}))
    checks.append(check(ONE_MEMBERSHIP,
                        [(m["role_id"], m["scope_type"], m["scope_id"]) for m in held]
                        == [(p.BUSINESS_ANALYST, p.PROJECT, project.get("project_id"))],
                        [(m["role_id"], m["scope_type"]) for m in held]))
    bystander = db.accounts.find_one({"_id": BYSTANDER}) or {}
    checks.append(check(BYSTANDER_HOLDS_NOTHING,
                        bystander.get("account_id") and not bystander.get("primary_role")
                        and not db.memberships.count_documents({"account_id": bystander.get("account_id")}),
                        f"primary_role={bystander.get('primary_role')}"))
    super_user = db.accounts.find_one({"_id": "su@example.test"}) or {}
    roles = [m["role_id"] for m in db.memberships.find({"account_id": super_user.get("account_id"), "current": True})]
    checks.append(check(SUPER_USER_UNCHANGED, roles == [p.SUPER_USER], roles))
    open_items = db.notifications.count_documents({"target_account_id": person.get("account_id"), "action_required": True})
    total = db.notifications.count_documents({"target_account_id": person.get("account_id")})
    checks.append(check(NOTIFICATION_COMPLETED, total == 1 and open_items == 0,
                        f"notifications={total} still_open={open_items}"))
    actions = [row["action"] for row in db.audit_logs.find({}, {"action": 1})]
    for action, name in AUDITED.items():
        checks.append(check(name, action in actions))
    checks.append(check(ASSIGNED_ONCE, actions.count("access.assign_role") == 1,
                        actions.count("access.assign_role")))
    calls = final.get("inference_requests")
    checks.append(check(NO_MODEL_CALL, calls == 0 and db.llm_requests.count_documents({}) == 0,
                        f"mock_requests={calls} recorded={db.llm_requests.count_documents({})}"))
    return checks


@dataclass(frozen=True)
class Person:
    """An account a scenario starts with. It holds one role: at organization portfolio or project level."""

    key: str
    role: str
    scope_type: str = p.PROJECT
    extra: tuple = ()  # permissions granted on top of the role's preset

    @property
    def email(self):
        return f"{self.key}@example.test"

    @property
    def name(self):
        return self.key.replace("_", " ").title()


@dataclass(frozen=True)
class Requirement:
    """A requirement a scenario starts with, produced by the analysis pipeline with mock inference."""

    title: str
    status: str = "pending"


@dataclass(frozen=True)
class Step:
    step_id: str
    title: str
    actor: str


@dataclass(frozen=True)
class Criterion:
    criterion_id: str
    text: str
    steps: tuple = ()
    checks: tuple = ()

    @property
    def severity(self):
        return SEVERITY.get(self.criterion_id, HIGH)


@dataclass(frozen=True)
class Refusal:
    """A request the scenario makes, or provokes, that the application is required to refuse."""

    step: str  # a step_id, or "*"
    method: str
    path: str  # a regular expression for the whole path
    statuses: tuple[int, ...]
    reason: str
    # False where the same request is also legitimately made and answered in that step, so a success
    # says nothing: the refusal is expected, not demanded.
    required: bool = True


def _probe_refusals():
    """The role scenario's probes: refused where the role may not, stopped by a guard where it may."""
    probes = {
        "create_portfolio": ("POST", "/api/organization/portfolios"),
        "change_ai_settings": ("PUT", "/api/settings"),
        "list_pending_users": ("GET", "/api/access/pending"),
        "edit_requirement": ("POST", "/api/requirements/[^/]+/revision"),
        "approve_requirement": ("POST", "/api/requirements/[^/]+/decision"),
        "write_test_scenario": ("POST", "/api/test-design/scenarios"),
        "read_requirements": ("GET", "/api/requirements"),
    }
    reads = {"read_requirements", "read_other_project"}
    may = {  # the same table as frontend/tests/functional/roles.mjs
        "organization_super_user": set(probes) | reads,
        "organization_user": set(),
        "portfolio_owner": reads,
        "qcoe_leader": {"read_requirements"},
        "business_analyst": {"edit_requirement", "read_requirements"},
        "quality_engineer": {"write_test_scenario", "read_requirements"},
        "reviewer": {"read_requirements"},
        "project_member": {"read_requirements"},
    }
    found = []
    for role, allowed in may.items():
        step = f"{role}_access"
        for name, (method, path) in probes.items():
            if name == "read_requirements":
                # One path for both projects, and pages list requirements too: a success proves nothing.
                if "read_other_project" not in allowed:
                    found.append(Refusal(step, method, path, (403, 404), "This role may not read that project.",
                                         required=False))
            elif name in allowed:
                found.append(Refusal(step, method, path, (409, 422),
                                     "An allowed probe, stopped by validation or a stale guard.", required=False))
            else:
                found.append(Refusal(step, method, path, (403, 404), "This role may not do that."))
    return tuple(found)


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    title: str
    description: str
    expected_behaviour: str
    script: str  # relative to the repository root
    steps: tuple  # every one must be reported as passed, in this order
    criteria: tuple
    verify: Callable
    people: tuple = ()
    requirements: tuple = ()
    expected: tuple[Refusal, ...] = ()

    @property
    def step_ids(self):
        return tuple(step.step_id for step in self.steps)

    @property
    def version(self):
        """Changes whenever what a run would do or claim changes, so an old plan is not executed."""
        parts = [self.scenario_id, repr(self.steps), repr(self.criteria), repr(self.people), repr(self.requirements)]
        for name in (self.script, HARNESS):
            if (ROOT / name).is_file():
                parts.append((ROOT / name).read_text(encoding="utf-8"))
        return sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]

    def snapshot(self):
        """What a run was meant to do, kept with it so its report does not change with the code."""
        return {
            "scenario_id": self.scenario_id, "title": self.title, "expected_behaviour": self.expected_behaviour,
            "version": self.version,
            "steps": self.describe()["steps"],
            "criteria": [
                {"criterion_id": c.criterion_id, "text": c.text, "severity": c.severity, "steps": list(c.steps),
                 "checks": list(c.checks)}
                for c in self.criteria
            ],
        }

    def describe(self):
        return {
            "scenario_id": self.scenario_id,
            "title": self.title,
            "description": self.description,
            "expected_behaviour": self.expected_behaviour,
            "steps": [{"step_id": s.step_id, "title": s.title, "actor": s.actor} for s in self.steps],
            "criteria": [{"criterion_id": c.criterion_id, "text": c.text} for c in self.criteria],
        }


def unavailable(scenario):
    """Why this server cannot run the scenario now, or an empty string."""
    if not (ROOT / scenario.script).is_file():
        return "The scenario's browser script is missing on this server."
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        return "The web client is not built on this server."
    if not shutil.which("node"):
        return "Node.js is not installed on this server."
    return ""


def verdicts(scenario, steps, checks):
    """Each acceptance criterion as passed, failed or not verified, from what a run actually saw."""
    step_status = {s["step_id"]: s["status"] for s in steps}
    screenshots = {s["step_id"]: s.get("screenshots", []) for s in steps}
    check_passed = {c["check"]: c["passed"] for c in checks}
    out = []
    for criterion in scenario.criteria:
        if any(step_status.get(s) == "failed" for s in criterion.steps) or any(
            check_passed.get(c) is False for c in criterion.checks
        ):
            verdict = "failed"
        elif all(step_status.get(s) == "passed" for s in criterion.steps) and all(
            check_passed.get(c) is True for c in criterion.checks
        ):
            verdict = "passed"
        else:
            verdict = "not_verified"
        out.append(
            {
                "criterion_id": criterion.criterion_id,
                "text": criterion.text,
                "severity": criterion.severity,
                "verdict": verdict,
                "steps": list(criterion.steps),
                "checks": list(criterion.checks),
                "screenshots": [name for s in criterion.steps for name in screenshots.get(s, [])],
            }
        )
    return out


ONBOARDING = Scenario(
    expected=(
        *(Refusal("pending_account_has_no_access", "GET", f"/api/{route}", (401, 403, 404),
                  "A pending account may read nothing.")
          for route in ("settings", "workspace", "access/pending", "notifications", "access/audit")),
        Refusal("pending_account_has_no_access", "PUT", "/api/access/workspace", (404, 405),
                "Nobody may choose their own role."),
    ),
    scenario_id="onboarding",
    title="Multi-user onboarding",
    description="A new person signs in with a (synthetic) Google identity, waits without access, the "
    "Super User is notified and assigns a role and project, and the person's open browser enters "
    "that workspace.",
    expected_behaviour="Registration grants nothing by itself. Only an administrator's assignment gives "
    "access, to exactly one role and the chosen project, and the waiting person gets it without signing "
    "in again.",
    script="frontend/tests/functional/onboarding.mjs",
    steps=(
        Step("super_user_signs_in", "The Super User signs in", "super_user"),
        Step("visitor_sees_sign_in", "A second person sees only the sign-in screen", "colleague"),
        Step("colleague_registers", "The colleague registers and waits for a role", "colleague"),
        Step("pending_account_has_no_access", "The pending account can reach nothing", "colleague"),
        Step("super_user_is_notified", "The Super User is notified without reloading", "super_user"),
        Step("super_user_assigns_role", "The Super User assigns Business Analyst on one project", "super_user"),
        Step("colleague_enters_workspace", "The waiting browser opens the workspace by itself", "colleague"),
        Step("colleague_scope_is_limited", "The colleague holds one role on one project", "colleague"),
        Step("super_user_view_updates", "The Super User's view is brought up to date", "super_user"),
        Step("colleague_signs_in_again", "Signing in again goes straight to the workspace", "colleague"),
        Step("waiting_page_on_small_screens", "The waiting page fits phone and tablet widths", "third_person"),
    ),
    criteria=(
        Criterion("ONB-AC1", "A signed-out visitor sees only the sign-in screen and cannot read projects.",
                  steps=("visitor_sees_sign_in",)),
        Criterion("ONB-AC2", "A new Google identity is registered without any role and is told to wait for an "
                  "administrator.", steps=("colleague_registers",),
                  checks=(AUDITED["account.register"], AUDITED["account.pending_role"])),
        Criterion("ONB-AC3", "A pending account can read no project data, settings, notifications or audit "
                  "records, and has no way to choose a role.", steps=("pending_account_has_no_access",),
                  checks=(BYSTANDER_HOLDS_NOTHING,)),
        Criterion("ONB-AC4", "The Super User is notified of the new registration once, without reloading.",
                  steps=("super_user_is_notified",), checks=(NOTIFICATION_COMPLETED,)),
        Criterion("ONB-AC5", "The Super User assigns one role on a chosen project; Super User cannot be "
                  "assigned.", steps=("super_user_assigns_role",),
                  checks=(ACTIVE_WITH_ROLE, ONE_MEMBERSHIP, ASSIGNED_ONCE, AUDITED["access.assign_role"],
                          SUPER_USER_UNCHANGED)),
        Criterion("ONB-AC6", "The waiting browser enters the assigned workspace without signing in again.",
                  steps=("colleague_enters_workspace",), checks=(AUDITED["account.activated"],)),
        Criterion("ONB-AC7", "The new user can see the assigned project and no other.",
                  steps=("colleague_scope_is_limited",), checks=(ONE_MEMBERSHIP,)),
        Criterion("ONB-AC8", "After the assignment the administrator's pending list and notification badge "
                  "clear.", steps=("super_user_view_updates",)),
        Criterion("ONB-AC9", "Signing out and in again opens the workspace without a role prompt.",
                  steps=("colleague_signs_in_again",)),
        Criterion("ONB-AC10", "The waiting page fits phone and tablet widths without horizontal scrolling.",
                  steps=("waiting_page_on_small_screens",)),
        Criterion("ONB-AC11", "Onboarding calls no model.", checks=(NO_MODEL_CALL,)),
    ),
    verify=verify_onboarding,
)

# Shared by the database checks below.


def account(db, email):
    return db.accounts.find_one({"_id": email}) or {}


def actions(db):
    return [row["action"] for row in db.audit_logs.find({}, {"action": 1})]


def memberships(db, email):
    held = db.memberships.find({"account_id": account(db, email).get("account_id"), "current": True})
    return [(m["role_id"], m["scope_type"]) for m in held]


def no_model_call(final):
    calls = final.get("inference_requests")
    return check(NO_MODEL_CALL, calls == 0, f"mock_requests_after_setup={calls}")


# Portfolio creation and project reassignment.

NEW_PORTFOLIO = "Payments Services"
MOVED_PROJECT = PROJECTS[1]
PORTFOLIO_CREATED = "exactly one new portfolio with the entered name exists"
PROJECT_MOVED = "the moved project is in the new portfolio"
OTHER_PROJECT_STAYED = "the other project is still in the original portfolio"
MEMBERSHIPS_UNCHANGED = "no membership was added, removed or changed by the move"
MOVE_AUDITED = "audit trail records one portfolio creation and one move"


def verify_portfolio(db, final):
    portfolios = {row["name"]: row["portfolio_id"] for row in db.portfolios.find({})}
    projects = {row["name"]: row.get("portfolio_id") for row in db.projects.find({})}
    held = {key: memberships(db, f"{key}@example.test") for key in ("portfolio_owner", "business_analyst")}
    log = actions(db)
    return [
        check(PORTFOLIO_CREATED, db.portfolios.count_documents({"name": NEW_PORTFOLIO}) == 1
              and len(portfolios) == 2, sorted(portfolios)),
        check(PROJECT_MOVED, projects.get(MOVED_PROJECT) == portfolios.get(NEW_PORTFOLIO), projects),
        check(OTHER_PROJECT_STAYED, projects.get(PRIMARY_PROJECT) == portfolios.get("Library Systems"), projects),
        check(MEMBERSHIPS_UNCHANGED,
              held == {"portfolio_owner": [(p.PORTFOLIO_OWNER, p.PORTFOLIO)],
                       "business_analyst": [(p.BUSINESS_ANALYST, p.PROJECT)]}
              and db.memberships.count_documents({"current": True}) == 3, held),
        # The setup created the first portfolio; this run adds exactly one more.
        check(MOVE_AUDITED, log.count("portfolio.create") == 2 and log.count("project.assign_portfolio") == 1,
              f"create={log.count('portfolio.create')} move={log.count('project.assign_portfolio')}"),
        no_model_call(final),
    ]


PORTFOLIOS = Scenario(
    expected=(
        Refusal("analyst_cannot_manage_portfolios", "POST", "/api/organization/portfolios", (403,),
                "A Business Analyst may not create a portfolio."),
        Refusal("analyst_cannot_manage_portfolios", "POST", "/api/catalog/projects/[^/]+/portfolio", (403,),
                "A Business Analyst may not move a project."),
    ),
    scenario_id="portfolio_reassignment",
    title="Portfolio creation and project reassignment",
    description="The Super User creates a portfolio on the portfolio board and moves a project into it, "
    "while the old portfolio's owner loses that project and a Business Analyst can do neither.",
    expected_behaviour="A move is previewed, applied only on confirmation, survives a reload and changes "
    "who reaches the project through a portfolio, without touching any membership.",
    script="frontend/tests/functional/portfolios.mjs",
    people=(Person("portfolio_owner", p.PORTFOLIO_OWNER, p.PORTFOLIO), Person("business_analyst", p.BUSINESS_ANALYST)),
    steps=(
        Step("super_user_opens_board", "The Super User opens the portfolio board", "super_user"),
        Step("owner_reaches_both_projects", "The portfolio owner reaches both projects", "portfolio_owner"),
        Step("super_user_creates_portfolio", "The Super User creates a portfolio", "super_user"),
        Step("move_is_previewed_and_can_be_cancelled", "A move is previewed and cancelling changes nothing",
             "super_user"),
        Step("project_is_reassigned", "Confirming moves the project, and a reload keeps it there", "super_user"),
        Step("owner_access_follows_the_project", "The old portfolio's owner loses the project", "portfolio_owner"),
        Step("analyst_cannot_manage_portfolios", "A Business Analyst can neither create nor move",
             "business_analyst"),
    ),
    criteria=(
        Criterion("PFL-AC1", "A Super User can create a portfolio, which starts empty.",
                  steps=("super_user_creates_portfolio",), checks=(PORTFOLIO_CREATED,)),
        Criterion("PFL-AC2", "A move shows where the project goes and whose access changes, and nothing "
                  "changes until it is confirmed.", steps=("move_is_previewed_and_can_be_cancelled",)),
        Criterion("PFL-AC3", "A confirmed move puts the project in the chosen portfolio and no other project "
                  "moves.", steps=("project_is_reassigned",),
                  checks=(PROJECT_MOVED, OTHER_PROJECT_STAYED, MOVE_AUDITED)),
        Criterion("PFL-AC4", "Portfolio-level access follows the project; memberships are not edited.",
                  steps=("owner_reaches_both_projects", "owner_access_follows_the_project"),
                  checks=(MEMBERSHIPS_UNCHANGED,)),
        Criterion("PFL-AC5", "A role without portfolio permissions is refused by the server.",
                  steps=("analyst_cannot_manage_portfolios",), checks=(MOVE_AUDITED,)),
        Criterion("PFL-AC6", "Managing portfolios calls no model.", checks=(NO_MODEL_CALL,)),
    ),
    verify=verify_portfolio,
)


# Requirement creation, editing and revision history.

FIRST_TITLE, SECOND_TITLE, THIRD_TITLE = "Renew borrowed books", "Renew a loan online", "Renew an active loan online"
ONE_REQUIREMENT = "exactly one requirement exists, in the primary project"
LATEST_CONTENT = "the stored requirement is version 3 with the last edit, pending review"
REVISIONS_KEPT = "both edits are kept as revisions with their own content"
GENERATED_BY_MOCK = "generation used the mock model"


def verify_revisions(db, final):
    rows = list(db.requirements.find({}))
    row = rows[0] if rows else {}
    project = db.projects.find_one({"name": PRIMARY_PROJECT}) or {}
    revised = list(db.requirement_revisions.find({"action": "revised"}).sort("sequence", 1))
    seen = [(e["version"], (e.get("content") or {}).get("title")) for e in revised]
    return [
        check(ONE_REQUIREMENT, len(rows) == 1 and row.get("project_id") == project.get("project_id"), len(rows)),
        check(LATEST_CONTENT, (row.get("version"), row.get("title"), row.get("status")) == (3, THIRD_TITLE, "pending"),
              f"version={row.get('version')} title={row.get('title')} status={row.get('status')}"),
        check(REVISIONS_KEPT, seen == [(2, SECOND_TITLE), (3, THIRD_TITLE)], seen),
        check(GENERATED_BY_MOCK, (final.get("inference_requests") or 0) > 0, final.get("inference_requests")),
    ]


REVISIONS = Scenario(
    expected=(
        Refusal("edit_against_old_version_is_refused", "POST", "/api/requirements/[^/]+/revision", (409,),
                "An edit of an old version must be refused."),
    ),
    scenario_id="requirement_revisions",
    title="Requirement creation, editing and revision history",
    description="A Business Analyst generates a requirement from text (mock inference), edits it twice and "
    "reads its revision history.",
    expected_behaviour="Every saved edit adds a version that returns to review, earlier versions stay "
    "readable, and an edit made against an old version is refused.",
    script="frontend/tests/functional/revisions.mjs",
    people=(Person("business_analyst", p.BUSINESS_ANALYST),),
    steps=(
        Step("analyst_creates_requirement", "The analyst generates a requirement from text", "business_analyst"),
        Step("new_requirement_awaits_review", "The new requirement is version 1, pending review", "business_analyst"),
        Step("analyst_edits_requirement", "A saved edit makes version 2", "business_analyst"),
        Step("analyst_edits_again", "A second edit makes version 3", "business_analyst"),
        Step("history_keeps_every_version", "The history shows every version with its content", "business_analyst"),
        Step("edit_against_old_version_is_refused", "An edit based on version 1 is refused", "business_analyst"),
    ),
    criteria=(
        Criterion("REQ-AC1", "A requirement generated from text appears in the register as version 1, "
                  "pending review.", steps=("analyst_creates_requirement", "new_requirement_awaits_review"),
                  checks=(ONE_REQUIREMENT, GENERATED_BY_MOCK)),
        Criterion("REQ-AC2", "Each saved edit raises the version and leaves it pending review.",
                  steps=("analyst_edits_requirement", "analyst_edits_again"), checks=(LATEST_CONTENT,)),
        Criterion("REQ-AC3", "The revision history keeps the content of every version.",
                  steps=("history_keeps_every_version",), checks=(REVISIONS_KEPT,)),
        Criterion("REQ-AC4", "An edit made against an older version is refused and changes nothing.",
                  steps=("edit_against_old_version_is_refused",), checks=(LATEST_CONTENT,)),
    ),
    verify=verify_revisions,
)


# Requirement approval and rejection.

TO_APPROVE, TO_REJECT = "Renew borrowed books", "Reserve a borrowed book"
REJECTION_REASON = "No lending policy owner is named."
APPROVAL_STORED = "one requirement is approved, by the reviewer, at its first version"
REJECTION_STORED = "one requirement is rejected, with the reviewer's reason"
DECIDED_ONCE = "exactly one approval and one rejection are recorded"


def verify_decisions(db, final):
    rows = {row["title"]: row for row in db.requirements.find({})}
    approved, rejected = rows.get(TO_APPROVE, {}), rows.get(TO_REJECT, {})
    reviewer = "reviewer@example.test"  # a requirement records its approver by sign-in address
    recorded = [e["action"] for e in db.requirement_revisions.find({"action": {"$in": ["approved", "rejected"]}})]
    approver = approved.get("approved_by")
    return [
        check(APPROVAL_STORED,
              approved.get("status") == "approved" and approved.get("version") == 1 and approver == reviewer,
              f"status={approved.get('status')} version={approved.get('version')} by_reviewer={approver == reviewer}"),
        check(REJECTION_STORED,
              rejected.get("status") == "rejected" and rejected.get("rejection_reason") == REJECTION_REASON,
              f"status={rejected.get('status')}"),
        check(DECIDED_ONCE, sorted(recorded) == ["approved", "rejected"], recorded),
        no_model_call(final),
    ]


DECISIONS = Scenario(
    expected=(
        Refusal("analyst_cannot_decide", "POST", "/api/requirements/[^/]+/decision", (403,),
                "A Business Analyst may not approve or reject."),
        Refusal("approved_requirement_is_frozen", "POST", "/api/requirements/[^/]+/revision", (409,),
                "An approved requirement may not be edited."),
        Refusal("approved_requirement_is_frozen", "POST", "/api/requirements/[^/]+/decision", (409,),
                "An approved requirement may not be decided again."),
    ),
    scenario_id="requirement_decisions",
    title="Requirement approval and rejection",
    description="A Business Analyst cannot decide; a Reviewer with decision authority rejects one "
    "requirement with a reason and approves another, which is then frozen.",
    expected_behaviour="Only a person with decision authority decides, a rejection states why, and an "
    "approved requirement cannot be changed.",
    script="frontend/tests/functional/decisions.mjs",
    people=(
        Person("business_analyst", p.BUSINESS_ANALYST),
        Person("reviewer", p.REVIEWER, extra=("requirements.approve", "requirements.reject")),
    ),
    requirements=(Requirement(TO_APPROVE), Requirement(TO_REJECT)),
    steps=(
        Step("analyst_cannot_decide", "The analyst is refused both decisions", "business_analyst"),
        Step("rejection_needs_a_reason", "A rejection cannot be confirmed without a reason", "reviewer"),
        Step("reviewer_rejects", "The reviewer rejects with a reason", "reviewer"),
        Step("reviewer_approves", "The reviewer approves the other requirement", "reviewer"),
        Step("approved_requirement_is_frozen", "The approved requirement cannot be edited or re-decided", "reviewer"),
        Step("analyst_sees_the_outcomes", "The analyst sees both outcomes and the reason", "business_analyst"),
    ),
    criteria=(
        Criterion("DEC-AC1", "A person without decision authority cannot approve or reject.",
                  steps=("analyst_cannot_decide",), checks=(DECIDED_ONCE,)),
        Criterion("DEC-AC2", "A rejection requires a reason, which is stored and shown to the author.",
                  steps=("rejection_needs_a_reason", "reviewer_rejects", "analyst_sees_the_outcomes"),
                  checks=(REJECTION_STORED,)),
        Criterion("DEC-AC3", "An approval records who approved the requirement.",
                  steps=("reviewer_approves",), checks=(APPROVAL_STORED,)),
        Criterion("DEC-AC4", "An approved requirement is frozen.",
                  steps=("approved_requirement_is_frozen",), checks=(APPROVAL_STORED,)),
        Criterion("DEC-AC5", "Deciding calls no model.", checks=(NO_MODEL_CALL,)),
    ),
    verify=verify_decisions,
)


# Test scenario and test case management.

SCENARIO_TITLE, CASE_TITLE = "Renewal of an active loan", "Renew one active loan"
CASE_RESULT = "The loan shows a due date two weeks later."
SCENARIO_APPROVED = "one test scenario exists, approved and covering AC-1"
CASE_APPROVED = "one test case exists under it, approved, with the edited expected result"
APPROVER_DIFFERS = "the items were approved by someone other than their author"
DESIGN_AUDITED = "audit trail records creating, editing, submitting and approving"
REQUIREMENT_UNTOUCHED = "the source requirement is still approved at version 1"


def verify_test_design(db, final):
    scenarios, cases = list(db.test_scenarios.find({})), list(db.test_cases.find({}))
    scenario, case = (scenarios[0] if scenarios else {}), (cases[0] if cases else {})
    author = account(db, "quality_engineer@example.test").get("account_id")
    approver = account(db, "reviewer@example.test").get("account_id")
    log = actions(db)
    wanted = ["test_scenario.create", "test_scenario.submit", "test_scenario.approve", "test_case.create",
              "test_case.edit", "test_case.submit", "test_case.approve"]
    requirement = db.requirements.find_one({}) or {}
    return [
        check(SCENARIO_APPROVED,
              len(scenarios) == 1 and scenario.get("status") == "approved" and scenario.get("criterion_refs") == ["AC-1"],
              f"count={len(scenarios)} status={scenario.get('status')}"),
        check(CASE_APPROVED,
              len(cases) == 1 and case.get("status") == "approved" and case.get("expected_result") == CASE_RESULT
              and case.get("scenario_id") == scenario.get("scenario_id"),
              f"count={len(cases)} status={case.get('status')}"),
        check(APPROVER_DIFFERS,
              all(row.get("created_by") == author and row.get("decided_by") == approver for row in (scenario, case))),
        check(DESIGN_AUDITED, all(name in log for name in wanted), [n for n in wanted if n not in log]),
        check(REQUIREMENT_UNTOUCHED,
              requirement.get("status") == "approved" and requirement.get("version") == 1),
        no_model_call(final),
    ]


TEST_DESIGN = Scenario(
    expected=(
        Refusal("engineer_cannot_approve", "POST", "/api/test-design/(scenarios|cases)/[^/]+/decision", (403,),
                "The author may not approve their own work."),
        Refusal("case_waits_for_its_scenario", "POST", "/api/test-design/cases/[^/]+/decision", (409, 422),
                "A case may not be approved before its scenario."),
    ),
    scenario_id="test_design",
    title="Test scenario and test case management",
    description="A Quality Engineer writes a test scenario and case from an approved requirement, edits and "
    "submits them; a Reviewer with approval authority approves them.",
    expected_behaviour="The author cannot approve their own work, a case cannot be approved before its "
    "scenario, and coverage counts the approved case.",
    script="frontend/tests/functional/test_design.mjs",
    people=(
        Person("quality_engineer", p.QUALITY_ENGINEER),
        Person("reviewer", p.REVIEWER, extra=("test_scenarios.approve", "test_cases.approve")),
    ),
    requirements=(Requirement(TO_APPROVE, "approved"),),
    steps=(
        Step("engineer_writes_scenario", "The engineer writes a scenario for AC-1", "quality_engineer"),
        Step("engineer_writes_case", "The engineer writes a case under it", "quality_engineer"),
        Step("engineer_edits_case", "The engineer changes the expected result", "quality_engineer"),
        Step("engineer_submits_for_review", "Both are submitted and locked", "quality_engineer"),
        Step("engineer_cannot_approve", "The author is refused approval", "quality_engineer"),
        Step("case_waits_for_its_scenario", "The case cannot be approved first", "reviewer"),
        Step("reviewer_approves_both", "The reviewer approves the scenario, then the case", "reviewer"),
        Step("coverage_counts_the_approved_case", "Coverage counts the approved case", "quality_engineer"),
    ),
    criteria=(
        Criterion("TDS-AC1", "A Quality Engineer can create and edit a scenario and a case tied to an "
                  "acceptance criterion.",
                  steps=("engineer_writes_scenario", "engineer_writes_case", "engineer_edits_case"),
                  checks=(CASE_APPROVED, REQUIREMENT_UNTOUCHED)),
        Criterion("TDS-AC2", "Submitted work is locked and its author cannot approve it.",
                  steps=("engineer_submits_for_review", "engineer_cannot_approve"), checks=(APPROVER_DIFFERS,)),
        Criterion("TDS-AC3", "A case is approved only after its scenario.",
                  steps=("case_waits_for_its_scenario", "reviewer_approves_both"),
                  checks=(SCENARIO_APPROVED, CASE_APPROVED, DESIGN_AUDITED)),
        Criterion("TDS-AC4", "Coverage reflects the approved case.", steps=("coverage_counts_the_approved_case",)),
        Criterion("TDS-AC5", "Writing and reviewing tests calls no model.", checks=(NO_MODEL_CALL,)),
    ),
    verify=verify_test_design,
)


# Role-based access restrictions across all eight roles.

ROLE_PEOPLE = (
    Person("organization_user", p.ORG_USER, p.PORTFOLIO),
    Person("portfolio_owner", p.PORTFOLIO_OWNER, p.PORTFOLIO),
    Person("qcoe_leader", p.QCOE_LEADER),
    Person("business_analyst", p.BUSINESS_ANALYST),
    Person("quality_engineer", p.QUALITY_ENGINEER),
    Person("reviewer", p.REVIEWER),
    Person("project_member", p.PROJECT_MEMBER),
)
ONE_ROLE_EACH = "each of the eight accounts holds exactly its one role"
NOTHING_CHANGED = "no refused or probing request changed any record"


def verify_roles(db, final):
    expected = {SUPER_USER_EMAIL: [(p.SUPER_USER, p.ORGANIZATION)]}
    expected |= {person.email: [(person.role, person.scope_type)] for person in ROLE_PEOPLE}
    held = {email: memberships(db, email) for email in expected}
    requirement = db.requirements.find_one({}) or {}
    state = {
        "portfolios": db.portfolios.count_documents({}),
        "requirement": (requirement.get("status"), requirement.get("version"), requirement.get("sequence")),
        "test_scenarios": db.test_scenarios.count_documents({}),
        "memberships": db.memberships.count_documents({"current": True}),
    }
    return [
        check(ONE_ROLE_EACH, held == expected, [e for e in expected if held[e] != expected[e]]),
        check(NOTHING_CHANGED,
              state == {"portfolios": 1, "requirement": ("pending", 1, 1), "test_scenarios": 0, "memberships": 8},
              state),
        no_model_call(final),
    ]


ROLE_TITLES = {
    "organization_super_user": "Organization Super User", "organization_user": "Organization User",
    "portfolio_owner": "Portfolio Owner", "qcoe_leader": "QCoE Leader", "business_analyst": "Business Analyst",
    "quality_engineer": "Quality Engineer", "reviewer": "Reviewer", "project_member": "Project Member",
}

ROLE_ACCESS = Scenario(
    expected=_probe_refusals(),
    scenario_id="role_restrictions",
    title="Role-based access restrictions across all eight roles",
    description="One person per role signs in; their navigation is compared with a fixed list, and the "
    "server is asked for actions the role must and must not have.",
    expected_behaviour="Each role sees only its own workspace and projects, and the server refuses every "
    "action outside the role, whatever the screen shows.",
    script="frontend/tests/functional/roles.mjs",
    people=ROLE_PEOPLE,
    requirements=(Requirement(TO_APPROVE),),
    steps=(
        Step("signed_out_visitor_is_refused", "A signed-out visitor reaches nothing", "visitor"),
        *(Step(f"{role}_access", f"{title}: workspace, projects and refused actions", role)
          for role, title in ROLE_TITLES.items()),
    ),
    criteria=(
        Criterion("ROL-AC1", "Without a session the API answers 401.", steps=("signed_out_visitor_is_refused",)),
        *(Criterion(f"ROL-AC{number}", f"The {title} has exactly the access expected of the role.",
                    steps=(f"{role}_access",), checks=(ONE_ROLE_EACH,))
          for number, (role, title) in enumerate(ROLE_TITLES.items(), 2)),
        Criterion("ROL-AC10", "Refused and probing requests change nothing.", checks=(NOTHING_CHANGED,)),
        Criterion("ROL-AC11", "Checking access calls no model.", checks=(NO_MODEL_CALL,)),
    ),
    verify=verify_roles,
)

SCENARIOS = {
    s.scenario_id: s for s in (ONBOARDING, PORTFOLIOS, REVISIONS, DECISIONS, TEST_DESIGN, ROLE_ACCESS)
}
