"""What the explorer owes the approved requirements: the cases a page calls for, their order, and what a case
needs on screen before it can run. The explorer takes these steps itself, so none needs a model request.

Nothing here names a product, a field or a limit. The cases come from the rules approved requirements state
(``constraints.extract``), laid over the controls the page actually has (``cases.build``).
"""

import re
from collections import defaultdict
from datetime import date, timedelta

from ..exploration.rules import ENTRY, PLACEHOLDER, RULES, STATED, identity
from . import cases as cs
from .constraints import clauses, extract
from .oracle import shown

NO_RULE = "States no measurable input rule, so no case can be made from it. A person or a scenario has to judge it."
NO_FIELD = "No page reached has a field this criterion names."


def reference(source):
    """A requirement, criterion and revision as people read them."""
    return f"{source['requirement_id']} {source['ref']} v{source['version']}" if source["requirement_id"] else "the page's own constraint"


def expected(case):
    """What the case must show, in words fixed before it runs."""
    expect, quote = case["expect"], f"{reference(case['source'])}: \"{case['clause'][:160]}\""
    what = shown(case["value"]) if case["value"] != "" else "An empty value"
    if expect["outcome"] == "reject":
        message = f" with the message \"{expect['message']}\"" if expect["message"] else ""
        return f"{what} is refused{message}. {quote}"
    if expect["outcome"] == "derive":
        return f"{what} gives \"{expect['derived']['label']}\". {quote}"
    if expect.get("fills") is not None:
        filled = ", ".join(f"{name.split(' ', 1)[-1]} \"{value}\"" for name, value in expect["fills"].items())
        return f"{what} fills {filled}. {quote}"
    if expect.get("stale") is not None:
        names = ", ".join(name.split(" ", 1)[-1] for name in expect["stale"])
        return f"{what}, after a value that filled them, leaves nothing of that fill in {names}. {quote}"
    return f"{what} is accepted. {quote}"


def by_label(label):
    """A value that suits what a field is called, for a field no requirement says anything about."""
    words = set(re.findall(r"[a-z]+", label.lower()))
    if words & {"email", "mail"}:
        return cs.VALID_EMAIL
    if words & {"phone", "mobile", "telephone", "tel"}:
        return "5550100"
    if words & {"zip", "postcode", "postal"}:
        return "12345"
    return "Testing"


