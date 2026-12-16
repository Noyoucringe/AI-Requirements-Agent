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

    @property
    def step_ids(self):
        return tuple(step.step_id for step in self.steps)

    @property
    def version(self):
        """Changes whenever what a run would do or claim changes, so an old plan is not executed."""
        parts = [self.scenario_id, repr(self.steps), repr(self.criteria)]
        script = ROOT / self.script
        if script.is_file():
            parts.append(script.read_text(encoding="utf-8"))
        return sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]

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
                "verdict": verdict,
                "steps": list(criterion.steps),
                "checks": list(criterion.checks),
                "screenshots": [name for s in criterion.steps for name in screenshots.get(s, [])],
            }
        )
    return out


ONBOARDING = Scenario(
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

SCENARIOS = {ONBOARDING.scenario_id: ONBOARDING}
