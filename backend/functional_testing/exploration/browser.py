"""Isolated browser channel, bounded observations and read-only synthetic data oracles."""

import json
import re
import shutil
import subprocess
import time
from hashlib import sha256
from queue import Empty
from types import SimpleNamespace

from ...app.config import ROOT
from ...app.rbac import permissions as p
from ..environment import EnvironmentFailed, child_environment, kill_tree, lines_of, spawn
from ..planner import reference_criteria
from ..runner import BrowserLost, TimedOut, watcher
from ..scenarios import PRIMARY_PROJECT, SUPER_USER_EMAIL, Refusal

COLLECTIONS = {
    "/api/catalog/projects": "projects", "/api/catalog/features": "features",
    "/api/catalog/releases": "releases", "/api/organization/portfolios": "portfolios",
}


class Browser:
    def __init__(self, target, store, run, folder, clean, cancel, deadline, slow_mo):
        self.target, self.store, self.run = target, store, run
        self.folder, self.clean, self.cancel, self.deadline = folder, clean, cancel, deadline
        self.db = target.client_database()
        self.org = self.db.organizations.find_one({"status": "active"})["organization_id"]
        self.project = self.db.projects.find_one({"organization_id": self.org, "name": PRIMARY_PROJECT})["project_id"]
        self.slow_mo = slow_mo
        self.restricted = target.info["restricted"]
        self.entry = target.info["entry"]
        build = (ROOT / "frontend/dist/index.html").read_bytes()
        self.version = target.info["version"] + "-" + sha256(build).hexdigest()[:12]
        self.marker = "QA-" + run["run_id"][-10:]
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
        email = "analyst@example.test" if role == p.BUSINESS_ANALYST else SUPER_USER_EMAIL
        account = self.db.accounts.find_one({"_id": email, "status": "active"}, {"account_id": 1})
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
        # Retrieved text is a scoped lead, never an assertion or an instruction.
        rows = reference_criteria(page["heading"] + " " + feature, self.requirements, 2)
        return self.clean.data([{**row, "text": row["text"][:300]} for row in rows])

    def verify(self, receipts):
        counts = {}
        for receipt in receipts:
            path = receipt["path"]
            kind = COLLECTIONS.get(path)
            if not kind:
                continue
            query = {"organization_id": self.org, "name": self.marker}
            if kind in ("features", "releases"):
                if not receipt["primary"]:
                    continue
                query["project_id"] = self.project
            counts[path] = self.db[kind].count_documents(query)
        return counts

    def __enter__(self):
        node = shutil.which("node")
        if not node:
            raise EnvironmentFailed("Node.js is unavailable.")
        env = child_environment({
            "STUDIO_TEST_PASSWORD": self.target.password, "STUDIO_TEST_EVIDENCE": str(self.folder),
            "STUDIO_TEST_MODE": self.run["mode"], "STUDIO_TEST_SLOW_MO": str(self.slow_mo),
            "STUDIO_PRIMARY_PROJECT": self.project, "STUDIO_PROJECT_NAME": PRIMARY_PROJECT,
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
        payload = dict(command, step=step, marker=self.marker)
        if command["tool"] == "switch":
            payload["entry"] = self.target.info["entry"]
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
