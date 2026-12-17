"""Isolated browser channel, bounded observations and facts read from the disposable database."""

import json
import re
import shutil
import subprocess
import time
from collections import Counter
from hashlib import sha256
from queue import Empty
from types import SimpleNamespace

from ...app.config import ROOT
from ...app.rbac import permissions as p
from ..environment import EnvironmentFailed, child_environment, kill_tree, lines_of, spawn
from ..planner import reference_criteria
from ..runner import BrowserLost, TimedOut, watcher
from ..scenarios import PRIMARY_PROJECT, SUPER_USER_EMAIL, Refusal
from .rules import succeeded

# Collections holding bookkeeping or copies of what happened, not the application's records.
BOOKKEEPING = re.compile(r"^(audit_logs|auth_sessions|counters|schema_metadata|spend_ledger|notifications|"
                         r"llm_requests|requirement_revisions|deletions|system\..*)$")
ACCOUNTS = {"analyst": "analyst@example.test", "super_user": SUPER_USER_EMAIL}


def pattern(template):
    """A FastAPI path template as an expression matching the paths it serves."""
    return re.compile("/".join("[^/]+" if part.startswith("{") else re.escape(part)
                               for part in template.split("/")) + "$")


def records_holding(holding, existed):
    """How many records an action created with one typed value. Writing it into records that already
    existed, as a rename copied into several might, counts once."""
    created = Counter(name for name, _ in holding - existed)
    return max(created.values()) if created else min(1, len(holding))


def collection_of(path, names):
    """The stored collection a response is about, when the path names one."""
    parts = [part.replace("-", "_") for part in path.split("/") if part]
    for part in parts[-1:-3:-1]:
        if part in names:
            return part
    return None


