"""What the application does, which scenarios exercise it and what they leave unchecked.

A session uses this to say what was not tested. It is kept by hand alongside the scenarios; a test
holds it to naming every registered scenario and only registered ones.
"""

from .storage import FAILED, PASSED

# (feature, scenarios that exercise it, the acceptance criteria that show it, what they do not check)
FEATURES = (
    ("Sign-in, registration and pending access", ("onboarding",),
     ("ONB-AC1", "ONB-AC2", "ONB-AC3", "ONB-AC6", "ONB-AC9", "ONB-AC10"),
     "Real Google sign-in, password change and recovery, linking sign-in methods."),
    ("Role assignment and new-user notifications", ("onboarding",),
     ("ONB-AC4", "ONB-AC5", "ONB-AC7", "ONB-AC8"),
     "Invitations, revoking and restoring access, deactivating accounts, per-person permission grants."),
    ("Role-based access control", ("role_restrictions",),
     tuple(f"ROL-AC{number}" for number in range(1, 11)),
     "Permissions granted on top of a role, and actions the role probes do not try."),
    ("Portfolios and project moves", ("portfolio_reassignment",),
     ("PFL-AC1", "PFL-AC2", "PFL-AC3", "PFL-AC4", "PFL-AC5"),
     "Editing portfolios and their owners, clients and business units."),
    ("Projects, features and releases", (), (),
     "Creating, editing, lifecycle changes and deleting projects through the screen."),
    ("Requirement generation from sources", ("requirement_revisions",), ("REQ-AC1",),
     "File, audio, video and voice sources, analysis history, and the real model's output."),
    ("Requirement editing and revision history", ("requirement_revisions",), ("REQ-AC2", "REQ-AC3", "REQ-AC4"),
     "AI rewrite proposals, re-evaluation, clarifications, deleting and exporting requirements."),
    ("Approval and rejection of requirements", ("requirement_decisions",),
     ("DEC-AC1", "DEC-AC2", "DEC-AC3", "DEC-AC4"),
     "Two people deciding at the same time."),
    ("Test scenarios and test cases", ("test_design",), ("TDS-AC1", "TDS-AC2", "TDS-AC3"),
     "AI generation, deleting scenarios and cases, exports."),
    ("Coverage and traceability", ("test_design",), ("TDS-AC4",),
     "Exports and coverage across many requirements."),
    ("Security and audit page", (), (),
     "The audit screen itself; some audit records are checked in the database."),
    ("AI provider settings and spending limits", (), (), "Nothing on this screen is exercised."),
    ("Account page, help and dashboard figures", (), (), "Nothing on these screens is checked."),
    ("Functional testing itself", (), (), "This feature does not test itself."),
)

# True of every session, whatever its result.
NEVER_TESTED = (
    "Real model inference: every run uses mocked inference.",
    "Real identity providers: the people and their sign-ins are synthetic.",
    "The live database and its records: every run uses a disposable copy.",
    "Performance and load, other browsers and mobile devices (only the waiting page is checked at phone and "
    "tablet widths).",
)


def rows(verdicts):
    """How one session covered each feature. ``verdicts`` maps criterion_id to what a run recorded for it:
    a scenario that stopped early leaves the rest of its criteria not verified, and so not exercised."""
    out = []
    for feature, scenarios, criteria, gaps in FEATURES:
        judged = sum(1 for criterion in criteria if verdicts.get(criterion) in (PASSED, FAILED))
        if not scenarios:
            covered = "no_scenario"
        elif judged == len(criteria):
            covered = "exercised"
        else:
            covered = "partly_exercised" if judged else "not_exercised"
        out.append({"feature": feature, "scenarios": list(scenarios), "coverage": covered, "not_checked": gaps})
    return out
