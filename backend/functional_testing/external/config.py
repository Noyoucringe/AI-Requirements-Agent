"""Testing environments: authorized client applications a run may be pointed at.

An administrator names a staging, test or sandbox application, the origins it may use, the account (by reference)
it signs in with, the changes it may make and the part of it to test. That is an authorization. It is bound to the
settings it was given for: changing an origin, the account, a permitted change or the scope withdraws it until an
administrator authorizes the new settings. Nothing is stored that could sign in: only the name of the credential
the server holds.
"""

import re
from datetime import UTC, date, datetime
from hashlib import sha256
from json import dumps
from urllib.parse import urlsplit
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError

from . import safety
from .safety import Unsafe

PATH = re.compile(r"^/[A-Za-z0-9_./~%-]{0,198}$")
LABEL = re.compile(r"^[^\x00-\x1f\x7f]{1,80}$")
METHODS = ("none", "basic", "form", "bearer")
STATES = ("pending", "authorized", "revoked")
MAX_ORIGINS, MAX_WRITES, MAX_TABLES, MAX_ROWS = 6, 20, 8, 300


def now():
    return datetime.now(UTC)


def studio_ports(cfg):
    """Ports this application's own services listen on. A test application is never one of them."""
    ports = {cfg.backend_port, cfg.gateway_port, 5173, 4173, 8000}
    ports.add(urlsplit(cfg.mongodb_uri.get_secret_value()).port or 27017)
    for origin in cfg.origins:
        ports.add(urlsplit(origin).port or 0)
    return frozenset(p for p in ports if p)


def policy_of(row, cfg):
    """The rules a stored environment gives a run."""
    local = row["type"] == "local"
    return safety.Policy(frozenset(row["allowed_origins"]), allow_private=bool(row.get("allow_private")),
                         allow_loopback=local, studio_ports=studio_ports(cfg) if local else frozenset())


def fingerprint(row):
    """What an authorization covers. Anything here changing needs a new authorization."""
    covered = {key: row.get(key) for key in (
        "project_id", "type", "base_url", "allowed_origins", "start_path", "scope", "auth", "allowed_writes",
        "allow_private", "confirmed_non_production")}
    covered["video"] = bool((row.get("evidence") or {}).get("video"))
    covered["trace"] = bool((row.get("evidence") or {}).get("trace"))
    return sha256(dumps(covered, sort_keys=True, default=str).encode()).hexdigest()


def text(value, name, limit=80, required=True):
    value = str(value or "").strip()
    if required and not value:
        raise Unsafe(f"{name} is required.")
    if len(value) > limit or re.search(r"[\x00-\x1f\x7f]", value):
        raise Unsafe(f"{name} is not valid.")
    return value


def path(value, name):
    value = str(value or "")
    if not PATH.match(value) or value.startswith("//") or ".." in value:
        raise Unsafe(f"{name} must be a path such as /customers.")
    return value


def authentication(raw):
    raw = raw or {}
    method = raw.get("method", "none")
    if method not in METHODS:
        raise Unsafe("Sign-in method is not supported.")
    if method == "none":
        return {"method": "none"}
    reference = str(raw.get("credential_ref", ""))
    if not safety.REFERENCE.match(reference):
        raise Unsafe("The credential reference must be letters, digits and underscores, starting with a letter.")
    found = {"method": method, "credential_ref": reference}
    if method == "form":
        found |= {"login_path": path(raw.get("login_path") or "/login", "Sign-in page"),
                  **{key: text(raw.get(key), label, 80) for key, label in (
                      ("user_label", "Account field label"), ("secret_label", "Secret field label"),
                      ("submit_label", "Sign-in button label"))}}
    return found


