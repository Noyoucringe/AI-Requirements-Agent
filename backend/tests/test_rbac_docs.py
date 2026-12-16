"""The documented permission matrix is generated from, and must match, the enforced registry."""

from backend import rbac_matrix
from backend.app.rbac import permissions as p


def test_the_permission_matrix_matches_the_registry():
    assert rbac_matrix.TARGET.read_text(encoding="utf-8") == rbac_matrix.render(), (
        "Run `python -m backend.rbac_matrix` to regenerate docs/ROLE_PERMISSION_MATRIX.md"
    )


def test_registry_is_internally_consistent():
    assert p.ADMIN_PERMISSIONS | p.CONTENT_PERMISSIONS == p.ALL_PERMISSIONS
    assert not p.ADMIN_PERMISSIONS & p.CONTENT_PERMISSIONS
    for definition in p.ROLES.values():
        for scope, granted in definition.presets.items():
            assert granted <= p.ALL_PERMISSIONS, (definition.role_id, scope)
        assert definition.delegable <= p.CONTENT_PERMISSIONS
        assert definition.assignable <= set(p.ROLES)
    # The Super User role can never be handed out through the API.
    assert not any(p.SUPER_USER in definition.assignable for definition in p.ROLES.values())
    # Every approval decision permission is outside every preset except the Super User's, which holds
    # all permissions; for any other role it is granted explicitly or by migration.
    decisions = {"requirements.approve", "requirements.reject", "requirements.request_changes"}
    assert not any(
        decisions & preset
        for definition in p.ROLES.values()
        if definition.role_id != p.SUPER_USER
        for preset in definition.presets.values()
    )
    assert p.preset(p.SUPER_USER, p.ORGANIZATION) == p.ALL_PERMISSIONS
