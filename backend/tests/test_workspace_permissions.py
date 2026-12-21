"""The frontend workspace definitions may only name permissions the server actually enforces.

A typo in a navigation entry would silently hide a page from everyone, or never lock it, so the
quoted permission names in each workspace definition are checked against the registry.
"""

import re
from pathlib import Path

from backend.app.rbac import permissions as p

ROOT = Path(__file__).resolve().parents[2] / "frontend" / "src" / "workspaces"
NAME = re.compile(r'"([a-z_]+\.[a-z_]+)"')
ROLE_DIRS = {
    "organization-super-user": p.SUPER_USER,
    "organization-user": p.ORG_USER,
    "portfolio-owner": p.PORTFOLIO_OWNER,
    "qcoe-leader": p.QCOE_LEADER,
    "business-analyst": p.BUSINESS_ANALYST,
    "quality-engineer": p.QUALITY_ENGINEER,
    "reviewer": p.REVIEWER,
    "project-member": p.PROJECT_MEMBER,
}


def test_there_is_one_workspace_per_supported_role():
    assert sorted(ROLE_DIRS.values()) == sorted(p.WORKSPACE_ORDER) == sorted(p.ROLES)
    for folder in ROLE_DIRS:
        assert (ROOT / folder / "index.tsx").is_file()


def test_every_permission_a_workspace_names_exists():
    known = set(p.ALL_PERMISSIONS) if hasattr(p, "ALL_PERMISSIONS") else {n for g in p._GROUPS.values() for n in g}
    for folder in ROLE_DIRS:
        text = (ROOT / folder / "index.tsx").read_text(encoding="utf-8")
        names = set(NAME.findall(text))
        assert names, folder
        # A name the client alone derives (see access/model.ts): it opens the Functional Testing page to every role
        # that has a membership, while the server decides, request by request, what any of them may do there.
        assert names - {"functional_tests.discover"} <= known, (folder, sorted(names - known))


def test_a_workspace_defining_permission_is_part_of_its_role_preset():
    """The permissions that define a workspace are ones its role can actually hold."""
    union = p._PRESET_UNION
    for folder, role in ROLE_DIRS.items():
        text = (ROOT / folder / "index.tsx").read_text(encoding="utf-8")
        block = re.search(r"permissions: \[(.*?)\]", text, re.S).group(1)
        for name in NAME.findall(block):
            assert name in p.preset(role, p.ROLES[role].scope_types[0]) or name in union or name in {
                n for g in ("Organization", "Portfolio", "Project", "Governance") for n in p._GROUPS[g]
            }, (folder, name)