class Driven:
    def __init__(self, requirements, *, today=None, tables=(), writes=True, files=False):
        self.requirements = list(requirements)
        self.today = today or date.today()
        self.tables, self.writes, self.files = tuple(tables), bool(writes), bool(files)
        self.rules = [rule for requirement in self.requirements for rule in extract(requirement)]
        self.created = set()  # values this run sent to the application
        self.finished = {}  # case id -> the test that judged it
        self.tainted = set()  # (page, feature): a value a rule refuses was left in the field
        self.seen = {}  # (page, feature): what the fields a valid value fills showed
        self.cases = {}  # every case any page called for, by id

    def offer(self, page, again=False):
        """The cases this page's fields call for as options the explorer can take, the values that keep its forms
        valid, and the fields the cases cover."""
        controls = {cs.feature_of(c): c for c in page["controls"]}
        per = cs.rules_by_feature(self.rules, page)
        covered = {controls[feature]["index"] for feature in per if feature in controls}
        built = cs.build(self.rules, page, self.today, self.tables)
        options = []
        for position, case in enumerate(built):
            self.cases[case["id"]] = case
            control = controls.get(case["feature"])
            if control is None:
                continue
            covered.add(control["index"])
            if case["expect"]["outcome"] == "blocked" or (case["id"] in self.finished and not again):
                continue
            if option := self.option(page, case, control, controls, 1000 - position):
                options.append(option)
        samples, free = {}, {}
        for feature, found in per.items():
            control = controls.get(feature)
            if (control and not control["disabled"] and not control.get("filled")
                    and (sample := cs.valid_sample(control, found, self.today))):
                samples[control["index"]] = sample
                if all(rule["kind"].endswith("_length") for rule in found):
                    free[control["index"]] = cs.limits(found)
        return {"options": options, "samples": samples, "covered": covered, "free": free}

    def option(self, page, case, control, controls, priority):
        """The case as an action the explorer can run: type or attach, leave the field, and send the form only
        where nothing at the field settled it and the environment allows a submission."""
        expect = case["expect"]
        tool = "upload" if case.get("file") else "try"
        if tool == "try" and len(case["value"]) > 300:
            return None
        if tool == "upload" and not self.files:
            return None
        args = {"index": control["index"], **({"value": case["value"]} if tool == "try" else {"file": case["file"]})}
        watched = ([expect["derived"]["output"]] if expect["outcome"] == "derive" and expect["derived"]["output"]
                   else list(expect.get("fills") or expect.get("stale") or []))
        if indices := [controls[name]["index"] for name in watched if name in controls]:
            args["watch"] = indices
        submit = cs.submit_control(page, control) if self.writes else None
        if submit and expect["outcome"] == "reject":
            args["send"] = {"index": submit["index"], "when": "quiet"}
        return {
            "feature": case["feature"], "tool": tool, "rule": "input", "source": reference(case["source"]),
            "expected": expected(case), "variant": f"{case['tag']}·{case['id'][:5]}", "priority": priority, "args": args,
            "tier": STATED,
            "once": False, "name": control["name"], "chrome": False, "case": case,
        }

    def prepare(self, page, choices, option):
        """The step a case needs first, or None: a field of its form that still holds a value a rule refuses gets
        a valid one back, and a field the form requires gets a value. Otherwise a refusal could not be told from
        the refusal of another field."""
        controls = {c["index"]: c for c in page["controls"]}
        control = controls[option["args"]["index"]]
        here = identity(page)
        per = cs.rules_by_feature(self.rules, page)

        def same(other):
            return other["form"] == control["form"] if control["form"] >= 0 else other.get("context") == control.get("context")

        for other in page["controls"]:
            feature = cs.feature_of(other)
            if other["index"] == control["index"] or not same(other) or (here, feature) not in self.tainted:
                continue
            if not other.get("filled"):  # the form was reset since
                self.tainted.discard((here, feature))
            elif sample := cs.valid_sample(other, per.get(feature, []), self.today):
                return {"feature": feature, "tool": "fill", "rule": "fill", "source": RULES["fill"][0],
                        "expected": "The field holds a valid value again.", "variant": "restore", "priority": 1,
                        "args": {"index": other["index"], "value": sample}, "tier": ENTRY, "once": False,
                        "name": other["name"], "chrome": False, "restores": (here, feature)}
        if option["args"].get("send"):
            # The form is about to be sent: every other field is complete, so that a refusal is the refusal of
            # this value and not of an empty neighbour. A page that is built again after a send is empty again.
            for other in page["controls"]:
                if other["index"] == control["index"] or not same(other) or other["disabled"]:
                    continue
                if step := self.companion(other, per.get(cs.feature_of(other), [])):
                    return step
        for entry in choices:
            target = controls.get(entry["args"].get("index"))
            if (entry["tool"] in ("fill", "select") and entry["tier"] == ENTRY and target and same(target)
                    and target["index"] != control["index"]):
                return entry
        return None

    def companion(self, other, found):
        """The step that completes one empty field of the form a case is about to send, or None."""
        name = other["name"]
        if other["role"] in cs.EDITABLE and other.get("type") in ("text", "search", "textarea", "email", "number", "tel", "url", "date") \
                and not other.get("filled"):
            value = cs.valid_sample(other, found, self.today) or {
                "number": other.get("min") or "1", "email": cs.VALID_EMAIL, "tel": "5550100", "url": "http://127.0.0.1/",
                "date": (self.today + timedelta(days=1)).isoformat()}.get(other["type"]) or by_label(name)
            return {"feature": cs.feature_of(other), "tool": "fill", "rule": "fill", "source": RULES["fill"][0],
                    "expected": "The field holds a valid value.", "variant": "companion", "priority": 1,
                    "args": {"index": other["index"], "value": value}, "tier": ENTRY, "once": False,
                    "name": name, "chrome": False}
        if other.get("options") and PLACEHOLDER.match(other.get("current", "")):
            choice = next((o for o in other["options"] if o["i"] != other.get("selected")), None)
            if choice is not None:
                return {"feature": cs.feature_of(other), "tool": "select", "rule": "select", "source": RULES["select"][0],
                        "expected": "A value is chosen.", "variant": "companion", "priority": 1,
                        "args": {"index": other["index"], "option": choice["i"]}, "tier": ENTRY, "once": False,
                        "name": name, "chrome": False}
        return None

    def restored(self, option):
        self.tainted.discard(option.get("restores"))

    def finish(self, page, case, test_id, status, trial=None):
        """A case has its verdict. A value a rule refuses is left in the field until it is put right."""
        self.finished[case["id"]] = {"test": test_id, "status": status}
        if trial and trial.get("attempted") and len(str(trial.get("typed") or "")) >= 2:
            self.created.add(str(trial["typed"]))  # what this run put into the application, to find its rows again
        key, expect = (identity(page), case["feature"]), case["expect"]
        if expect["outcome"] == "reject" or expect.get("stale") is not None:
            self.tainted.add(key)
        else:
            self.tainted.discard(key)
        if expect.get("fills") is not None and trial:
            self.seen[key] = trial.get("watched", {})

    def coverage(self, tests):
        """Each approved criterion and what the run did about it, with the reason where it did nothing."""
        judged = defaultdict(list)
        for test in tests:
            if test.get("kind", "test") == "test" and test.get("requirement"):
                judged[(test["requirement"]["requirement_id"], test["requirement"]["ref"])].append(test)
        made = defaultdict(list)
        for case in self.cases.values():
            made[(case["source"]["requirement_id"], case["source"]["ref"])].append(case)
        rows = []
        for requirement in self.requirements:
            rules_of = defaultdict(int)
            for rule in self.rules:
                if rule["source"]["requirement_id"] == requirement["requirement_id"]:
                    rules_of[rule["source"]["ref"]] += 1
            for ref, text in clauses(requirement):
                key = (requirement["requirement_id"], ref)
                done, planned = judged.get(key, []), made.get(key, [])
                count = {name: sum(t["status"] == name for t in done) for name in ("passed", "failed", "unverified", "blocked")}
                blocked = [c for c in planned if c["expect"]["outcome"] == "blocked"]
                waiting = [c for c in planned if c["id"] not in self.finished and c["expect"]["outcome"] != "blocked"]
                if not rules_of[ref]:
                    status, reason = "untested", NO_RULE
                elif not planned:
                    status, reason = "untested", NO_FIELD
                elif not done and not waiting:
                    status, reason = "untested", blocked[0]["blocked"] if blocked else NO_FIELD
                elif waiting or blocked:
                    status = "partial"
                    reason = (blocked[0]["blocked"] if blocked else f"{len(waiting)} of {len(planned)} cases were not reached.")
                else:
                    status, reason = "tested", ""
                rows.append({
                    "requirement_id": requirement["requirement_id"], "version": requirement.get("version", 1),
                    "title": requirement.get("title", ""), "ref": ref, "text": text[:200], "rules": rules_of[ref],
                    "tests": [t["id"] for t in done], "status": status, "reason": reason, **count,
                })
        return rows
