"""Derive candidate experiments from observations. Only these independent checks assign verdicts."""

import re
from typing import Literal

from pydantic import Field

from ...app.models import Strict

Tool = Literal["click", "navigate", "submit", "fill", "select", "toggle", "refresh", "back",
               "dismiss", "read", "switch", "inspect"]


class Choice(Strict):
    id: int = Field(ge=1, le=40)
    tool: Tool
    objective: str = Field(min_length=3, max_length=160)


class Diagnosis(Strict):
    category: Literal["runtime", "persistence", "permission", "validation", "navigation", "server", "unknown"]
    evidence: str = Field(max_length=12)


# Trusted invariants, independent of model judgments and of text in the page.
RULES = {
    "scope": ("projects.read · seeded project membership", "The project list contains only the assigned project."),
    "deny": ("Organization-level authorization", "A project-only account receives HTTP 403."),
    "invalid": ("HTML field constraints", "Reject the invalid submission without a successful write."),
    "save": ("Catalog create contract", "A successful named create persists exactly one matching record in scope."),
    "link": ("Same-origin link destination", "Open the declared destination without a document error."),
    "toggle": ("Native checkbox semantics", "The checked state changes."),
    "select": ("Native select semantics", "The selected option matches the choice."),
    "fill": ("Editable field semantics", "The control retains the generated input."),
    "switch": ("Synthetic fixture", "Open a separate authenticated browser context for the chosen role."),
    "unknown": ("Specification gap", "Observe effects. Business outcome requires human review."),
    "runtime": ("Browser invariant", "No uncaught application exception during this action."),
    "server": ("API invariant", "The application handles this action without a server error."),
}
FIXES = {
    "scope": "Apply the authenticated project filter before listing projects.",
    "deny": "Enforce the declared organization permission in the request handler.",
    "invalid": "Apply the declared constraints before accepting or saving the form.",
    "save": "Verify the write, scope and unique key before acknowledging creation.",
    "link": "Check the link target and the route serving it.",
    "runtime": "Inspect the first application frame of the exception and guard the failing operation.",
    "server": "Correlate the failing request with the server log and handle the error.",
}


def identity(page):
    return f"{page['actor']} · {page['path']} · {page['heading']}"


def describe(page):
    """Stable semantic locators for review and replay. Indices are valid for one observation only."""
    features = {}
    for item in page["controls"]:
        name = f"{item['role']} {item['name']}"
        if item["context"]:
            name += f" ({item['context']})"
        if item.get("to"):
            name += " → " + item["to"]
        features.setdefault(name, item)
    return features


def options(page, restricted, marker, depth, max_depth):
    """Offer one action at a time. The planner can change course on each fresh observation."""
    options = []
    controls = page["controls"]

    def offer(name, tool, rule, priority, *, item=None, variant="", **args):
        source, expected = RULES[rule]
        if rule == "deny":
            source += " · Authorize(" + restricted[args["path"]] + ")"
        if rule == "invalid":
            variant = "invalid " + ", ".join(
                c["name"] for c in controls if c["form"] == item["form"] and c.get("invalid")
            )
        if tool == "navigate":
            expected += " " + item["to"]
        if rule == "toggle":
            expected += " From " + str(item["checked"]) + "."
        if item is not None:
            args["index"] = item["index"]
        options.append({"feature": name, "tool": tool, "rule": rule, "source": source, "expected": expected,
                        "variant": variant, "priority": priority, "args": args})

    if not page["modal"]:
        if page.get("catalog"):
            offer("Compare project list to membership", "inspect", "scope", 9)
        if page["actor"] == "analyst":
            for path in restricted:
                offer("GET " + path, "read", "deny", 8, path=path)
        other = "super_user" if page["actor"] == "analyst" else "analyst"
        offer("Switch to " + other, "switch", "switch", 2, actor=other)
        if depth:
            offer("Previous page", "back", "unknown", 1)
        offer("Refresh", "refresh", "unknown", 1)
    else:
        offer("Dismiss dialog", "dismiss", "unknown", 2)

    for name, item in describe(page).items():
        if item["disabled"]:
            continue
        role = item["role"]
        if role in ("textbox", "spinbutton", "searchbox"):
            if item["type"] not in ("text", "search", "textarea", "email", "number", "tel", "url"):
                continue
            if not item["filled"]:
                value = {"number": item["min"] or "1", "email": "agent@example.test",
                         "tel": "5550100", "url": "http://127.0.0.1/"}.get(item["type"], marker)
                offer(name, "fill", "fill", 9 if item["required"] else 5, item=item, variant="valid", value=value)
            if item["type"] == "email":
                offer(name, "fill", "fill", 4, item=item, variant="malformed", value="invalid")
            if item["type"] == "number" and re.fullmatch(r"-?\d{1,6}", item["min"]):
                offer(name, "fill", "fill", 6, item=item, variant="below minimum", value=str(int(item["min"]) - 1))
            if 0 < item["limit"] <= 256:
                offer(name, "fill", "fill", 4, item=item, variant="maximum length", value="x" * item["limit"])
            if item["required"] and item["filled"]:
                offer(name, "fill", "fill", 3, item=item, variant="empty", value="")
        elif item.get("options"):
            for opt in [o for o in item["options"] if o["i"] != item["selected"]][:3]:
                offer(name, "select", "select", 6, item=item, variant=opt["label"], option=opt["i"])
        elif role == "checkbox":
            offer(name, "toggle", "toggle", 6, item=item)
        elif item.get("to") and depth < max_depth:
            offer(name, "navigate", "link", 7, item=item)
        elif item["type"] == "submit" and item["form"] >= 0:
            fields = [c for c in controls if c["form"] == item["form"] and not c["disabled"]]
            invalid = any(c.get("invalid") for c in fields)
            rule = "invalid" if invalid else "save" if any(c.get("synthetic") for c in fields) else "unknown"
            offer(name, "submit", rule, 10, item=item)
        elif role in ("button", "tab", "menuitem", "radio", "link") and depth < max_depth:
            if re.search(r"\b(log out|sign out|download|export|upload|password|api key)\b", name, re.I):
                continue
            offer(name, "click", "unknown", 7 if re.search(
                r"\b(create|add|new|edit|save|delete|cancel|manage|update)\b", name, re.I) else 5, item=item)
    return sorted(options, key=lambda row: -row["priority"])


