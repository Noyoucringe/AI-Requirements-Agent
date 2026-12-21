"""Checks that need more than one observation: what an action changed, and whether the change is what was claimed.

A single page can only be judged against itself. Here the agent remembers what it saw and what it typed, so that after an
action it can compare lists, totals and rows with what they were before, and ask whether the page's own claim ("saved",
"removed") is true of the page that follows. Nothing here names an application, a screen or a field: it reads the rows of
the lists and tables a page shows and the words a control and a message use.

Each check returns a verdict only when the evidence is plain, and otherwise says nothing, so that an application that is
right is never accused for being unusual.
"""

import re

from .rules import FAILURE, SUCCESS

AMOUNT = re.compile(r"(?<![\w.])[$€£]\s?(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
TOTAL = re.compile(r"\b(?:grand total|subtotal|total|sum)\b[^0-9$€£\n]{0,20}[$€£]\s?(\d[\d,]*(?:\.\d{1,2})?)", re.I)
CREATING = re.compile(r"\b(create|add|save|register|record|book|place|submit|send|confirm|order|schedule|post|publish|"
                      r"enrol|enroll|apply)\b", re.I)
REMOVING = re.compile(r"\b(delete|remove|cancel|revoke|archive|discard|unregister|withdraw)\b", re.I)
MORE_PAGES = re.compile(r"\b(next|previous|older|newer|more results|page \d+|load more|show more)\b", re.I)
TOTALS_LINE = re.compile(r"\b(total|sum)\b", re.I)


def number(text):
    return float(text.replace(",", ""))


def listings(page):
    """The lists and tables a page shows, as the text of each row."""
    return [row for row in page.get("structures") or [] if row.get("rows") is not None]


def row_texts(page):
    return [text for found in listings(page) for text in found["rows"]]


def claimed(page):
    """Whether the page says that what was asked for was done."""
    return any(SUCCESS.search(m) and not FAILURE.search(m) for m in page.get("messages") or [])


UNDONE = re.compile(r"\b(removed|deleted|cancel+ed|revoked|archived|discarded|withdrawn|unregistered)\b", re.I)
WORDS = re.compile(r"[a-z]{3,}")


def stems(text):
    """The words a title or a message is made of, with plurals folded: what a person matches by eye."""
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in WORDS.findall(text.lower())}


def new_memory():
    return {"seen": {}, "typed": {}, "claims": []}


def remember(memory, option, page, observed):
    """Keep what was typed since a form was last sent, and the rows each page last showed."""
    memory = {"seen": dict(memory["seen"]), "typed": {key: dict(value) for key, value in memory["typed"].items()},
              "claims": list(memory["claims"])}
    controls = {c["index"]: c for c in page.get("controls", [])}
    index = (option.get("args") or {}).get("index")
    control = controls.get(index)
    value = (option.get("args") or {}).get("value")
    if option["tool"] in ("fill", "try") and control is not None and control["form"] >= 0:
        key = f"{page['path']}#{control['form']}"
        if isinstance(value, str) and len(value.strip()) >= 3:
            memory["typed"].setdefault(key, {})[str(index)] = value.strip()
        else:
            memory["typed"].get(key, {}).pop(str(index), None)
    if option["tool"] == "submit" and control is not None:
        memory["typed"].pop(f"{page['path']}#{control['form']}", None)
    # A page that says a record was kept makes a promise about the list that holds such records.
    said = next((m for m in observed.get("messages") or [] if SUCCESS.search(m) and not FAILURE.search(m)), "")
    if (said and option["tool"] in ("submit", "click", "try") and not UNDONE.search(said)
            and not any(c["message"] == said for c in memory["claims"])):
        memory["claims"] = [*memory["claims"][-3:], {"message": said, "words": sorted(stems(said)),
                                                     "before": dict(memory["seen"])}]
    if listings(observed):
        if not any(c["before"].get(observed["path"]) is not None for c in memory["claims"]):
            memory["seen"][observed["path"]] = row_texts(observed)
        memory["claims"] = [c for c in memory["claims"] if not owes(c, observed)]
    return memory


def owes(claim, observed):
    """Whether this page is the list a claim promised a record in, and has been looked at."""
    return claim["before"].get(observed["path"]) is not None and bool(
        set(claim["words"]) & stems(f"{observed['path']} {observed['heading']}"))