class Browser:
    def __init__(self, target, store, run, folder, clean, cancel, deadline, slow_mo):
        self.target, self.store, self.run = target, store, run
        self.folder, self.clean, self.cancel, self.deadline = folder, clean, cancel, deadline
        self.db = target.client_database()
        self.org = self.db.organizations.find_one({"status": "active"})["organization_id"]
        self.project = self.db.projects.find_one({"organization_id": self.org, "name": PRIMARY_PROJECT})["project_id"]
        self.slow_mo = slow_mo
        self.restricted = target.info["restricted"]
        self.routes = [(method, pattern(path), needs) for method, path, needs in target.info["routes"]]
        self.entry = target.info["entry"]
        build = (ROOT / "frontend/dist/index.html").read_bytes()
        self.version = target.info["version"] + "-" + sha256(build).hexdigest()[:12]
        # Every typed value starts with this, so what reached storage can be found again.
        self.marker = "qa-" + re.sub(r"[^a-z0-9]", "", run["run_id"].lower())[-8:]
        self.mark = re.compile(re.escape(self.marker) + r"-\d+")
        self.events = []
        self.policy = SimpleNamespace(expected=[])
        self.watch = watcher(store, run["run_id"], clean, self.policy)
        self.requirements = list(self.db.requirements.find(
            {"organization_id": self.org, "project_id": self.project, "status": "approved"},
            {"_id": 0, "requirement_id": 1, "title": 1, "version": 1,
             "template.criteria": 1, "acceptance_criteria": 1},
        ).limit(100))

    def references(self, page, feature):
        role = p.BUSINESS_ANALYST if page["actor"] == "analyst" else p.SUPER_USER
        scope = p.PROJECT if role == p.BUSINESS_ANALYST else p.ORGANIZATION
        account = self.db.accounts.find_one({"_id": ACCOUNTS[page["actor"]], "status": "active"}, {"account_id": 1})
        if not account:
            return []
        grant = self.db.memberships.find_one({
            "account_id": account["account_id"], "organization_id": self.org, "role_id": role,
            "scope_type": scope, "scope_id": self.project if scope == p.PROJECT else self.org,
            "current": True, "status": "active",
        })
        if not grant or "requirements.read" not in p.effective(
                role, scope, grant.get("permissions") or (), grant.get("restricted_permissions") or ()):
            return []
        # Retrieved text is a scoped lead. It becomes an expectation only through a verbatim quote.
        rows = reference_criteria(page["heading"] + " " + feature, self.requirements, 3)
        return self.clean.data([{**row, "text": row["text"][:300]} for row in rows])

    def access(self, actor):
        """The synthetic account's permissions, at the organization and anywhere, and its projects."""
        account = self.db.accounts.find_one({"_id": ACCOUNTS[actor]}, {"account_id": 1})
        held, projects = {"organization": set(), "project": set()}, set()
        for grant in self.db.memberships.find({
            "account_id": account["account_id"], "organization_id": self.org, "current": True, "status": "active",
        }):
            permissions = p.effective(grant["role_id"], grant["scope_type"], grant.get("permissions") or (),
                                      grant.get("restricted_permissions") or ())
            held["project"] |= permissions
            if grant["scope_type"] == p.ORGANIZATION:
                held["organization"] |= permissions
            if grant["scope_type"] == p.PROJECT:
                projects.add(grant["scope_id"])
        return held, projects

    def stored(self):
        """Which documents of the disposable database hold which typed values, a digest of the data
        and the identity of every document."""
        held, existed, digest = {}, set(), sha256()
        for name in sorted(self.db.list_collection_names()):
            if BOOKKEEPING.match(name):
                continue
            for row in self.db[name].find({}, sort=[("_id", 1)]):
                text = json.dumps(row, default=str, sort_keys=True).lower()
                digest.update((name + text).encode())
                document = (name, str(row["_id"]))
                existed.add(document)
                for mark in set(self.mark.findall(text)):
                    held.setdefault(mark, set()).add(document)
        return held, digest.hexdigest(), existed

    def facts(self, observed, events, before):
        """What one action did, read from storage and permission records rather than from the screen."""
        held, digest, _ = self.stored()
        writes = observed.get("writes", [])
        sent = {m for write in writes if succeeded(write) for m in write["marks"] if m not in before[0]}
        grants, projects = self.access(observed["actor"])
        requests = [*writes, *(e for e in events if e["kind"] == "network" and e["method"] == "GET")]
        return {
            "writes": writes,
            "marks": {m: records_holding(held.get(m, set()), before[2]) for m in sorted(sent)},
            "changed": digest != before[1],
            "permission": self.unauthorized(requests, grants),
            "scope": self.foreign(observed, projects),
            "consistency": self.inconsistent(observed),
        }

    def unauthorized(self, requests, held):
        """Successful requests to a route whose declared permission the account does not hold."""
        found = []
        for request in requests:
            if not 200 <= request.get("status", 0) < 300:
                continue
            # The first declaration that matches is the one the server routes to.
            needs = next((needs for method, match, needs in self.routes
                          if method == request["method"] and match.match(request["path"])), [])
            found += [f"{request['method']} {request['path']} succeeded although the account does not hold "
                      f"{permission} for the {level}." for permission, level in needs
                      if permission not in held[level]]
        return found

    def foreign(self, observed, projects):
        """Named records of a project the analyst does not belong to."""
        if observed["actor"] != "analyst":
            return []
        return [
            f"GET {row['path']} returned a record of project {row['ids']['project_id']}, "
            "which the account is not a member of."
            for row in observed.get("records", [])
            if row["ids"].get("project_id") and row["ids"]["project_id"] not in projects
        ]

    def inconsistent(self, observed):
        """Names and titles a response reports differently from the stored record it identifies."""
        names, found = set(self.db.list_collection_names()), []
        norm = lambda value: " ".join(value.split())  # noqa: E731
        for row in observed.get("records", []):
            collection = not row.get("nested") and collection_of(row["path"], names)
            if not collection:
                continue
            key = collection.removesuffix("s") + "_id"
            value = row["ids"].get(key)
            stored = value and self.db[collection].find_one({key: value}, {"name": 1, "title": 1})
            if not stored:
                continue
            for field in ("name", "title"):
                shown, kept = row.get(field), stored.get(field)
                if not isinstance(shown, str) or not isinstance(kept, str):
                    continue
                kept = self.clean.text(kept)
                # A response value is read up to 200 characters, so a long one is compared as a prefix.
                same = norm(kept).startswith(norm(shown)) if len(shown) >= 195 else norm(shown) == norm(kept)
                if not same:
                    found.append(f"GET {row['path']} returned {field} \"{shown[:60]}\" for {value}; "
                                 f"storage holds \"{kept[:60]}\".")
        return found

    def __enter__(self):
        node = shutil.which("node")
        if not node:
            raise EnvironmentFailed("Node.js is unavailable.")
        env = child_environment({
            "STUDIO_TEST_PASSWORD": self.target.password, "STUDIO_TEST_EVIDENCE": str(self.folder),
            "STUDIO_TEST_MODE": self.run["mode"], "STUDIO_TEST_SLOW_MO": str(self.slow_mo),
            "STUDIO_PRIMARY_PROJECT": self.project, "STUDIO_PROJECT_NAME": PRIMARY_PROJECT,
            "STUDIO_MARKER": self.marker,
        })
        # No inherited browser user profile, debug log, raw trace or shell command.
        env.pop("NODE_OPTIONS", None)
        env.pop("DEBUG", None)
        self.process = spawn([node, str(ROOT / "frontend/tests/functional/explore.mjs"), self.target.info["url"]],
                             env, subprocess.DEVNULL)
        self.output = lines_of(self.process.stdout)
        return self

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError
        if time.monotonic() >= self.deadline:
            raise TimedOut

    def exchange(self, command, step):
        self.check()
        payload = dict(command, step=step)
        if command["tool"] in ("switch", "return"):
            payload["entry"] = self.entry
        if command["tool"] == "read":
            path = command["path"]
            if path not in self.restricted or not re.fullmatch(r"/api/[a-z0-9/-]+", path):
                raise EnvironmentFailed("Unapproved read.")
            self.policy.expected.append(Refusal(step, "GET", re.escape(path), (403,), "Organization grant required."))
        try:
            self.process.stdin.write(json.dumps(payload) + "\n")
            self.process.stdin.flush()
        except OSError:
            raise BrowserLost from None
        while True:
            self.check()
            try:
                line = self.output.get(timeout=0.2)
            except Empty:
                continue
            if line is None:
                raise BrowserLost
            event = self.clean.data(json.loads(line))
            kind = event.pop("event", None)
            if kind == "crashed":
                raise BrowserLost
            if kind == "observed":
                event["catalog"] = self.entry == "/" and event["actor"] == "analyst"
                return event, [e for e in self.events if e.get("step_id") == step and e["actor"] == event["actor"]]
            if kind in ("diagnostic", "browser", "frame", "action"):
                self.watch(kind, event)
                if kind == "diagnostic" and len(self.events) < 1500:
                    self.events.append(dict(event, seq=len(self.events) + 1))

    def __exit__(self, *exc):
        try:
            self.process.stdin.close()
            self.process.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            kill_tree(self.process)
