"""Role-based, scope-based authorization. See docs/RBAC_ARCHITECTURE.md."""

from . import audit, migration, onboarding, permissions, service
from .principal import Grant, Principal, Reach, ResourceScope, resolve

__all__ = ["Grant", "Principal", "Reach", "ResourceScope", "audit", "migration", "onboarding", "permissions", "resolve", "service"]
