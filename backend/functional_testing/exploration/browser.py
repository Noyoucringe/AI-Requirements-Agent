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
from ..driven.runner import Driven
from ..environment import EnvironmentFailed, child_environment, kill_tree, lines_of, spawn
from ..grounding import Grounder, outcome_texts, split_feature
from ..runner import BrowserLost, TimedOut, watcher
from ..scenarios import PRIMARY_PROJECT, SUPER_USER_EMAIL, Refusal
from .rules import describe, succeeded

# Collections holding bookkeeping or copies of what happened, not the application's records.
BOOKKEEPING = re.compile(r"^(audit_logs|auth_sessions|counters|schema_metadata|spend_ledger|notifications|"
                         r"llm_requests|requirement_revisions|deletions|system\..*)$")
ACCOUNTS = {"analyst": "analyst@example.test", "super_user": SUPER_USER_EMAIL}
FIELDS = ("textbox", "combobox", "spinbutton", "searchbox", "checkbox", "radio")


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


class Channel:
    """A browser process driven one validated command at a time, and the approved requirements of the project
    a run is for. What the application under test is, and what can be read about it, is up to the subclass."""

    script = "frontend/tests/functional/explore.mjs"

    def may_read(self, actor):
        raise NotImplementedError

    def environment(self):
        """What the browser process is told. Nothing else of this server's environment reaches it."""
        raise NotImplementedError

    def address(self):
        raise NotImplementedError

    @staticmethod
    def scene(page, item):
        """What surrounds a control: the page or dialog heading and the labels of its form's fields."""
        form = item["form"] if item else -1
        fields = [c["name"] for c in page["controls"] if c["role"] in FIELDS and (form < 0 or c["form"] == form)]
        return " ".join([page["heading"], *fields[:12]])

    def references(self, page, feature):
        """The approved criteria that apply to one control, each with the signals that attached it.

        Retrieved text is a scoped lead. It becomes an expectation only through a verbatim quote, and only
        for a control whose own subject it concerns.
        """
        if not self.may_read(page["actor"]):
            return []
        if self.grounder is None:
            self.grounder = Grounder(self.requirements, self.embedder)
        name, context = split_feature(feature)
        rows = self.grounder.ground(name, context, self.scene(page, describe(page).get(feature)), 3)
        # The outcomes a criterion states are read from all of it, however much of it is kept.
        return self.clean.data([{**row, "text": row["text"][:300], "outcomes": outcome_texts(row["text"])}
                                for row in rows])

    def page_references(self, page, features, limit=4):
        """The criteria that apply to any of these controls, each with the controls it applies to."""
        found = {}
        for feature in features:
            for row in self.references(page, feature):
                found.setdefault((row["requirement_id"], row["ref"]), {**row, "applies_to": []})["applies_to"].append(feature)
        return list(found.values())[:limit]

    def __enter__(self):
        node = shutil.which("node")
        if not node:
            raise EnvironmentFailed("Node.js is unavailable.")
        env = child_environment(self.environment())
        # No inherited browser user profile, debug log, raw trace or shell command.
        env.pop("NODE_OPTIONS", None)
        env.pop("DEBUG", None)
        # What the driver says about itself stays beside the evidence while the run lasts, and is discarded with
        # everything that is not a screenshot when it ends.
        self.driver_log = open(self.folder / "driver.log", "ab")  # noqa: SIM115
        self.process = spawn([node, str(ROOT / self.script), self.address()], env, self.driver_log)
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
            self.process.wait(getattr(self, "grace", 5))
        except (OSError, subprocess.TimeoutExpired):
            kill_tree(self.process)
        finally:
            self.driver_log.close()


class Browser(Channel):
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
        # Only the approved revision of a requirement of this project is authoritative.
        self.requirements = list(self.db.requirements.find(
            {"organization_id": self.org, "project_id": self.project, "status": "approved"},
            {"_id": 0, "requirement_id": 1, "title": 1, "version": 1, "status": 1,
             "template.criteria": 1, "template.functional": 1, "template.workflow": 1,
             "template.business.constraints": 1, "acceptance_criteria": 1},
        ).limit(100))
        self.embedder, self.grounder, self.readable = None, None, {}
        # What the approved revisions say about how values are accepted, refused and derived. It is read only
        # for accounts that may read requirements, like every other use of them.
        self.roles = tuple(ACCOUNTS)
        self.driven = Driven(self.requirements if self.may_read("analyst") or self.may_read("super_user") else [])

    def may_read(self, actor):
        """Whether the synthetic account holds ``requirements.read``, checked once for each account."""
        if actor not in self.readable:
            role = p.BUSINESS_ANALYST if actor == "analyst" else p.SUPER_USER
            scope = p.PROJECT if role == p.BUSINESS_ANALYST else p.ORGANIZATION
            account = self.db.accounts.find_one({"_id": ACCOUNTS[actor], "status": "active"}, {"account_id": 1})
            grant = account and self.db.memberships.find_one({
                "account_id": account["account_id"], "organization_id": self.org, "role_id": role,
                "scope_type": scope, "scope_id": self.project if scope == p.PROJECT else self.org,
                "current": True, "status": "active",
            })
            self.readable[actor] = bool(grant) and "requirements.read" in p.effective(
                role, scope, grant.get("permissions") or (), grant.get("restricted_permissions") or ())
        return self.readable[actor]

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
            "affordance": self.offered(writes, grants),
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

    def offered(self, writes, held):
        """Changes the page asked for that the server refused as forbidden. The page offered an action the
        account may not perform. A route that declares its permission names the one the account lacks; one that
        checks inside its handler (a creation by kind, a decision by outcome) is refused all the same."""
        found = []
        for write in writes:
            if write.get("status") != 403:
                continue
            needs = next((needs for method, match, needs in self.routes
                          if method == write["method"] and match.match(write["path"])), [])
            missing = sorted({permission for permission, level in needs if permission not in held[level]})
            cause = f"the account does not hold {', '.join(missing)}" if missing else "the server refused it for this account"
            found.append(f"The page offered an action, but {write['method']} {write['path']} returned HTTP 403: {cause}.")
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

    def environment(self):
        return {
            "STUDIO_TEST_PASSWORD": self.target.password, "STUDIO_TEST_EVIDENCE": str(self.folder),
            "STUDIO_TEST_MODE": self.run["mode"], "STUDIO_TEST_SLOW_MO": str(self.slow_mo),
            "STUDIO_PRIMARY_PROJECT": self.project, "STUDIO_PROJECT_NAME": PRIMARY_PROJECT,
            "STUDIO_MARKER": self.marker, "STUDIO_DEVICE": getattr(self, "device", "desktop"),
        }

    def address(self):
        return self.target.info["url"]

