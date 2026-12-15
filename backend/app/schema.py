"""Database schema: validators, indexes, workspace organization and legacy migration.

Every step is idempotent and safe to run on each startup. Nothing here deletes user data; a
workspace reset is a separate operator command (backend.reset_workspace).

Order on startup:
  1. initialize_organization   one workspace organization, created once and never replaced
  2. migrate_legacy            additive backfills for records written by earlier versions
  3. initialize_indexes        indexes from actual query patterns; superseded ones are dropped
  4. initialize_validators     MongoDB $jsonSchema validators (validationLevel moderate)
  5. schema_metadata           records the active schema version and applied migrations
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import OperationFailure

from .quality import blank as pending_quality

SCHEMA_VERSION = 10
# History embedded in each requirement keeps updates atomic on a standalone server. Only the
# most recent events stay embedded; requirement_revisions holds the complete history.
EMBEDDED_HISTORY_LIMIT = 50

# Federated sign-in providers that may be stored. Only Google can sign in in this build.
PROVIDERS = ["google.com", "microsoft.com"]
ROLES = ["administrator", "member"]
ACCOUNT_STATUS = ["active", "suspended"]
REVIEW = ["pending", "approved", "rejected"]
ANALYSIS = ["queued", "processing", "failing", "failed", "completed"]
SOURCE = ["queued", "processing", "extracted", "failed"]
ACTIONS = ["extracted", "revised", "approved", "rejected", "pending", "reevaluated"]
# Role-based access control (schema version 8). Role and scope identifiers are stable; the
# permission presets live in code (backend.app.rbac.permissions) and are mirrored in `roles`.
SCOPE_TYPES = ["organization", "portfolio", "project"]
MEMBERSHIP_STATUS = ["active", "revoked", "removed"]
INVITATION_STATUS = ["pending", "redeemed", "cancelled", "invalid"]
STRUCTURE_STATUS = ["active", "inactive"]
PORTFOLIO_STATUS = ["setup", "active", "archived"]
PROJECT_LIFECYCLE = ["setup", "active", "archived"]
TEST_STATUS = ["draft", "in_review", "approved", "rejected"]
ACTION_STATUS = ["open", "approved", "rejected", "changes_requested", "cancelled", "superseded"]
AUDIT_OUTCOME = ["success", "denied", "failure"]

# Collections an operator reset may clear. Accounts, organizations, preferences, counters and
# schema_metadata are deliberately absent.
WORKSPACE_DATA = (
    "projects",
    "features",
    "releases",
    "analysis_sessions",
    "sources",
    "source_segments",
    "source_embeddings",
    "requirements",
    "requirement_revisions",
    "llm_requests",
    "deletions",
    "workflow_actions",
    "test_scenarios",
    "test_cases",
)
# Money already spent stays spent, so the ledger survives a workspace reset.
PRESERVED = (
    "organizations",
    "accounts",
    "preferences",
    "counters",
    "schema_metadata",
    "spend_ledger",
    # Organization structure, access and the audit trail survive a workspace reset. Memberships
    # that point at a deleted project are removed by the reset itself.
    "clients",
    "business_units",
    "portfolios",
    "roles",
    "memberships",
    "invitations",
    "audit_logs",
    "user_preferences",
    "notifications",
)
COLLECTIONS = (*PRESERVED[:2], "auth_sessions", *WORKSPACE_DATA, *PRESERVED[2:])


def now():
    return datetime.now(UTC)


S = {"bsonType": "string", "minLength": 1}
TEXT = {"bsonType": "string"}
DATE = {"bsonType": "date"}
INT = {"bsonType": ["int", "long"]}
COUNT = {"bsonType": ["int", "long"], "minimum": 0}
OPT_DATE = {"bsonType": ["date", "null"]}
OPT_S = {"bsonType": ["string", "null"]}


def doc(required, **properties):
    return {"$jsonSchema": {"bsonType": "object", "required": list(required), "properties": properties}}


def named(key, parents=()):
    return doc(
        [key, "organization_id", *parents, "name", "normalized_name", "created_at", "updated_at"],
        **{key: S, "organization_id": S, **{p: S for p in parents}},
        name={"bsonType": "string", "minLength": 1, "maxLength": 240},
        normalized_name=S,
        description={"bsonType": "string", "maxLength": 4000},
        created_at=DATE,
        updated_at=DATE,
    )


CONTEXT = {"project_id": S, "feature_id": S, "release_id": S}

VALIDATORS = {
    "organizations": doc(
        ["organization_id", "name", "status", "created_at", "updated_at"],
        organization_id=S,
        name={"bsonType": "string", "minLength": 1, "maxLength": 240},
        description=TEXT,
        status={"enum": ["active"]},
        created_at=DATE,
        updated_at=DATE,
    ),
    "accounts": doc(
        ["_id", "name"],
        _id={"bsonType": "string", "minLength": 3, "maxLength": 254},
        # Stable identifier used for project ownership. The email `_id` stays the lookup key,
        # so every existing record and reference keeps working.
        account_id=S,
        # Absent on a Google-only account. No account ever stores a fabricated hash.
        password_hash={"bsonType": ["string", "null"], "pattern": "^scrypt\\$"},
        name=TEXT,
        organization_id=S,
        role={"enum": ROLES},
        status={"enum": ACCOUNT_STATUS},
        email_verified={"bsonType": "bool"},
        registration_method={"enum": [*PROVIDERS, "password"]},
        # Raised when an identity is unlinked, so sessions bound to the old linking state die.
        identity_generation=COUNT,
        # Raised whenever the account's memberships change. Authorization never trusts it (every
        # request resolves memberships afresh); it lets an operator see that access moved.
        authorization_version=COUNT,
        # The one approved role this account operates under. Memberships may span many scopes but
        # only under this role. Absent until a role is assigned (or backfilled for older accounts).
        primary_role=OPT_S,
        # The intent of an assignment that has begun but not finished. While present the account
        # is granted nothing; it is cleared only after every membership exists.
        activation={"bsonType": ["object", "null"]},
        onboarded_at=OPT_DATE,
        onboarded_by=OPT_S,
        # Federated identities an operator explicitly linked to this account. An identity that
        # exists in Firebase grants nothing until it appears here.
        identities={
            "bsonType": "array",
            "maxItems": 8,
            "items": {
                "bsonType": "object",
                "required": ["provider", "key", "firebase_uid", "linked_at"],
                "properties": {
                    "provider": {"enum": PROVIDERS},
                    "key": S,
                    "firebase_uid": S,
                    "subject": TEXT,
                    "email": TEXT,
                    "linked_at": DATE,
                },
            },
        },
        last_login_provider={"enum": [*PROVIDERS, "password", None]},
        last_login_at=OPT_DATE,
        created_at=DATE,
        updated_at=DATE,
    ),
    "auth_sessions": doc(
        ["_id", "email", "csrf", "created_at", "expires_at"],
        _id=S,
        email=S,
        csrf=S,
        # Which method issued this session, so unlinking a provider ends only its sessions.
        provider={"enum": [*PROVIDERS, "password"]},
        created_at=DATE,
        expires_at=DATE,
    ),
    "projects": {
        "$jsonSchema": {
            **named("project_id")["$jsonSchema"],
            "properties": {
                **named("project_id")["$jsonSchema"]["properties"],
                # The account that owns this project. Absent on records created before
                # ownership existed.
                "owner_account_id": OPT_S,
                # The portfolio the project belongs to. Null means the clearly identified
                # legacy/unassigned scope, never a guessed association.
                "portfolio_id": OPT_S,
                "context": {"bsonType": "string", "maxLength": 8000},
                "lifecycle_status": {"enum": PROJECT_LIFECYCLE},
                "legacy_unassigned": {"bsonType": "bool"},
                "created_by": OPT_S,
            },
        }
    },
    "features": named("feature_id", ["project_id"]),
    "releases": named("release_id", ["project_id"]),
    "analysis_sessions": doc(
        ["session_id", "organization_id", *CONTEXT, "status", "stage", "created_at", "updated_at"],
        session_id=S,
        organization_id=S,
        **CONTEXT,
        status={"enum": ANALYSIS},
        stage=TEXT,
        session_title=TEXT,
        summary=TEXT,
        count=COUNT,
        generated_count=COUNT,
        source_count=COUNT,
        configuration={"bsonType": "object"},
        created_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
        completed_at=OPT_DATE,
    ),
    "sources": doc(
        ["source_id", "session_id", "source_type", "filename", "status", "size", "position"],
        source_id=S,
        session_id=S,
        source_type={"enum": ["text", "word", "excel", "audio", "video", "voice"]},
        filename=S,
        status={"enum": SOURCE},
        size=COUNT,
        position=COUNT,
        segments=COUNT,
    ),
    "source_segments": doc(
        ["segment_id", "source_id", "session_id", "text", "reference"],
        segment_id=S,
        source_id=S,
        session_id=S,
        text=TEXT,
        reference={"bsonType": "object"},
    ),
    "source_embeddings": doc(
        ["embedding_id", "organization_id", *CONTEXT, "session_id", "source_id", "segment_id", "start", "end",
         "content_hash", "model", "model_version", "dimensions", "vector", "created_at"],
        embedding_id=S,
        organization_id=S,
        **CONTEXT,
        session_id=S,
        source_id=S,
        segment_id=S,
        start=COUNT,
        end=COUNT,
        content_hash=S,
        model=S,
        model_version=S,
        dimensions={"bsonType": ["int", "long"], "minimum": 1},
        vector={"bsonType": "binData"},
        created_at=DATE,
    ),
    "spend_ledger": doc(["_id", "spent_usd", "reserved_usd"], _id=S),
    "requirements": doc(
        [
            "requirement_id",
            "organization_id",
            *CONTEXT,
            "session_id",
            "title",
            "description",
            "acceptance_criteria",
            "clarification_notes",
            "sources",
            "status",
            "version",
            "sequence",
            "evaluation",
            "created_at",
            "updated_at",
        ],
        requirement_id={"bsonType": "string", "pattern": "^REQ-[0-9]{6,}$"},
        organization_id=S,
        **CONTEXT,
        session_id=S,
        session_number={"bsonType": ["int", "long"], "minimum": 1},
        title=S,
        description=S,
        acceptance_criteria={"bsonType": "array", "maxItems": 30},
        clarification_notes={"bsonType": "array", "maxItems": 30},
        # Canonical template sections. Null on requirements written before the standardized
        # template; those keep their original content and are shown as unrecorded.
        template={
            "bsonType": ["object", "null"],
            "required": ["template_version"],
            "properties": {"template_version": S},
        },
        # Template 2.0 sections. Absent on a version 1.0 requirement; added only by the upgrade.
        sections={
            "bsonType": ["object", "null"],
            "required": ["sections_version"],
            "properties": {"sections_version": S},
        },
        sources={"bsonType": "array"},
        rejection_reason={"bsonType": ["string", "null"], "maxLength": 4000},
        status={"enum": REVIEW},
        version={"bsonType": ["int", "long"], "minimum": 1},
        sequence={"bsonType": ["int", "long"], "minimum": 1},
        quality_evaluation={"bsonType": "object", "required": ["content_version", "evaluation_status", "rubric_version"]},
        evaluation={
            "bsonType": "object",
            "required": ["content_version", "evaluation_status"],
            "properties": {"content_version": {"bsonType": ["int", "long"], "minimum": 1}},
        },
        history={"bsonType": "array", "maxItems": EMBEDDED_HISTORY_LIMIT},
        created_at=DATE,
        updated_at=DATE,
        approved_at=OPT_DATE,
        approved_by=OPT_S,
    ),
    "requirement_revisions": doc(
        ["requirement_id", "sequence", "version", "action", "at"],
        requirement_id=S,
        sequence={"bsonType": ["int", "long"], "minimum": 1},
        version={"bsonType": ["int", "long"], "minimum": 1},
        action={"enum": ACTIONS},
        status={"enum": REVIEW},
        actor=OPT_S,
        at=DATE,
    ),
    "clients": doc(
        ["client_id", "organization_id", "name", "normalized_name", "status", "created_at", "updated_at"],
        client_id=S,
        organization_id=S,
        name={"bsonType": "string", "minLength": 1, "maxLength": 240},
        normalized_name=S,
        description={"bsonType": "string", "maxLength": 4000},
        status={"enum": STRUCTURE_STATUS},
        created_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
    ),
    "business_units": doc(
        ["business_unit_id", "organization_id", "name", "normalized_name", "status", "created_at", "updated_at"],
        business_unit_id=S,
        organization_id=S,
        client_id=OPT_S,
        name={"bsonType": "string", "minLength": 1, "maxLength": 240},
        normalized_name=S,
        description={"bsonType": "string", "maxLength": 4000},
        status={"enum": STRUCTURE_STATUS},
        created_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
    ),
    "portfolios": doc(
        ["portfolio_id", "organization_id", "name", "normalized_name", "status", "created_at", "updated_at"],
        portfolio_id=S,
        organization_id=S,
        client_id=OPT_S,
        business_unit_id=OPT_S,
        name={"bsonType": "string", "minLength": 1, "maxLength": 240},
        normalized_name=S,
        description={"bsonType": "string", "maxLength": 4000},
        owner_account_id=OPT_S,
        status={"enum": PORTFOLIO_STATUS},
        created_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
    ),
    "roles": doc(
        ["role_id", "label", "scope_types", "protected"],
        role_id=S,
        label=S,
        description=TEXT,
        scope_types={"bsonType": "array", "items": {"enum": SCOPE_TYPES}},
        presets={"bsonType": "object"},
        family=S,
        protected={"bsonType": "bool"},
        updated_at=DATE,
    ),
    "memberships": doc(
        [
            "membership_id",
            "account_id",
            "organization_id",
            "scope_type",
            "scope_id",
            "role_id",
            "status",
            "current",
            "created_at",
            "updated_at",
        ],
        membership_id=S,
        account_id=S,
        organization_id=S,
        scope_type={"enum": SCOPE_TYPES},
        scope_id=S,
        role_id=S,
        # Permissions granted beyond the role preset, and preset permissions taken away.
        permissions={"bsonType": "array", "items": S},
        restricted_permissions={"bsonType": "array", "items": S},
        status={"enum": MEMBERSHIP_STATUS},
        # True for the one membership per account and scope that is in force or revoked; a
        # removed membership keeps its row for attribution and frees the slot for a new grant.
        current={"bsonType": "bool"},
        source={"enum": ["manual", "invitation", "migration", "bootstrap", "onboarding"]},
        granted_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
        revoked_at=OPT_DATE,
        revoked_by=OPT_S,
        restored_at=OPT_DATE,
        removed_at=OPT_DATE,
    ),
    "invitations": doc(
        [
            "invitation_id",
            "organization_id",
            "email",
            "role_id",
            "scope_type",
            "scope_id",
            "status",
            "issued_by",
            "created_at",
            "expires_at",
        ],
        invitation_id=S,
        organization_id=S,
        email=S,
        name=TEXT,
        role_id=S,
        scope_type={"enum": SCOPE_TYPES},
        scope_id=S,
        permissions={"bsonType": "array", "items": S},
        restricted_permissions={"bsonType": "array", "items": S},
        status={"enum": INVITATION_STATUS},
        issued_by=S,
        created_at=DATE,
        expires_at=DATE,
        redeemed_at=OPT_DATE,
        redeemed_by=OPT_S,
        invalid_reason=OPT_S,
        invalidated_at=OPT_DATE,
    ),
    "workflow_actions": doc(
        [
            "action_id",
            "organization_id",
            "project_id",
            "resource_type",
            "resource_id",
            "resource_version",
            "action_type",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        ],
        action_id=S,
        organization_id=S,
        project_id=S,
        resource_type=S,
        resource_id=S,
        resource_version={"bsonType": ["int", "long"], "minimum": 1},
        title=TEXT,
        action_type=S,
        assigned_account_id=OPT_S,
        due_at=OPT_DATE,
        status={"enum": ACTION_STATUS},
        comments={"bsonType": "array"},
        decision=OPT_S,
        decision_by=OPT_S,
        decision_at=OPT_DATE,
        created_by=S,
        created_at=DATE,
        updated_at=DATE,
    ),
    # Test design (schema version 9): scenarios and cases written against approved requirements.
    "test_scenarios": doc(
        [
            "scenario_id", "organization_id", "project_id", "requirement_id", "requirement_version",
            "criterion_refs", "title", "kind", "priority", "status", "version", "sequence",
            "created_by", "created_at", "updated_at",
        ],
        scenario_id={"bsonType": "string", "pattern": "^TS-[0-9]{6,}$"},
        organization_id=S,
        project_id=S,
        feature_id=S,
        release_id=S,
        requirement_id={"bsonType": "string", "pattern": "^REQ-[0-9]{6,}$"},
        requirement_version={"bsonType": ["int", "long"], "minimum": 1},
        criterion_refs={"bsonType": "array", "maxItems": 30},
        title=S,
        objective=TEXT,
        kind={"enum": ["functional", "negative", "boundary", "security", "performance", "accessibility", "regression"]},
        priority={"enum": ["high", "medium", "low"]},
        status={"enum": TEST_STATUS},
        version={"bsonType": ["int", "long"], "minimum": 1},
        sequence={"bsonType": ["int", "long"], "minimum": 1},
        review_note=TEXT,
        decided_by=OPT_S,
        decided_at=OPT_DATE,
        created_by=S,
        created_at=DATE,
        updated_at=DATE,
        history={"bsonType": "array"},
    ),
    "test_cases": doc(
        [
            "case_id", "scenario_id", "organization_id", "project_id", "requirement_id",
            "requirement_version", "criterion_refs", "title", "steps", "expected_result", "status",
            "version", "sequence", "created_by", "created_at", "updated_at",
        ],
        case_id={"bsonType": "string", "pattern": "^TC-[0-9]{6,}$"},
        scenario_id={"bsonType": "string", "pattern": "^TS-[0-9]{6,}$"},
        organization_id=S,
        project_id=S,
        feature_id=S,
        release_id=S,
        requirement_id={"bsonType": "string", "pattern": "^REQ-[0-9]{6,}$"},
        requirement_version={"bsonType": ["int", "long"], "minimum": 1},
        criterion_refs={"bsonType": "array", "maxItems": 30},
        title=S,
        preconditions={"bsonType": "array", "maxItems": 20},
        steps={"bsonType": "array", "minItems": 1, "maxItems": 40},
        test_data=TEXT,
        expected_result=S,
        automation={"enum": ["manual", "candidate", "automated"]},
        status={"enum": TEST_STATUS},
        version={"bsonType": ["int", "long"], "minimum": 1},
        sequence={"bsonType": ["int", "long"], "minimum": 1},
        review_note=TEXT,
        decided_by=OPT_S,
        decided_at=OPT_DATE,
        created_by=S,
        created_at=DATE,
        updated_at=DATE,
        history={"bsonType": "array"},
    ),
    "audit_logs": doc(
        ["audit_id", "organization_id", "actor_account_id", "action", "outcome", "at"],
        audit_id=S,
        organization_id=S,
        actor_account_id=S,
        actor_role=TEXT,
        action=S,
        outcome={"enum": AUDIT_OUTCOME},
        resource_type=OPT_S,
        resource_id=OPT_S,
        portfolio_id=OPT_S,
        project_id=OPT_S,
        before={"bsonType": ["object", "null"]},
        after={"bsonType": ["object", "null"]},
        request_id=OPT_S,
        detail=TEXT,
        at=DATE,
    ),
    "notifications": doc(
        [
            "notification_id", "dedup_key", "organization_id", "recipient_account_id", "notification_type",
            "title", "message", "status", "action_required", "created_at", "updated_at",
        ],
        notification_id=S,
        dedup_key=S,
        organization_id=S,
        recipient_account_id=S,
        notification_type={"enum": ["new_user_pending_role"]},
        target_account_id=OPT_S,
        target_name=TEXT,
        target_email=TEXT,
        title=S,
        message=S,
        status={"enum": ["unread", "read"]},
        read_at=OPT_DATE,
        action_required={"bsonType": "bool"},
        action_completed_at=OPT_DATE,
        completed_by=OPT_S,
        created_at=DATE,
        updated_at=DATE,
    ),
    "user_preferences": doc(
        ["_id"],
        _id=S,
        theme={"enum": ["light", "dark", None]},
        last_workspace=OPT_S,
        last_workspace_role=OPT_S,
        updated_at=DATE,
    ),
    "llm_requests": doc(["provider"], provider=S, session_id=OPT_S, requirement_id=S, kind=S),
    "schema_metadata": doc(["_id"], _id=S),
}

INDEXES = {
    "organizations": [("organization_id_unique", [("organization_id", ASCENDING)], {"unique": True})],
    "accounts": [
        ("account_id_unique", [("account_id", ASCENDING)], {"unique": True, "partialFilterExpression": {"account_id": {"$type": "string"}}}),
        # One Firebase identity belongs to at most one account, so a linked identity can never
        # be reassigned by linking it somewhere else.
        (
            "identity_key_unique",
            [("identities.key", ASCENDING)],
            {"unique": True, "partialFilterExpression": {"identities.key": {"$type": "string"}}},
        ),
    ],
    "auth_sessions": [
        # Expired sessions are also rejected at lookup; the TTL index only removes them.
        ("expires_at_ttl", [("expires_at", ASCENDING)], {"expireAfterSeconds": 0}),
        ("email", [("email", ASCENDING)], {}),
        ("email_provider", [("email", ASCENDING), ("provider", ASCENDING)], {}),
    ],
    "projects": [
        ("project_id_unique", [("project_id", ASCENDING)], {"unique": True}),
        ("owner_account_id", [("owner_account_id", ASCENDING)], {}),
        ("portfolio_id", [("organization_id", ASCENDING), ("portfolio_id", ASCENDING)], {}),
        (
            "organization_name_unique",
            [("organization_id", ASCENDING), ("normalized_name", ASCENDING)],
            {"unique": True},
        ),
    ],
    "clients": [
        ("client_id_unique", [("client_id", ASCENDING)], {"unique": True}),
        ("organization_name_unique", [("organization_id", ASCENDING), ("normalized_name", ASCENDING)], {"unique": True}),
    ],
    "business_units": [
        ("business_unit_id_unique", [("business_unit_id", ASCENDING)], {"unique": True}),
        ("client_id", [("client_id", ASCENDING)], {}),
        ("organization_name", [("organization_id", ASCENDING), ("normalized_name", ASCENDING)], {}),
    ],
    "portfolios": [
        ("portfolio_id_unique", [("portfolio_id", ASCENDING)], {"unique": True}),
        ("organization_name_unique", [("organization_id", ASCENDING), ("normalized_name", ASCENDING)], {"unique": True}),
        ("owner_account_id", [("owner_account_id", ASCENDING)], {"sparse": True}),
    ],
    "roles": [("role_id_unique", [("role_id", ASCENDING)], {"unique": True})],
    "memberships": [
        ("membership_id_unique", [("membership_id", ASCENDING)], {"unique": True}),
        # One membership per account and scope that is in force or revoked.
        (
            "account_scope_unique",
            [("account_id", ASCENDING), ("scope_type", ASCENDING), ("scope_id", ASCENDING)],
            {"unique": True, "partialFilterExpression": {"current": True}},
        ),
        ("account_status", [("account_id", ASCENDING), ("status", ASCENDING), ("current", ASCENDING)], {}),
        (
            "scope_status",
            [("organization_id", ASCENDING), ("scope_type", ASCENDING), ("scope_id", ASCENDING), ("status", ASCENDING)],
            {},
        ),
        ("role_id", [("role_id", ASCENDING)], {}),
    ],
    "invitations": [
        ("invitation_id_unique", [("invitation_id", ASCENDING)], {"unique": True}),
        ("email_status", [("organization_id", ASCENDING), ("email", ASCENDING), ("status", ASCENDING)], {}),
        (
            "scope",
            [("organization_id", ASCENDING), ("scope_type", ASCENDING), ("scope_id", ASCENDING), ("status", ASCENDING)],
            {},
        ),
    ],
    "workflow_actions": [
        ("action_id_unique", [("action_id", ASCENDING)], {"unique": True}),
        ("project_status", [("organization_id", ASCENDING), ("project_id", ASCENDING), ("status", ASCENDING)], {}),
        ("assignee_status", [("assigned_account_id", ASCENDING), ("status", ASCENDING)], {}),
        ("resource", [("resource_type", ASCENDING), ("resource_id", ASCENDING), ("resource_version", ASCENDING)], {}),
    ],
    "test_scenarios": [
        ("scenario_id_unique", [("scenario_id", ASCENDING)], {"unique": True}),
        ("project_requirement", [("organization_id", ASCENDING), ("project_id", ASCENDING), ("requirement_id", ASCENDING)], {}),
    ],
    "test_cases": [
        ("case_id_unique", [("case_id", ASCENDING)], {"unique": True}),
        ("project_requirement", [("organization_id", ASCENDING), ("project_id", ASCENDING), ("requirement_id", ASCENDING)], {}),
        ("scenario", [("scenario_id", ASCENDING)], {}),
    ],
    "notifications": [
        ("notification_id_unique", [("notification_id", ASCENDING)], {"unique": True}),
        # One notification per type, target and recipient however many times registration repeats.
        ("dedup_key_unique", [("dedup_key", ASCENDING)], {"unique": True}),
        ("recipient_status", [("organization_id", ASCENDING), ("recipient_account_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], {}),
        ("target", [("organization_id", ASCENDING), ("target_account_id", ASCENDING)], {}),
    ],
    "audit_logs": [
        ("audit_id_unique", [("audit_id", ASCENDING)], {"unique": True}),
        ("organization_at", [("organization_id", ASCENDING), ("at", DESCENDING)], {}),
        ("actor_at", [("actor_account_id", ASCENDING), ("at", DESCENDING)], {}),
        ("resource", [("resource_type", ASCENDING), ("resource_id", ASCENDING), ("at", DESCENDING)], {}),
        ("project_at", [("project_id", ASCENDING), ("at", DESCENDING)], {"sparse": True}),
        ("portfolio_at", [("portfolio_id", ASCENDING), ("at", DESCENDING)], {"sparse": True}),
    ],
    "features": [
        ("feature_id_unique", [("feature_id", ASCENDING)], {"unique": True}),
        ("project_name_unique", [("project_id", ASCENDING), ("normalized_name", ASCENDING)], {"unique": True}),
    ],
    "releases": [
        ("release_id_unique", [("release_id", ASCENDING)], {"unique": True}),
        ("project_name_unique", [("project_id", ASCENDING), ("normalized_name", ASCENDING)], {"unique": True}),
    ],
    "analysis_sessions": [
        ("session_id_unique", [("session_id", ASCENDING)], {"unique": True, "partialFilterExpression": {"session_id": {"$type": "string"}}}),
        (
            "context_created",
            [("project_id", 1), ("feature_id", 1), ("release_id", 1), ("created_at", DESCENDING)],
            {},
        ),
        ("created_at", [("created_at", DESCENDING)], {}),
        ("status", [("status", ASCENDING)], {}),
    ],
    "sources": [
        ("source_id_unique", [("source_id", ASCENDING)], {"unique": True, "partialFilterExpression": {"source_id": {"$type": "string"}}}),
        ("session_position", [("session_id", ASCENDING), ("position", ASCENDING)], {}),
    ],
    "source_segments": [
        ("segment_id_unique", [("segment_id", ASCENDING)], {"unique": True, "partialFilterExpression": {"segment_id": {"$type": "string"}}}),
        ("session_source", [("session_id", ASCENDING), ("source_id", ASCENDING)], {}),
    ],
    "source_embeddings": [
        ("embedding_id_unique", [("embedding_id", ASCENDING)], {"unique": True}),
        (
            "scope_model",
            [("organization_id", 1), ("project_id", 1), ("session_id", 1), ("model", 1), ("model_version", 1)],
            {},
        ),
        ("session_id", [("session_id", ASCENDING)], {}),
    ],
    "requirements": [
        ("requirement_id_unique", [("requirement_id", ASCENDING)], {"unique": True, "partialFilterExpression": {"requirement_id": {"$type": "string"}}}),
        (
            "session_position_unique",
            [("session_id", ASCENDING), ("session_number", ASCENDING)],
            {"unique": True, "partialFilterExpression": {"session_number": {"$type": "number"}}},
        ),
        ("session_id", [("session_id", ASCENDING)], {}),
        (
            "context_status",
            [("project_id", 1), ("feature_id", 1), ("release_id", 1), ("status", 1)],
            {},
        ),
        ("alignment_score", [("evaluation.alignment_score", ASCENDING)], {}),
    ],
    "requirement_revisions": [
        (
            "requirement_sequence_unique",
            [("requirement_id", ASCENDING), ("sequence", ASCENDING)],
            {"unique": True},
        ),
    ],
    "llm_requests": [
        ("session_id", [("session_id", ASCENDING)], {}),
        ("requirement_id", [("requirement_id", ASCENDING)], {"sparse": True}),
    ],
}


async def _index_signature(collection):
    return {
        name: info
        for name, info in (await collection.index_information()).items()
        if name != "_id_"
    }


async def initialize_indexes(db):
    """Create the declared indexes and drop indexes superseded by them.

    An existing index with the same key pattern but another name is dropped first, so the
    declared names stay authoritative. Undeclared indexes are removed only when listed as
    superseded, never in bulk.
    """
    for name, specs in INDEXES.items():
        collection = db[name]
        existing = await _index_signature(collection)
        wanted = {index_name: keys for index_name, keys, _ in specs}
        for index_name, info in existing.items():
            key = [(k, v) for k, v in info["key"]]
            for target, keys in wanted.items():
                if index_name != target and key == [(k, v) for k, v in keys]:
                    await collection.drop_index(index_name)
        for index_name in SUPERSEDED.get(name, ()):
            if index_name in existing:
                await collection.drop_index(index_name)
        existing = await _index_signature(collection)
        for index_name, keys, options in specs:
            if index_name in existing:
                continue
            await collection.create_index(keys, name=index_name, **options)


# Indexes created by schema version 1 that the declared indexes replace.
SUPERSEDED = {
    "projects": ("normalized_name_1",),
    "requirements": ("status_1", "category_1", "project_id_1_feature_id_1_release_id_1"),
    "analysis_sessions": ("project_id_1_feature_id_1_release_id_1", "created_at_1"),
    "sources": ("session_id_1",),
    "source_segments": ("session_id_1",),
}


async def initialize_validators(db):
    names = set(await db.list_collection_names())
    for name, validator in VALIDATORS.items():
        options = {"validator": validator, "validationLevel": "moderate", "validationAction": "error"}
        if name in names:
            await db.command({"collMod": name, **options})
        else:
            try:
                await db.create_collection(name, **options)
            except OperationFailure as exc:
                if exc.code != 48:  # NamespaceExists: created concurrently
                    raise
                await db.command({"collMod": name, **options})


async def initialize_organization(db, cfg):
    """The single workspace organization. Created once; its identifier never changes."""
    existing = await db.organizations.find_one({"status": "active"}, sort=[("created_at", 1)])
    if existing:
        return existing
    t = now()
    org = {
        "organization_id": "ORG-" + uuid4().hex,
        "name": cfg.workspace_name,
        "description": cfg.workspace_description,
        "status": "active",
        "created_at": t,
        "updated_at": t,
    }
    await db.organizations.insert_one(dict(org))
    return await db.organizations.find_one({"status": "active"}, sort=[("created_at", 1)])


async def _migrate_session_titles(db):
    async for session in db.analysis_sessions.find({}, {"session_id": 1, "session_title": 1}):
        sid = session.get("session_id")
        if not sid:
            continue
        query = {"session_id": sid}
        title = session.get("session_title")
        if not title:
            first = await db.requirements.find_one(
                query, {"title": 1}, sort=[("created_at", 1), ("_id", 1)]
            )
            source = await db.sources.find_one(query, {"filename": 1}, sort=[("position", 1)])
            title = (first or {}).get("title") or (source or {}).get("filename") or "Untitled analysis"
            await db.analysis_sessions.update_one({"_id": session["_id"]}, {"$set": {"session_title": title}})
        last = await db.requirements.find_one(query, {"session_number": 1}, sort=[("session_number", -1)])
        number = (last or {}).get("session_number", 0)
        async for row in db.requirements.find(dict(query, session_number={"$exists": False}), {"_id": 1}).sort(
            [("created_at", 1), ("_id", 1)]
        ):
            number += 1
            await db.requirements.update_one(
                {"_id": row["_id"]}, {"$set": {"session_number": number, "session_title": title}}
            )


async def _migrate_counter(db):
    high = 0
    async for row in db.requirements.find({"requirement_id": {"$regex": r"^REQ-[0-9]+$"}}, {"requirement_id": 1}):
        high = max(high, int(row["requirement_id"][4:]))
    await db.counters.update_one({"_id": "requirements"}, {"$max": {"value": high}}, upsert=True)


async def _migrate_organization(db, org_id):
    missing = {"organization_id": {"$exists": False}}
    for name in ("accounts", "projects", "features", "releases", "analysis_sessions", "requirements"):
        await db[name].update_many(missing, {"$set": {"organization_id": org_id}})


async def _migrate_session_fields(db):
    # Before version 2, deleting a requirement overwrote count with the current total, so the
    # generated count of such analyses is not recoverable. It is copied as stored.
    async for row in db.analysis_sessions.find(
        {"generated_count": {"$exists": False}}, {"count": 1, "status": 1, "updated_at": 1}
    ):
        update = {"generated_count": row.get("count", 0)}
        if row.get("status") == "completed":
            update["completed_at"] = row.get("updated_at")
        await db.analysis_sessions.update_one({"_id": row["_id"]}, {"$set": update})


async def _migrate_evaluations(db):
    from .evaluation import pending

    async for row in db.requirements.find({"evaluation": {"$exists": False}}, {"version": 1}):
        await db.requirements.update_one(
            {"_id": row["_id"], "evaluation": {"$exists": False}},
            {"$set": {"evaluation": pending(row.get("version") or 1, "Created before alignment evaluation. Request an evaluation.")}},
        )


async def _migrate_identities(db):
    """Accounts written before federated sign-in get an empty identity list."""
    await db.accounts.update_many({"identities": {"$exists": False}}, {"$set": {"identities": []}})
    await db.auth_sessions.update_many(
        {"provider": {"$exists": False}}, {"$set": {"provider": "password"}}
    )


async def _migrate_accounts(db, cfg=None):
    """Give every existing account a stable identifier and its administrator role.

    Accounts that predate self-registration were provisioned by an operator, so they are
    administrators. Nothing is removed and no existing value is replaced.
    """
    async for row in db.accounts.find({"account_id": {"$exists": False}}, {"_id": 1}):
        await db.accounts.update_one(
            {"_id": row["_id"], "account_id": {"$exists": False}},
            {"$set": {"account_id": "ACC-" + uuid4().hex}},
        )
    await db.accounts.update_many({"role": {"$exists": False}}, {"$set": {"role": "administrator"}})
    await db.accounts.update_many({"status": {"$exists": False}}, {"$set": {"status": "active"}})
    await db.accounts.update_many(
        {"email_verified": {"$exists": False}}, {"$set": {"email_verified": True}}
    )
    await db.accounts.update_many(
        {"registration_method": {"$exists": False}}, {"$set": {"registration_method": "password"}}
    )
    await db.accounts.update_many(
        {"identity_generation": {"$exists": False}}, {"$set": {"identity_generation": 0}}
    )


async def _migrate_project_owners(db, cfg=None):
    """Assign existing projects to an explicitly configured administrator, if there is one.

    Never to a newly registered user: with no configured owner the projects simply stay without
    one, which keeps them visible to administrators only.
    """
    unowned = await db.projects.count_documents({"owner_account_id": {"$exists": False}})
    if not unowned:
        return
    email = ((getattr(cfg, "auth_migration_owner_email", "") or "").strip().lower()) if cfg else ""
    query = {"_id": email} if email else {"role": "administrator"}
    owners = await db.accounts.find(query, {"account_id": 1}).to_list()
    if len(owners) != 1 or not owners[0].get("account_id"):
        return
    await db.projects.update_many(
        {"owner_account_id": {"$exists": False}},
        {"$set": {"owner_account_id": owners[0]["account_id"]}},
    )


async def _migrate_template(db):
    """Mark requirements written before the standardized template.

    Nothing is fabricated: a legacy requirement keeps its original approved content and is
    simply recorded as having no template, so the interface can show those sections as
    unrecorded instead of inventing them. Historical revisions are never rewritten.
    """
    result = await db.requirements.update_many(
        {"template": {"$exists": False}}, {"$set": {"template": None}}
    )
    return result.modified_count


async def migrate_legacy(db, org_id, cfg=None):
    """Additive backfills only: no record is removed or has an existing value replaced."""
    await _migrate_session_titles(db)
    await _migrate_counter(db)
    await _migrate_organization(db, org_id)
    await _migrate_session_fields(db)
    await _migrate_evaluations(db)
    await _migrate_identities(db)
    await _migrate_accounts(db, cfg)
    await _migrate_project_owners(db, cfg)
    await _migrate_template(db)
    missing = {"quality_evaluation": {"$exists": False}}
    fields = {"template.template_version": 1, "version": 1, "status": 1}
    async for row in db.requirements.find(missing, fields):
        block = pending_quality(row)
        if row.get("status") == "approved" and block["evaluation_status"] == "required":
            # Approved records are frozen and cannot be assessed, so none is asked for.
            block = pending_quality(row, "unavailable", "Approved before quality assessment was introduced.")
        await db.requirements.update_one(
            {"_id": row["_id"], "version": row.get("version", {"$exists": False}), **missing},
            {"$set": {"quality_evaluation": block}},
        )


async def initialize(db, cfg, migrate_context=None):
    """Idempotent startup initialization. Returns the workspace organization and migration status."""
    await db.command("ping")
    org = await initialize_organization(db, cfg)
    await migrate_legacy(db, org["organization_id"], cfg)
    migration = await migrate_context(db, org["organization_id"]) if migrate_context else {}
    # Context mapping may create a legacy project; give it the organization too.
    await _migrate_organization(db, org["organization_id"])
    await initialize_indexes(db)
    await initialize_validators(db)
    from .rbac.migration import seed_roles

    await seed_roles(db)
    await db.schema_metadata.update_one(
        {"_id": "schema"},
        {
            "$set": {"version": SCHEMA_VERSION, "initialized_at": now()},
            "$addToSet": {"migrations": {"$each": ["session-numbers", "organization", "session-counts", "evaluations", "identities", "accounts", "project-owners", "requirement-template", "quality-assessment", "source-embeddings", "spend-ledger", "rbac-structure", "test-design", "onboarding"]}},
            "$setOnInsert": {"created_at": now()},
        },
        upsert=True,
    )
    return org, migration
