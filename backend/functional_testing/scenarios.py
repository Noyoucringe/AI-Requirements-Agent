"""The scenarios a run may execute, and the second opinion taken from the database.

A scenario is fixed code: a browser script that reports named steps, and checks made afterwards
directly against the test database, so a screen that merely looks right is not enough. A planner
may later choose among these; it never supplies code, selectors or addresses.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ..app.rbac import permissions as p

COLLEAGUE, BYSTANDER = "colleague@example.test", "third@example.test"


def check(name, passed, detail=""):
    return {"check": name, "passed": bool(passed), "detail": str(detail)[:500]}


def verify_onboarding(db, final):
    """What must be true in the database after the colleague has been onboarded."""
    checks = []
    person = db.accounts.find_one({"_id": COLLEAGUE}) or {}
    checks.append(check("colleague account is active with the assigned primary role",
                        person.get("status") == "active" and person.get("primary_role") == p.BUSINESS_ANALYST,
                        f"status={person.get('status')} primary_role={person.get('primary_role')}"))
    project = db.projects.find_one({"name": "Library Catalogue"}) or {}
    held = list(db.memberships.find({"account_id": person.get("account_id"), "current": True}))
    checks.append(check("colleague holds exactly one membership: Business Analyst on Library Catalogue",
                        [(m["role_id"], m["scope_type"], m["scope_id"]) for m in held]
                        == [(p.BUSINESS_ANALYST, p.PROJECT, project.get("project_id"))],
                        [(m["role_id"], m["scope_type"]) for m in held]))
    bystander = db.accounts.find_one({"_id": BYSTANDER}) or {}
    checks.append(check("an unassigned second registrant still holds nothing",
                        bystander.get("account_id") and not bystander.get("primary_role")
                        and not db.memberships.count_documents({"account_id": bystander.get("account_id")}),
                        f"primary_role={bystander.get('primary_role')}"))
    super_user = db.accounts.find_one({"_id": "su@example.test"}) or {}
    roles = [m["role_id"] for m in db.memberships.find({"account_id": super_user.get("account_id"), "current": True})]
    checks.append(check("the Super User still holds only that role", roles == [p.SUPER_USER], roles))
    open_items = db.notifications.count_documents({"target_account_id": person.get("account_id"), "action_required": True})
    total = db.notifications.count_documents({"target_account_id": person.get("account_id")})
    checks.append(check("the new-user notification exists once and is completed", total == 1 and open_items == 0,
                        f"notifications={total} still_open={open_items}"))
    actions = [row["action"] for row in db.audit_logs.find({}, {"action": 1})]
    for action in ("account.register", "account.pending_role", "access.assign_role", "account.activated"):
        checks.append(check(f"audit trail records {action}", action in actions))
    checks.append(check("the role was assigned exactly once", actions.count("access.assign_role") == 1,
                        actions.count("access.assign_role")))
    calls = final.get("inference_requests")
    checks.append(check("no model was called", calls == 0 and db.llm_requests.count_documents({}) == 0,
                        f"mock_requests={calls} recorded={db.llm_requests.count_documents({})}"))
    return checks


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    title: str
    description: str
    script: str  # relative to the repository root
    steps: tuple  # step identifiers that must all be reported as passed
    verify: Callable


SCENARIOS = {
    "onboarding": Scenario(
        "onboarding",
        "Multi-user onboarding",
        "A new person signs in with a (synthetic) Google identity, waits without access, the Super User "
        "is notified and assigns a role and project, and the person's open browser enters that workspace.",
        "frontend/tests/functional/onboarding.mjs",
        (
            "super_user_signs_in",
            "visitor_sees_sign_in",
            "colleague_registers",
            "pending_account_has_no_access",
            "super_user_is_notified",
            "super_user_assigns_role",
            "colleague_enters_workspace",
            "colleague_scope_is_limited",
            "super_user_view_updates",
            "colleague_signs_in_again",
            "waiting_page_on_small_screens",
        ),
        verify_onboarding,
    )
}