def reference_data(raw):
    """Authorized lookup data a requirement refers to, such as the cities of postal codes. A run never invents it."""
    raw = raw or {}
    found = {"date": None, "tables": []}
    if raw.get("date"):
        try:
            found["date"] = date.fromisoformat(str(raw["date"])).isoformat()
        except ValueError:
            raise Unsafe("The reference date must be a date such as 2026-12-17.") from None
    for table in (raw.get("tables") or [])[:MAX_TABLES]:
        rows = []
        for row in (table.get("rows") or [])[:MAX_ROWS]:
            fills = {text(k, "Reference label", 80): text(v, "Reference value", 120, required=False)
                     for k, v in (row.get("fills") or {}).items()}
            rows.append({"value": text(row.get("value"), "Reference value", 80), "fills": fills})
        found["tables"].append({"name": text(table.get("name"), "Reference name", 80), "rows": rows,
                                "invalid": [text(v, "Reference value", 80) for v in (table.get("invalid") or [])[:20]]})
    return found


def build(payload, cfg, base=None):
    """A validated environment document from a request. Raises Unsafe with a message that is safe to show."""
    payload = dict(payload)
    kind = payload.get("type")
    if kind not in safety.TYPES:
        raise Unsafe("The environment type must be local, development, test, staging or sandbox. "
                     "Production applications are not authorized for testing.")
    probe = safety.Policy(allow_private=bool(payload.get("allow_private")), allow_loopback=kind == "local",
                          studio_ports=studio_ports(cfg))
    base_origin = safety.origin_of(payload.get("base_url"), probe)
    origins = {base_origin}
    for extra in payload.get("allowed_origins") or []:
        origins.add(safety.origin_of(extra, probe))
    if len(origins) > MAX_ORIGINS:
        raise Unsafe(f"At most {MAX_ORIGINS} origins can be allowed.")
    loopback = {safety.is_loopback_host(urlsplit(o).hostname) for o in origins}
    if kind == "local" and loopback != {True}:
        raise Unsafe("A local environment uses loopback addresses only.")
    if kind != "local" and True in loopback:
        raise Unsafe("A loopback address is allowed only for a local environment.")
    for origin in origins:
        safety.production_guard(urlsplit(origin).hostname, bool(payload.get("confirmed_non_production")))
    writes = [safety.path_rule(rule) for rule in (payload.get("allowed_writes") or [])[:MAX_WRITES]]
    scope = payload.get("scope") or {}
    limits = payload.get("limits") or {}
    row = {
        "project_id": text(payload.get("project_id"), "Project", 80),
        "name": text(payload.get("name"), "Name", 80),
        "type": kind, "base_url": base_origin, "allowed_origins": sorted(origins),
        "start_path": path(payload.get("start_path") or "/", "Start page"),
        "scope": {"paths": [path(p, "Scope") for p in (scope.get("paths") or [])[:20]],
                  "description": text(scope.get("description"), "Scope description", 400, required=False)},
        "auth": authentication(payload.get("auth")),
        "allowed_writes": writes,
        # A run can be shortened here, never lengthened past what the server allows.
        "limits": {"max_actions": min(int(limits.get("max_actions") or cfg.functional_tests_max_actions),
                                      cfg.functional_tests_max_actions),
                   "minutes": min(int(limits.get("minutes") or cfg.functional_tests_timeout_seconds // 60),
                                  max(1, cfg.functional_tests_timeout_seconds // 60))},
        "evidence": {"video": bool((payload.get("evidence") or {}).get("video")),
                     "trace": bool((payload.get("evidence") or {}).get("trace"))},
        "reference": reference_data(payload.get("reference")),
        "confirmed_non_production": bool(payload.get("confirmed_non_production")),
        "allow_private": bool(payload.get("allow_private")),
    }
    if row["limits"]["max_actions"] < 1 or row["limits"]["minutes"] < 1:
        raise Unsafe("Limits must be at least 1.")
    return row


def view(row, manager=False):
    """An environment as a person sees it. Which credential it uses is shown only to those who manage it."""
    auth = dict(row["auth"])
    if not manager:
        auth.pop("credential_ref", None)
        auth = {"method": auth["method"]}
    out = {key: row[key] for key in (
        "environment_id", "project_id", "name", "type", "base_url", "allowed_origins", "start_path", "scope",
        "allowed_writes", "limits", "evidence", "confirmed_non_production", "allow_private", "status", "version",
        "created_at", "updated_at")}
    out["auth"] = auth
    out["reference"] = {"date": row["reference"]["date"], "tables": [
        {"name": t["name"], "rows": len(t["rows"])} for t in row["reference"]["tables"]]}
    out["read_only"] = not row["allowed_writes"]
    authorization = row["authorization"]
    out["authorization"] = {
        "state": authorization["state"], "current": authorization["fingerprint"] == fingerprint(row)
        and authorization["state"] == "authorized",
        **{key: authorization.get(key) for key in ("by", "at", "note")},
    }
    return out


class EnvironmentStore:
    def __init__(self, db):
        self.rows = db.functional_test_environments

    def setup(self):
        self.rows.create_index("environment_id", unique=True)
        self.rows.create_index([("organization_id", ASCENDING), ("project_id", ASCENDING), ("status", ASCENDING)])
        self.rows.create_index(
            [("organization_id", ASCENDING), ("project_id", ASCENDING), ("name", ASCENDING)], unique=True,
            partialFilterExpression={"status": "active"}, name="one_name_per_project",
        )

    def create(self, organization_id, who, fields):
        row = {**fields, "environment_id": "TE-" + uuid4().hex, "organization_id": organization_id,
               "status": "active", "version": 1, "created_by": who, "created_at": now(), "updated_at": now(),
               "authorization": {"state": "pending", "fingerprint": "", "by": None, "at": None, "note": ""}}
        try:
            self.rows.insert_one(dict(row))
        except DuplicateKeyError:
            raise Unsafe("This project already has an environment with that name.") from None
        return row

    def get(self, environment_id, organization_id):
        return self.rows.find_one({"environment_id": environment_id, "organization_id": organization_id,
                                   "status": "active"}, {"_id": 0})

    def list(self, organization_id, project_ids=None):
        query = {"organization_id": organization_id, "status": "active"}
        if project_ids is not None:
            query["project_id"] = {"$in": list(project_ids)}
        return list(self.rows.find(query, {"_id": 0}).sort("created_at", DESCENDING))

    def update(self, row, fields):
        """Replace the settings of an environment. The authorization is kept only if what it covers is unchanged."""
        changed = {**row, **fields}
        keep = fingerprint(changed) == row["authorization"]["fingerprint"] and row["authorization"]["state"] == "authorized"
        authorization = row["authorization"] if keep else {**row["authorization"], "state": "pending"}
        try:
            result = self.rows.update_one(
                {"environment_id": row["environment_id"], "version": row["version"], "status": "active"},
                {"$set": {**fields, "authorization": authorization, "updated_at": now()}, "$inc": {"version": 1}})
        except DuplicateKeyError:
            raise Unsafe("This project already has an environment with that name.") from None
        if result.modified_count != 1:
            raise Unsafe("The environment changed since it was opened. Reload it.")
        return self.rows.find_one({"environment_id": row["environment_id"]}, {"_id": 0})

    def authorize(self, row, who, note):
        """Authorize the settings as they are now. Fails if they changed since they were read."""
        authorization = {"state": "authorized", "fingerprint": fingerprint(row), "by": who, "at": now(),
                         "note": str(note or "")[:400]}
        result = self.rows.update_one(
            {"environment_id": row["environment_id"], "version": row["version"], "status": "active"},
            {"$set": {"authorization": authorization, "updated_at": now()}, "$inc": {"version": 1}})
        return result.modified_count == 1

    def revoke(self, row, who, note=""):
        result = self.rows.update_one(
            {"environment_id": row["environment_id"], "status": "active"},
            {"$set": {"authorization.state": "revoked", "authorization.by": who, "authorization.at": now(),
                      "authorization.note": str(note or "")[:400], "updated_at": now()}, "$inc": {"version": 1}})
        return result.modified_count == 1

    def archive(self, row):
        return self.rows.update_one({"environment_id": row["environment_id"], "status": "active"},
                                    {"$set": {"status": "archived", "updated_at": now()}}).modified_count == 1


def usable(row):
    """Why a run may not use this environment now, or an empty string."""
    if row["authorization"]["state"] != "authorized":
        return "An administrator has not authorized this environment."
    if row["authorization"]["fingerprint"] != fingerprint(row):
        return "The environment's settings changed after it was authorized. An administrator must authorize it again."
    return ""