def next_check(memory, page):
    """The address of a list that a page's claim is still owed in, or None."""
    for claim in reversed(memory["claims"]):
        for path in claim["before"]:
            if path != page["path"] and set(claim["words"]) & stems(f"{path} {path}"):
                return path
    return None


def judge(memory, option, page, observed):
    """The first thing an action got wrong that earlier observations show, as
    ``{"rule", "feature", "actual", "expected"}``, or None."""
    return (not_removed(option, page, observed) or not_kept(memory, option, page, observed)
            or stale_list(memory, observed) or arithmetic(observed) or too_wide(observed))


def too_wide(observed):
    """A page wider than the screen it is shown on, so that a person has to scroll sideways. Measured by the browser
    at the screen of the chosen device, so the same page can pass on a desktop and fail on a phone."""
    layout = observed.get("layout") or {}
    if layout.get("overflow", 0) <= 8:
        return None
    return {"rule": "layout", "feature": f"Page width ({observed['heading']})",
            "actual": f"The page is wider than a {layout['width']}px screen, so it needs sideways scrolling.",
            "expected": "A page fits the width of the screen it is shown on."}


def stale_list(memory, observed):
    """A list that is as it was before a page said a record was added to it."""
    if MORE_PAGES.search(observed.get("text") or "") or len(listings(observed)) != 1:
        return None
    for claim in memory["claims"]:
        before = claim["before"].get(observed["path"])
        if before is not None and owes(claim, observed) and row_texts(observed) == before:
            return {"rule": "unsaved", "feature": f"{observed['heading']} list",
                    "actual": f"The page said \"{claim['message']}\", but {observed['path']} lists exactly what it "
                              "listed before.",
                    "expected": "A record the application says it saved is listed where such records are listed."}
    return None


def arithmetic(observed):
    """A total that is not the sum of the lines above it."""
    found = TOTAL.search(observed.get("text") or "")
    lines = []
    for rows in (found_rows["rows"] for found_rows in listings(observed)):
        for text in rows:
            amounts = AMOUNT.findall(text)
            if amounts and not TOTALS_LINE.search(text):
                lines.append(number(amounts[-1]))
    if not found or len(lines) < 2:
        return None
    total, added = number(found.group(1)), round(sum(lines), 2)
    if abs(total - added) < 0.005:
        return None
    return {"rule": "arithmetic", "feature": f"Total ({observed['heading']})",
            "actual": f"The {len(lines)} lines add up to {added:g}, but the page shows a total of {total:g}.",
            "expected": "A total is the sum of the lines it totals."}


def not_removed(option, page, observed):
    """A row the page said was removed that is still there."""
    if option["tool"] not in ("click", "submit") or not REMOVING.search(option.get("name") or ""):
        return None
    control = next((c for c in page.get("controls", []) if c["index"] == (option.get("args") or {}).get("index")), None)
    row = control and control.get("row")
    if not row or not claimed(observed):
        return None
    before = sum(1 for c in page["controls"] if c.get("row") == row and c["name"] == control["name"])
    after = sum(1 for c in observed["controls"] if c.get("row") == row and c["name"] == control["name"])
    if before >= 1 and after >= before:
        return {"rule": "removal", "feature": f"{control['role']} {control['name']}",
                "actual": f"The page said \"{observed['messages'][-1]}\", but the row \"{row[:90]}\" is still listed.",
                "expected": "A record the application says it removed is no longer listed."}
    return None


def not_kept(memory, option, page, observed):
    """A record the page said was saved that the list meant to show it does not contain."""
    name = option.get("name") or ""
    if option["tool"] not in ("submit", "click") or not CREATING.search(name) or REMOVING.search(name):
        return None
    if not claimed(observed) or len(listings(observed)) != 1 or MORE_PAGES.search(observed.get("text") or ""):
        return None
    control = next((c for c in page.get("controls", []) if c["index"] == (option.get("args") or {}).get("index")), None)
    typed = [v.lower() for v in memory["typed"].get(f"{page['path']}#{control['form']}", {}).values()] if control else []
    rows = row_texts(observed)
    if any(v in row.lower() for v in typed for row in rows):
        return None
    before = memory["seen"].get(observed["path"])
    if not rows or (before is not None and rows == before and typed):
        return {"rule": "unsaved", "feature": f"{option.get('feature', name)}",
                "actual": f"The page said \"{observed['messages'][-1]}\", but the list on {observed['path']} "
                          + ("is empty." if not rows else "shows nothing new."),
                "expected": "A record the application says it saved is listed where such records are listed."}
    return None