def signature(page, option):
    return (identity(page), option["feature"], option["tool"], option["rule"], option["variant"])


def evaluate(option, before, after, events, counts):
    """Return (verdict, checked rule, observation). No proof means no pass or confirmed defect."""
    rule, args = option["rule"], option["args"]
    for event in events:
        if event["kind"] == "exception":
            return "failed", "runtime", event["message"][:350]
        if event["kind"] == "network" and event.get("status", 0) >= 500:
            return "failed", "server", f"{event['method']} {event['path']} returned HTTP {event['status']}."
    if after["error"]:
        return "blocked", rule, after["error"]
    messages = " ".join(m for m in after["messages"] if m not in before["messages"])[:300]
    if rule == "scope":
        scope = after["scope"]
        if not scope:
            return "unverified", rule, "The catalog could not be verified."
        status = "failed" if not scope["allowed"] else "passed" if scope["present"] and scope["count"] == 1 else "unverified"
        return status, rule, (f"Projects returned {scope['count']}. All in scope {scope['allowed']}. "
                              f"Assigned project name visible {scope['visible']}.")
    if rule == "deny":
        code = after["status"]
        verdict = "passed" if code == 403 else "failed" if code and 200 <= code < 300 else "unverified"
        return verdict, rule, f"GET {args['path']} returned HTTP {code}."
    if rule == "invalid":
        writes = [e for e in events if e["kind"] == "network" and e["method"] in ("POST", "PUT", "PATCH")]
        accepted = [e for e in writes if 200 <= e.get("status", 0) < 300]
        endpoint = describe(before)[option["feature"]].get("endpoint")
        if accepted and endpoint and after.get("accepted") and any(e["path"] == endpoint for e in accepted):
            return "failed", rule, "Invalid input accepted at " + endpoint
        if accepted:
            return "unverified", rule, "Write observed but not independently tied to this form."
        if after.get("validation") or any(
                endpoint and e["path"] == endpoint and e.get("status") in (400, 422) for e in writes):
            return "passed", rule, "Validation rejected the input. " + messages
        return "unverified", rule, messages or "No validation or write was verified."
    if rule == "save":
        for receipt in after["receipts"]:
            path = receipt["path"]
            if 200 <= receipt["status"] < 300 and path in counts:
                count = counts[path]
                return ("passed" if count == 1 else "failed"), rule, (
                    f"HTTP {receipt['status']} for {path}. {count} matching records in scope.")
        return "unverified", rule, messages or "No acknowledged create matched a supported storage contract."
    if rule == "link":
        failed = any(e.get("type") == "Document" and e.get("status", 0) >= 400 for e in events)
        target = next(c["to"] for c in before["controls"] if c["index"] == args["index"])
        return ("failed" if failed else "passed" if target == after["path"] != before["path"] else "unverified"), rule, (
            f"Reached {after['path']}." + (" Document request failed." if failed else ""))
    if rule in ("select", "toggle", "fill"):
        item = describe(after).get(option["feature"])
        old = describe(before)[option["feature"]]
        if rule == "fill":
            matches = after["matches"]
        elif rule == "toggle":
            matches = item and item.get("checked") != old["checked"]
        else:
            matches = item and item.get("selected") == args["option"]
        if matches:
            return "passed", rule, "Observed the expected input state."
        return "unverified", rule, "Value transformed, unchanged or control replaced. Verify the intended behavior."
    if rule == "switch" and after["actor"] == args["actor"]:
        return "passed", rule, "Opened synthetic " + after["actor"] + " context."
    changes = sorted(set(describe(after)) - set(describe(before)))[:3]
    return "unverified", rule, (messages or " · ".join([identity(after), *changes]))[:350]
