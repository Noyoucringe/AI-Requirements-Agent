"""Derive candidate experiments from observations. Only these checks assign verdicts.

A verdict rests on evidence the model did not produce: the page's declared field constraints, the
permissions declared on the server's routes, the synthetic account's memberships, the documents in
the disposable database, the write requests an action sent and browser errors. The model chooses
what to try, and may quote an approved criterion as a further expectation. It never decides a verdict.

Nothing here names a screen, a field or an endpoint of any application.
"""

import re
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from ...app.models import Strict

Tool = Literal["click", "navigate", "submit", "fill", "select", "toggle", "refresh", "back",
               "dismiss", "read", "switch", "inspect", "return"]


class Expectation(Strict):
    """What a quoted approved criterion says should be visible. Code checks the quote and the screen."""

    ref: int = Field(ge=1, le=6)
    quote: str = Field(min_length=3, max_length=240)
    text: str = Field(min_length=1, max_length=80)


class Choice(Strict):
    id: int = Field(ge=1, le=40)
    tool: Tool
    objective: str = Field(min_length=3, max_length=160)
    expect: Expectation | None = None

    # The id and tool stay strict. A long objective or a badly formed quote is not worth losing a reply over.
    @field_validator("objective", mode="before")
    @classmethod
    def brief(cls, value):
        return value[:160] if isinstance(value, str) else value

    @field_validator("expect", mode="wrap")
    @classmethod
    def usable(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            return None


class Plan(Strict):
    """A short ordered plan for the page in view. A badly formed step does not lose the others."""

    steps: list[Choice] = Field(min_length=1, max_length=6)

    @model_validator(mode="before")
    @classmethod
    def usable_steps(cls, value):
        rows = value.get("steps", [value]) if isinstance(value, dict) else []  # one choice is a plan of one
        kept = []
        for row in rows if isinstance(rows, list) else []:
            try:
                kept.append(Choice.model_validate(row))
            except ValidationError:
                pass
        return {"steps": kept[:6]}


class Diagnosis(Strict):
    category: Literal["runtime", "persistence", "permission", "validation", "navigation", "server", "unknown"]
    evidence: str = Field(max_length=12)


# What the worker establishes outside the browser, from permission, scope and storage records.
VIOLATIONS = ("permission", "scope", "consistency", "affordance")

# Trusted invariants, independent of model judgments and of text in the page.
RULES = {
    "permission": ("Permission declared on the route", "An account without the permission is refused."),
    "scope": ("Project membership", "Only records of the account's own projects are returned."),
    "consistency": ("Stored data", "Data returned by the application matches what it stored."),
    "persist": ("Acknowledged write", "A value the application says it saved is stored."),
    "duplicate": ("Acknowledged write", "One submission creates one record."),
    "phantom": ("Success message", "Success is reported only after the change was sent to the server."),
    "rejected": ("Success message", "A change the server refused is not reported as successful."),
    "requirement": ("Approved criterion", "The quoted outcome is visible after the action."),
    "affordance": ("Offered action", "An action the page offers to an account is one the account may perform."),
    "deny": ("Organization-level authorization", "A project-only account receives HTTP 403."),
    "invalid": ("HTML field constraints", "An invalid submission is rejected without a successful write."),
    "save": ("Form submission", "A submitted value is stored exactly once and reported truthfully."),
    "link": ("Same-origin link destination", "Open the declared destination without a document error."),
    "toggle": ("Native checkbox semantics", "The checked state changes."),
    "select": ("Native select semantics", "The selected option matches the choice."),
    "fill": ("Editable field semantics", "The control retains the generated input."),
    "switch": ("Synthetic fixture", "Open a separate authenticated browser context for the chosen role."),
    "return": ("Previously observed page", "The page seen earlier opens again."),
    "input": ("Approved requirement", "A value is accepted or refused as the approved requirement states."),
    "unknown": ("Specification gap", "Observe effects. Business outcome requires human review."),
    "arithmetic": ("Totals", "A total is the sum of the lines it totals."),
    "smoke": ("Smoke case", "Every step and expectation of an approved smoke case holds."),
    "layout": ("Responsive layout", "A page fits the width of the screen it is shown on."),
    "removal": ("Removal", "A record the application says it removed is no longer listed."),
    "unsaved": ("Saved record", "A record the application says it saved is listed where such records are listed."),
    "runtime": ("Browser invariant", "No uncaught application exception during this action."),
    "server": ("API invariant", "The application handles this action without a server error."),
}
FIXES = {
    "permission": "Enforce the declared permission in the request handler.",
    "scope": "Apply the authenticated project filter before returning records.",
    "consistency": "Return the stored values; check the mapping or cache that changes them.",
    "persist": "Check the write, its filter and the transaction before acknowledging success.",
    "duplicate": "Make the create idempotent and enforce a unique key.",
    "phantom": "Send the change to the server and report success only from its response.",
    "rejected": "Show the server's refusal instead of a success message.",
    "requirement": "Compare the behaviour with the quoted criterion, then correct whichever is wrong.",
    "affordance": "Hide or disable the action for accounts without the permission the server enforces.",
    "input": "Apply the approved rule where the value is entered and where it is stored, then compare the page "
             "with the requirement.",
    "deny": "Enforce the declared organization permission in the request handler.",
    "invalid": "Apply the declared constraints before accepting or saving the form.",
    "link": "Check the link target and the route serving it.",
    "smoke": "Compare the failing step with what the application showed; the case was approved by a person.",
    "layout": "Find the element that is wider than the screen and let it wrap or scroll inside its own box.",
    "arithmetic": "Compute the total from the lines shown, in one place, and compare the two.",
    "removal": "Apply the removal to the stored record, not only to the message, and list what is stored.",
    "unsaved": "Store the record before reporting success, and list what is stored.",
    "runtime": "Inspect the first application frame of the exception and guard the failing operation.",
    "server": "Correlate the failing request with the server log and handle the error.",
}
CRITICAL = frozenset({"permission", "scope", "deny"})
MINOR = frozenset({"link", "requirement", "affordance"})
# Safe to repeat from a reloaded page to see whether the same symptom happens again.
REPRODUCIBLE = frozenset({"runtime", "server", "permission", "scope", "consistency", "persist", "duplicate",
                          "phantom", "rejected", "deny", "invalid", "affordance", "input"})

# Controls that are only repeated or offered again with care.
DESTRUCTIVE = re.compile(r"\b(delete|remove|revoke|deactivate|suspend|retire)\b", re.I)
SKIPPED = re.compile(r"\b(log out|sign out|download|export|upload|password|api key)\b", re.I)
CHANGING = re.compile(r"\b(create|add|new|edit|save|delete|cancel|manage|update|submit|send|apply|approve|"
                      r"reject|register|record|book|renew|close|complete|archive|confirm)\b", re.I)
# Buttons that ask for a stored change. Opening, editing and cancelling are left out: they may
# report "cancelled" or "updated" without sending anything.
CLAIMING = re.compile(r"\b(create|add|save|delete|remove|update|submit|send|apply|approve|reject|register|"
                      r"record|book|renew|close|complete|archive|confirm)\b", re.I)
SUCCESS = re.compile(r"\b(saved|created|added|updated|submitted|registered|recorded|sent|approved|booked|"
                     r"renewed|cancelled|deleted|removed|closed|completed|archived|placed|confirmed|scheduled|"
                     r"posted|published|success\w*)\b", re.I)
FAILURE = re.compile(r"\b(not|no|fail\w*|error|unable|could ?n.t|cannot|invalid|required|denied|refused|"
                     r"must|already|valid|enter|choose|between|unavailable|past|too|least|exceed\w*|missing|empty|"
                     r"blank|wrong|incorrect|expired|taken|duplicate|forbidden)\b", re.I)
# Going back over ground already covered, rather than testing something on the current page.
TRAVEL = frozenset({"switch", "return", "refresh", "back", "dismiss"})

# The order in which actions and model requests are spent, most useful first. Permission probes need no
# decision. STATED is a value an approved requirement says how to treat. ENTRY prepares an experiment. VIEW only
# changes what is shown. REPEAT is not run.
PROBE, STATED, ENTRY, EXPERIMENT, EXPLORE, DESTRUCTION, VIEW, REPEAT = range(8)
ROLES = ("analyst", "super_user")
# A button that starts with one of these asks for a change or a result.
ACTING = re.compile(r"(create|add|new|save|update|submit|send|apply|approve|reject|register|record|book|renew|"
                    r"close|complete|archive|confirm|generate|assign|invite|answer|rewrite|publish|restore|"
                    r"activate|import|run|start)\b", re.I)
NARROWING = re.compile(r"\b(search|filter|find|sort)\b", re.I)
COSMETIC = re.compile(r"\b(theme|collapse navigation|expand navigation)\b", re.I)
PLACEHOLDER = re.compile(r"\s*(select|choose|pick|--|—|–)", re.I)  # a picker nothing is picked in yet


def identity(page):
    # A dialog is the same dialog whichever page opened it.
    return f"{page['actor']} · {'dialog' if page['modal'] else page['path']} · {page['heading']}"


def place(page, chrome=False):
    """The navigation frame is the same on every page of a role, so it is listed and tried once."""
    return f"{page['actor']} · navigation" if chrome else identity(page)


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


def repeats(item, opened, path=""):
    """A button that opens what another already opened: the same dialog from another page, the same page
    from the navigation frame or a tile (a label with a sentence about where it leads), or the same action
    on another row of this list. A single word such as "Open" says too little to tell, except between
    the rows of one list."""
    name = item["name"].lower()
    for kind, other, *origin in opened:
        other = other.lower()
        if item.get("context") and name == other and origin == [path]:
            return True
        if len(name.split()) < 2:
            continue
        shorter, longer = sorted((name, other), key=len)
        if kind == "dialog" and name == other:
            return True
        if kind == "page" and (item.get("chrome") or name.endswith(".")) and (
                longer == shorter or longer.startswith(shorter + " ")):
            return True
    return False


def rank(item, tool, forms, page_acts, visited, opened, path=""):
    """How much an action on this control can prove, from its semantics alone."""
    name = item["name"]
    if tool in ("click", "submit", "navigate"):
        if COSMETIC.search(name) or repeats(item, opened, path):
            return REPEAT
        if DESTRUCTIVE.search(name):
            return DESTRUCTION
        if item.get("disclosure"):  # a section header only shows or hides what is already there
            return VIEW
        if tool == "navigate":
            return VIEW if item["to"] in visited else EXPLORE
        if tool == "submit":
            return EXPERIMENT
        if item["role"] == "radio" and item["form"] in forms:
            return ENTRY
        if name.strip().lower() in ("close", "cancel"):
            return VIEW
        return EXPERIMENT if ACTING.match(name) else EXPLORE
    if NARROWING.search(name) or item.get("type") == "search":
        return VIEW
    if item["form"] in forms or item.get("required"):
        return ENTRY
    if tool == "fill":
        return ENTRY if page_acts else VIEW  # typing matters when something on the page can use it
    if tool == "select" and not item.get("filled") and PLACEHOLDER.match(item.get("current", "")):
        return ENTRY
    return VIEW


# What a plain text field is for, when its type says nothing: the way a person reads its label.
LABELLED = (("email", re.compile(r"\be-?mail\b", re.I)), ("tel", re.compile(r"\b(phone|mobile|telephone)\b", re.I)),
            ("url", re.compile(r"\b(website|url|web address)\b", re.I)))


def kind_of(item):
    """The kind of value a field takes: its declared type, or for a plain text field what its label asks for."""
    if item["type"] not in ("", "text", "search"):
        return item["type"]
    label = f"{item['name']} {item.get('context', '')}"
    return next((kind for kind, pattern in LABELLED if pattern.search(label)), item["type"])


def options(page, restricted, marker, depth, max_depth, *, step=0, frontier=(), entry="/",
            visited=frozenset(), opened=frozenset(), roles=ROLES, driven=None, in_scope=None):
    """Offer one action at a time, each ranked by what it can prove.

    ``marker`` prefixes every typed value, and ``step`` makes each value new, so what reached storage
    can be told apart. ``frontier`` lists other observed pages that still have untried actions.
    ``visited`` and ``opened`` are the addresses this role has been to and what its buttons opened.
    ``roles`` are the accounts that can be used. ``driven`` brings what approved requirements say about
    this page's fields: the cases, values that keep a form valid, and the fields they cover. ``in_scope`` says
    whether a path belongs to the part of the application that may be tested.
    """
    options = []
    driven = driven or {}
    samples, covered, free = driven.get("samples", {}), driven.get("covered", set()), driven.get("free", {})
    controls = page["controls"]
    typed = f"{marker}-{step}"
    opened = () if page["modal"] else opened  # inside a dialog, the same words confirm rather than reopen
    forms = {c["form"] for c in controls if c.get("type") == "submit" and c["form"] >= 0}
    page_acts = bool(forms) or any(c["role"] in ("button", "menuitem") and ACTING.match(c["name"])
                                   for c in controls)  # disabled ones count: an entry may enable them

    def offer(name, tool, rule, priority, *, item=None, variant="", tier=None, **args):
        source, expected = RULES[rule]
        if rule == "deny":
            source += " · Authorize(" + restricted[args["path"]] + ")"
        if rule == "invalid":  # each way of being wrong is its own experiment
            variant = "invalid " + ", ".join(
                (c["name"] + " " + c.get("problem", "")).strip()
                for c in controls if c["form"] == item["form"] and c.get("invalid")
            )
        if tool == "navigate":
            expected += " " + item["to"]
        if rule == "toggle":
            expected += " From " + str(item["checked"]) + "."
        once = False
        if item is not None:
            args["index"] = item["index"]
            tier = rank(item, tool, forms, page_acts, visited, opened, page["path"])
            if tool == "fill" and tier == ENTRY and variant != "valid":
                tier = EXPLORE  # a boundary value comes after the form has been sent once as intended
            # A view control, or a button tied to no row or form, is the same wherever it appears.
            once = tier == VIEW or (tool == "click" and tier == EXPLORE and not item["context"])
        elif tool in ("read", "inspect"):
            tier = PROBE
        options.append({"feature": name, "tool": tool, "rule": rule, "source": source, "expected": expected,
                        "variant": variant, "priority": priority, "args": args, "tier": tier, "once": once,
                        "name": item["name"] if item else "", "chrome": bool(item and item.get("chrome"))})

    if not page["modal"]:
        if page.get("catalog"):
            offer("Compare project list to membership", "inspect", "scope", 9)
        if page["actor"] == "analyst":
            for path in restricted:
                offer("GET " + path, "read", "deny", 8, path=path)
        if len(roles) > 1:
            other = "super_user" if page["actor"] == "analyst" else "analyst"
            offer("Switch to " + other, "switch", "switch", 2, actor=other, entry=entry)
        if depth:
            offer("Previous page", "back", "unknown", 1)
        offer("Refresh", "refresh", "unknown", 1)
        for known in frontier:
            offer("Return to " + known["page"], "return", "return", 3, actor=known["actor"], path=known["path"],
                  entry=entry, tier=known.get("best"))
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
                value = samples.get(item["index"]) or {"number": item["min"] or "1", "email": typed + "@example.test",
                                                       "tel": "5550100", "url": "http://127.0.0.1/"}.get(kind_of(item), typed)
                low, high = free.get(item["index"], (None, None))
                if item["index"] in free and (low or 0) <= len(typed) and (high is None or len(typed) <= high):
                    value = typed  # only its length is limited, and the marker fits: what is stored can be found
                offer(name, "fill", "fill", 9 if item["required"] else 5, item=item, variant="valid", value=value)
            if item["index"] in covered:  # an approved requirement says how this field is tried
                continue
            if kind_of(item) == "email":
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
        elif (item.get("to") and depth < max_depth and not SKIPPED.search(name)
              and (in_scope is None or in_scope(item["to"]))):
            offer(name, "navigate", "link", 7, item=item)
        elif item["type"] == "submit" and item["form"] >= 0:
            fields = [c for c in controls if c["form"] == item["form"] and not c["disabled"]]
            invalid = any(c.get("invalid") for c in fields)
            rule = "invalid" if invalid else "save" if any(c.get("synthetic") for c in fields) else "unknown"
            offer(name, "submit", rule, 10, item=item)
        elif role in ("button", "tab", "menuitem", "radio", "link") and depth < max_depth:
            if SKIPPED.search(name):
                continue
            offer(name, "click", "unknown", 7 if CHANGING.search(name) else 5, item=item)
    options += driven.get("options", [])
    if not any(row["tool"] not in TRAVEL for row in options) and any(row["tool"] == "return" for row in options):
        options = [row for row in options if row["tool"] in ("return", "switch", "dismiss")]
    return sorted(options, key=lambda row: -row["priority"])


def shared(option):
    """The same wherever a role meets it, so tried once: the navigation frame, permission probes, view
    controls and buttons tied to no row or form."""
    return bool(option.get("chrome") or option.get("once")) or option["tool"] == "read"


def signature(page, option):
    where = f"{page['actor']} · every page" if shared(option) else identity(page)
    # One value shows that a view control works; its other values are not separate tests.
    return (where, option["feature"], option["tool"], option["rule"], "" if option.get("once") else option["variant"])


def succeeded(write):
    """A change the server took: a success, or a redirect, which is how a classic form answers a post."""
    return 200 <= write["status"] < 400


def success_message(before, after):
    """A new message that reports success, or an empty string."""
    fresh = [m for m in after["messages"] if m not in before["messages"]]
    return next((m for m in fresh if SUCCESS.search(m) and not FAILURE.search(m)), "")


def may_claim(option):
    """Whether this action asks for a change, so that a success message is a claim about it.

    The verb has to lead the label: "Save notes" asks for a change, "Requirements register" is a place.
    """
    name = option["feature"].split(" ", 1)[-1]  # the label without its role
    return option["tool"] == "submit" or (option["tool"] == "click" and bool(CLAIMING.match(name)))


def evaluate(option, before, after, events, facts):
    """Return (verdict, checked rule, observation). No proof means no pass and no defect.

    ``facts`` is what the worker established outside the browser: the write requests of this action,
    which typed values reached storage, whether stored data changed, and permission, scope or
    consistency violations in the responses.
    """
    rule, args = option["rule"], option["args"]
    for event in events:
        if event["kind"] == "exception":
            if after.get("blocked"):
                return "unverified", "runtime", ("The test copy refused a request the page needed: "
                                                 + event["message"])[:350]
            return "failed", "runtime", event["message"][:350]
        if event["kind"] == "network" and event.get("status", 0) >= 500:
            return "failed", "server", f"{event['method']} {event['path']} returned HTTP {event['status']}."
        if event["kind"] == "network" and event.get("type") == "Document" and event.get("status") in (404, 410):
            return "failed", "link", f"{event['path']} returned HTTP {event['status']}."
    if after["error"]:
        return "blocked", rule, after["error"]
    for violation in VIOLATIONS:
        if facts.get(violation):
            return "failed", violation, facts[violation][0]
    writes = facts.get("writes", [])
    done = [write for write in writes if succeeded(write)]
    claim = success_message(before, after) if may_claim(option) else ""
    messages = " ".join(m for m in after["messages"] if m not in before["messages"])[:300]
    if claim and writes and not done:
        first = writes[0]
        return "failed", "rejected", (f"The page reported \"{claim}\" although {first['method']} {first['path']} "
                                      f"returned HTTP {first['status']}.")[:350]
    if rule == "invalid":
        accepted = [w for w in done if w["ack"] or claim or facts.get("changed")]
        if accepted:
            return "failed", "invalid", (f"Invalid input accepted. {accepted[0]['method']} {accepted[0]['path']} "
                                         f"returned HTTP {accepted[0]['status']}.")
        if done:
            return "unverified", rule, "A request succeeded, but nothing shows that the input was accepted."
        if after.get("validation") or any(w["status"] in (400, 422) for w in writes):
            return "passed", rule, "Validation rejected the input. " + messages
    marks = facts.get("marks", {})
    if done and marks:
        path, status = done[0]["path"], done[0]["status"]
        if 0 in marks.values() and (claim or any(w["stored"] for w in done)):
            return "failed", "persist", (f"HTTP {status} for {path} was acknowledged, but no stored record holds "
                                         "the submitted value.")
        most = max(marks.values())
        if most > 1:
            return "failed", "duplicate", f"One submission to {path} left {most} records holding the same value."
        if most == 1 and 0 not in marks.values():
            return "passed", "persist", f"{path} returned HTTP {status} and the submitted value is stored once."
    # "Nothing was sent" cannot be said when the test copy itself refused one of the page's requests.
    if claim and not (writes or facts.get("changed") or after.get("client_storage") or after.get("blocked")):
        return "failed", "phantom", f"The page reported \"{claim}\", but nothing was sent to the server."[:350]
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
    if rule == "return":
        arrived = after["actor"] == args["actor"] and after["path"] == args["path"]
        return ("passed" if arrived else "unverified"), rule, "Reached " + after["path"] + "."
    changes = sorted(set(describe(after)) - set(describe(before)))[:3]
    return "unverified", rule, (messages or " · ".join([identity(after), *changes]))[:350]


def check_expectation(expect, references, before, after, allowed=None):
    """Test a model-proposed expectation against the screen, only if its quote really is in the
    referenced approved criterion and the criterion applies to the control that was used. Returns
    (verdict, quote details) or None when it is unsupported.

    ``allowed`` holds the (requirement, criterion) pairs grounded for that control. A model may quote
    any criterion it was shown, but one that concerns something else says nothing about this action.
    ``met`` needs the text to have appeared through this action. ``unmet`` means it is not there.
    Neither establishes that the model read the criterion correctly.
    """
    if not expect or not 0 < expect["ref"] <= len(references):
        return None
    reference = references[expect["ref"] - 1]
    if allowed is not None and (reference["requirement_id"], reference["ref"]) not in allowed:
        return None
    norm = lambda value: " ".join(value.split()).casefold()  # noqa: E731
    quote, wanted = norm(expect["quote"]), norm(expect["text"])
    if quote not in norm(reference["text"]) or wanted not in quote:
        return None
    detail = {"requirement_id": reference["requirement_id"], "ref": reference["ref"],
              "version": reference["version"], "quote": expect["quote"], "text": expect["text"]}
    shown = lambda page: norm(" ".join([page.get("text", ""), *page.get("messages", [])]))  # noqa: E731
    if wanted not in shown(after):
        # A long page is only partly read, so nothing can be said to be missing from it.
        return None if len(after.get("text", "")) >= 3900 else ("unmet", detail)
    return ("met" if wanted not in shown(before) else "uninformative"), detail


def stated_outcome(outcomes, before, after):
    """The first outcome an approved criterion states that this action put on screen, or None. An outcome is
    an exact text fixed before the action; it counts only if it was not already shown, so a label that is
    always there proves nothing. Nothing is said of an outcome that is absent: a person judges that."""
    norm = lambda value: " ".join(value.split()).casefold()  # noqa: E731
    shown = lambda page: norm(" ".join([page.get("text", ""), *page.get("messages", [])]))  # noqa: E731
    now, then = shown(after), shown(before)
    return next((row for row in outcomes if norm(row["text"]) in now and norm(row["text"]) not in then), None)
