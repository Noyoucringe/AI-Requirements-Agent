"""The browser channel for an authorized test application.

The explorer sees this as it sees the disposable copy: observations in, one validated command out. What differs is
what can be known. There is no database to read, so a verdict rests on what the browser saw and what the page's
own requests returned, never on stored records. The account's credentials reach the browser process through its
environment and nowhere else.
"""

import json
import re
from datetime import date
from hashlib import sha256
from types import SimpleNamespace

from ..driven.runner import Driven
from ..exploration.browser import Channel
from ..exploration.rules import DESTRUCTIVE
from ..runner import watcher
from .config import fingerprint


def in_scope(prefixes):
    """A test of a path against the parts of the application a run may visit."""
    cleaned = [p.rstrip("/") for p in prefixes]

    def allowed(path):
        path = path.split("#")[0].split("?")[0]
        return not cleaned or any(path == p or path.startswith(p + "/") or (p == "" and path == "/") for p in cleaned)

    return allowed


class ExternalBrowser(Channel):
    roles = ("tester",)
    grace = 25

    def __init__(self, environment, requirements, store, run, folder, clean, cancel, deadline, slow_mo, *,
                 policy, pins, addresses, credentials=None, embedder=None):
        self.environment_row, self.run, self.folder = environment, run, folder
        self.clean, self.cancel, self.deadline, self.slow_mo = clean, cancel, deadline, slow_mo
        self.policy_rules, self.pins, self.addresses, self.credentials = policy, pins, list(addresses), credentials
        self.restricted, self.routes = {}, []
        self.entry = environment["start_path"]
        self.in_scope = in_scope(environment["scope"]["paths"])
        self.version = f"{environment['name']} · settings {fingerprint(environment)[:12]}"
        self.marker = "qa-" + re.sub(r"[^a-z0-9]", "", run["run_id"].lower())[-8:]
        self.mark = re.compile(re.escape(self.marker) + r"-\d+")
        self.events = []
        self.policy = SimpleNamespace(expected=[])
        self.watch = watcher(store, run["run_id"], clean, self.policy)
        # Approved requirements of the environment's project, read for an account that may read them.
        self.requirements = list(requirements)
        self.embedder, self.grounder = embedder, None
        reference = environment["reference"]
        today = date.fromisoformat(reference["date"]) if reference.get("date") else None
        self.driven = Driven(self.requirements, today=today, tables=reference.get("tables", ()),
                             writes=bool(environment["allowed_writes"]), files=True)

    def permits(self, option, page):
        """An authorized application is not ours to tidy: removing something is tried only on a row that holds a
        value this run created, so that data which was already there is never touched."""
        if option["tool"] in ("click", "submit") and DESTRUCTIVE.search(option.get("name", "")):
            item = next((c for c in page["controls"] if c["index"] == option["args"].get("index")), None)
            context = (item or {}).get("row") or (item or {}).get("context", "")
            return bool(context) and (self.marker in context or any(v in context for v in self.driven.created))
        return True

    def may_read(self, actor):
        return True  # the requirements were read for the person who started the session, in its project

    def stored(self):
        return {}, "", set()

    def facts(self, observed, events, before):
        """What one action did, as far as a browser can tell: the page's own requests and what they returned."""
        writes = observed.get("writes", [])
        return {"writes": writes, "marks": {}, "changed": False, "permission": [], "scope": [], "consistency": [],
                "affordance": self.offered(writes)}

    @staticmethod
    def offered(writes):
        """Changes the page asked for that the server refused as forbidden: the page offered what the account may
        not do."""
        return [f"The page offered an action, but {w['method']} {w['path']} returned HTTP 403: "
                "the server refused it for this account." for w in writes if w.get("status") == 403]

    def environment(self):
        row = self.environment_row
        auth = row["auth"]
        external = {
            "origins": sorted(self.policy_rules.origins), "pins": self.pins, "addresses": self.addresses,
            "writes": row["allowed_writes"], "paths": row["scope"]["paths"], "entry": row["start_path"],
            "mask_personal": True,
            "auth": {"method": auth["method"], "login": auth.get("login_path"), "user_label": auth.get("user_label"),
                     "secret_label": auth.get("secret_label"), "submit_label": auth.get("submit_label")},
        }
        env = {
            "STUDIO_TEST_EVIDENCE": str(self.folder), "STUDIO_TEST_MODE": self.run["mode"],
            "STUDIO_TEST_SLOW_MO": str(self.slow_mo), "STUDIO_MARKER": self.marker, "STUDIO_FILES": "1",
            "STUDIO_EXTERNAL": json.dumps(external), "STUDIO_DEVICE": getattr(self, "device", "desktop"),
        }
        if self.credentials and auth["method"] != "none":
            env["STUDIO_EXTERNAL_USER"], env["STUDIO_EXTERNAL_SECRET"] = self.credentials
        if row["evidence"]["video"]:
            env["STUDIO_VIDEO_DIR"] = str(self.folder / "video")
        if row["evidence"]["trace"]:
            env["STUDIO_TRACE"] = str(self.folder / "trace-raw.zip")
        return env

    def address(self):
        return self.environment_row["base_url"]

    @property
    def build(self):
        return sha256(self.version.encode()).hexdigest()[:12]
