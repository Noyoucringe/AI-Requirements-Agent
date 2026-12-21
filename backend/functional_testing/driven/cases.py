"""Test cases for the fields of a page, from the rules approved requirements state and the page declares.

A case is one value to put into one field, with the outcome the rule says must follow. Values are made from
the rule alone (a length, a character set, a band edge), never from a product's data, and every case keeps
the revision and clause that justify it. A rule that states nothing measurable yields no case.
"""

import re
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256

from ...app.rag.lexical import terms
from ..grounding import CONTEXT, IDENTIFIER, overlap, stem

EDITABLE = ("textbox", "spinbutton", "searchbox")
LETTERS, DIGITS = "abcdefghijklmnopqrstuvwxyz", "1234567890"
SPECIAL = "#"
# Approved wording for what the case proves. Weights order the cases: what is most likely to be wrong first.
WEIGHT = {"band": 95, "dependency": 92, "boundary_reject": 90, "mandatory": 86, "boundary_accept": 80,
          "charset": 72, "format": 66, "range": 78, "positive": 60, "upload": 70}
NEXT = re.compile(r"^(?:next|continue|proceed|submit|save|register|sign\s*up|finish|done|add|create|send|apply)\b", re.I)
VALID_EMAIL, INVALID_EMAILS = "person.name@example.test", ("plainaddress", "name@@example.test", "name example@example.test")


def subject_words(text):
    """The words that name a field. Unlike matching a screen to a requirement, nothing here is interface noise:
    Date, Time, Type and Status are the names fields have."""
    return {stem(t) for t in terms(IDENTIFIER.sub(" ", text))}


def label_words(name):
    """The words that name a field. Hints in brackets and required markers are not part of the name."""
    return subject_words(CONTEXT.sub(" ", name).replace("*", " "))


def fields_for(clause, controls):
    """The controls whose label a clause names in full, leaving out a label that is only part of another one named."""
    wanted = subject_words(clause)
    hits = [(words, c) for c in controls if (words := label_words(c["name"])) and overlap(words, wanted) == words]
    # A label that is part of another named label ("name" within "patient name") is not named on its own.
    return [c for words, c in hits if not any(words < other for other, _ in hits)]


def made_of(alphabet, length, bad=""):
    """A text of exactly this length, from this alphabet, with one character of ``bad`` in the middle."""
    base = "".join(alphabet[i % len(alphabet)] for i in range(length))
    base = base.capitalize() if alphabet == LETTERS else base
    if bad and length:
        mid = length // 2
        base = base[:mid] + bad + base[mid + 1:]
    return base


def alphabet_of(control, rules):
    """What a valid value is written in: the stated character set, else the unit of a stated length, else the
    field's own type."""
    for rule in rules:
        if rule["kind"] == "charset":
            return {"letters": LETTERS, "digits": DIGITS, "alphanumeric": LETTERS + DIGITS}[rule["params"]["set"]]
    for rule in rules:
        unit = rule["params"].get("unit", "") if rule["kind"].endswith("_length") else ""
        if unit == "digit":
            return DIGITS
        if unit in ("letter",):
            return LETTERS
    return DIGITS if control.get("type") in ("number", "tel") or control["role"] == "spinbutton" else LETTERS


def limits(rules):
    """(minimum, maximum) a field's own rules allow, None where nothing is stated."""
    low = high = None
    for rule in rules:
        value = rule["params"].get("value")
        if rule["kind"] == "min_length":
            low = max(low or 0, value)
        elif rule["kind"] == "max_length":
            high = value if high is None else min(high, value)
        elif rule["kind"] == "exact_length":
            low, high = value, value
    return low, high


def clamp(wanted, low, high):
    """A length near ``wanted`` that stays inside the stated limits."""
    n = max(wanted, low or 1)
    return min(n, high) if high is not None else n


def valid_sample(control, rules, today=None):
    """A value every stated rule of this field accepts, or "" when nothing is stated for it."""
    if not rules:
        return ""
    if any(r["kind"] == "format" and r["params"].get("type") == "email" for r in rules):
        return VALID_EMAIL
    if band := next((r for r in rules if r["kind"] == "range"), None):
        return str(band["params"]["low"])
    if side := next((r for r in rules if r["kind"] == "date_limit"), None):
        day = (today or date.today()) + timedelta(days=1 if side["params"]["refused"] == "past" else -1)
        return day.isoformat() if control.get("type") == "date" else ""
    low, high = limits(rules)
    return made_of(alphabet_of(control, rules), max(clamp(6, low, high), 1))


def case(rule, control, tag, value, outcome, category, title, *, message="", derived=None, weight=None, authority="requirement"):
    source = rule["source"]
    key = "|".join([source["requirement_id"], str(source["version"]), source["ref"], source["hash"], control["name"].lower(), tag])
    return {
        "id": sha256(key.encode()).hexdigest()[:14], "feature": control["feature"], "control": control["name"], "tag": tag,
        "value": value, "category": category, "authority": authority, "title": title, "rule": rule["kind"],
        "expect": {"outcome": outcome, "message": message if outcome == "reject" else "", "derived": derived},
        "source": source, "clause": rule["clause"], "weight": weight if weight is not None else WEIGHT.get(category, 50),
    }


def length_cases(control, rule, rules):
    """Values at and around a stated limit, in the field's own alphabet."""
    kind, n = rule["kind"], rule["params"]["value"]
    alphabet, name, message = alphabet_of(control, rules), control["name"], rule.get("message", "")
    low, high = limits(rules)
    word = {"max_length": "the maximum of", "min_length": "the minimum of", "exact_length": "exactly"}[kind]
    unit = rule["params"].get("unit", "character")

    def make(length, outcome, how, tag, category):
        # Zero is the mandatory-field case. A length the field's other limits forbid is not a valid value.
        if length < 1 or (outcome == "accept" and ((low and length < low) or (high is not None and length > high))):
            return []
        return [case(rule, control, kind + tag, made_of(alphabet, length), outcome, category,
                     f"{name}: {length} {unit}{'' if length == 1 else 's'}, {how} {word} {n}", message=message)]

    if kind == "max_length":
        return (make(n - 1, "accept", "one under", "-1", "boundary_accept") + make(n, "accept", "at", "", "boundary_accept")
                + make(n + 1, "reject", "one over", "+1", "boundary_reject"))
    if kind == "min_length":
        return (make(n - 1, "reject", "one under", "-1", "boundary_reject") + make(n, "accept", "at", "", "boundary_accept")
                + make(n + 1, "accept", "one over", "+1", "boundary_accept"))
    return (make(n - 1, "reject", "one under", "-1", "boundary_reject") + make(n, "accept", "at", "", "boundary_accept")
            + make(n + 1, "reject", "one over", "+1", "boundary_reject"))


def charset_cases(control, rule, rules):
    """A valid sample and values with one character the set does not allow."""
    params = rule["params"]
    low, high = limits(rules)
    alphabet = alphabet_of(control, [rule])
    length = max(clamp(6, low, high), 1)
    out = [case(rule, control, "charset+valid", made_of(alphabet, length), "accept", "positive",
                f"{control['name']}: only allowed characters", weight=WEIGHT["positive"])]
    bad = {"letters": ("7", "digit"), "digits": ("x", "letter"), "alphanumeric": (SPECIAL, "special character")}[params["set"]]
    out.append(case(rule, control, "charset+" + bad[1], made_of(alphabet, length, bad[0]), "reject", "charset",
                    f"{control['name']}: a {bad[1]} in the value", message=rule.get("message", "")))
    if params["set"] != "alphanumeric":
        out.append(case(rule, control, "charset+special", made_of(alphabet, length, SPECIAL), "reject", "charset",
                        f"{control['name']}: a special character in the value", message=rule.get("message", "")))
    return out


def required_cases(control, rule):
    return [case(rule, control, "required+empty", "", "reject", "mandatory", f"{control['name']}: left empty",
                 message=rule.get("message", ""))]


def format_cases(control, rule):
    message = rule.get("message", "")
    out = [case(rule, control, "email+valid", VALID_EMAIL, "accept", "format", f"{control['name']}: a valid address",
                authority="requirement")]
    for n, value in enumerate(INVALID_EMAILS, 1):
        out.append(case(rule, control, f"email+invalid{n}", value, "reject", "format",
                        f"{control['name']}: malformed address {n}", message=message))
    return out


def date_cases(control, rule, today):
    """Yesterday or tomorrow, whichever side a rule refuses, and today, which it does not. Only a field that takes a
    date is given one: a date typed into free text has no format that is stated."""
    if control.get("type") != "date":
        return []
    side, name, message = rule["params"]["refused"], control["name"], rule.get("message", "")
    bad = today - timedelta(days=1) if side == "past" else today + timedelta(days=1)
    return [
        case(rule, control, "date-refused", bad.isoformat(), "reject", "boundary_reject",
             f"{name}: {side} date ({bad.isoformat()})", message=message),
        case(rule, control, "date-today", today.isoformat(), "accept", "boundary_accept", f"{name}: today ({today.isoformat()})"),
    ]


def range_cases(control, rule):
    low, high = rule["params"]["low"], rule["params"]["high"]
    name, message = control["name"], rule.get("message", "")
    return [
        case(rule, control, "range-low", str(low), "accept", "boundary_accept", f"{name}: {low} (lowest allowed)"),
        case(rule, control, "range-high", str(high), "accept", "boundary_accept", f"{name}: {high} (highest allowed)"),
        case(rule, control, "range-under", str(low - 1), "reject", "boundary_reject", f"{name}: {low - 1} (below the range)", message=message),
        case(rule, control, "range-over", str(high + 1), "reject", "boundary_reject", f"{name}: {high + 1} (above the range)", message=message),
    ]


def years_before(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def band_cases(rule, controls, today):
    """Each edge of each band, as an age or as a date of birth, with the label it must give.

    Behaviour outside the first and last edge is not stated, so nothing is asked of it."""
    named = fields_for(rule["clause"], controls)

    def ages():
        return [c for c in controls if "age" in label_words(c["name"]) and c.get("type") != "date" and c["role"] in EDITABLE]

    def births():
        # A date input is given a date in the browser's own format, whatever the page calls it on screen.
        return [c for c in controls if c.get("type") == "date" and ({"birth", "dob"} & label_words(c["name"]))]

    # A requirement that speaks of age is tested through a date of birth when that is all the page asks for.
    first, second = (ages, births) if rule["params"]["basis"] == "age" else (births, ages)
    inputs = first() or second()
    if not inputs:
        return []
    source = inputs[0]
    basis = "birth" if source.get("type") == "date" else "age"
    output = next((c for c in named if c["feature"] != source["feature"]), None)
    table = rule["params"]["bands"]
    out = []

    def value(years, last_day=False):
        if basis == "age":
            return str(years)
        born = years_before(today, years + (1 if last_day else 0))
        return (born + timedelta(days=1) if last_day else born).isoformat()

    for i, band in enumerate(table):
        edges = [("low", band["low"], band["label"], False), ("high", band["high"], band["label"], True)]
        for edge, years, label, last_day in edges:
            tag = f"band+{band['label']}+{edge}"
            suffix = " (last day before the next band)" if (basis == "birth" and last_day) else ""
            out.append(case(rule, source, tag, value(years, last_day), "derive", "band",
                            f"{source['name']}: {years} years gives {label}{suffix}",
                            derived={"label": label, "output": output["feature"] if output else ""}))
        if basis == "birth" and i + 1 < len(table) and table[i + 1]["low"] == band["high"] + 1:
            nxt = table[i + 1]
            out.append(case(rule, source, f"band+{nxt['label']}+first-day", value(nxt["low"]), "derive", "band",
                            f"{source['name']}: first day of {nxt['label']}",
                            derived={"label": nxt["label"], "output": output["feature"] if output else ""}))
    return out


def feature_of(control):
    """The key the rest of the tester knows a control by."""
    return f"{control['role']} {control['name']}" + (f" ({control['context']})" if control.get("context") else "")


def with_feature(controls):
    """Each editable control with its key."""
    return [{**c, "feature": feature_of(c)} for c in controls if c["role"] in EDITABLE and not c["disabled"]]


def rules_by_feature(rules, page):
    """The length, character, requirement and format rules each editable control of a page is subject to."""
    controls = with_feature(page["controls"])
    per = defaultdict(list)
    for rule in rules:
        if rule["kind"] in ("bands", "dependency", "upload", "optional"):
            continue
        for control in fields_for(rule["clause"], controls):
            per[control["feature"]].append(rule)
    return per


def build(rules, page, today=None, tables=()):
    """The cases this page's fields call for. ``rules`` come from approved requirements (constraints.extract).
    What a page declares for itself (maxlength, required) is tested by the explorer's own field checks."""
    today = today or date.today()
    controls = with_feature(page["controls"])
    per, optional = rules_by_feature(rules, page), set()
    for rule in rules:
        if rule["kind"] == "optional":
            optional |= {control["feature"] for control in fields_for(rule["clause"], controls)}
    by_feature = {c["feature"]: c for c in controls}
    out = []
    for feature, found in per.items():
        control = by_feature[feature]
        for rule in found:
            if rule["kind"] in ("max_length", "min_length", "exact_length"):
                out += length_cases(control, rule, found)
            elif rule["kind"] == "charset":
                out += charset_cases(control, rule, found)
            elif rule["kind"] == "required" and feature not in optional:
                out += required_cases(control, rule)
            elif rule["kind"] == "format":
                out += format_cases(control, rule)
            elif rule["kind"] == "range":
                out += range_cases(control, rule)
            elif rule["kind"] == "date_limit":
                out += date_cases(control, rule, today)
    enabled, everything = named(page), named(page, disabled=True)
    for rule in rules:
        if rule["kind"] == "bands":
            out += band_cases(rule, controls, today)
        elif rule["kind"] == "dependency":
            out += dependency_cases(rule, enabled, everything, tables)
        elif rule["kind"] == "upload":
            out += upload_cases(rule, enabled)
    # A field's cases stay together, so a value a field was left holding is put right once, not for every case.
    top = defaultdict(int)
    for item in out:
        top[item["feature"]] = max(top[item["feature"]], item["weight"])
    seen, unique = set(), []
    for item in sorted(out, key=lambda c: (-top[c["feature"]], c["feature"], -c["weight"], c["tag"])):
        if item["id"] not in seen:
            seen.add(item["id"])
            unique.append(item)
    return unique


def named(page, disabled=False):
    """Every control a rule can name, with the key the rest of the tester knows it by. What a page fills in by
    itself is usually read-only, so those are named too when asked for."""
    return [{**c, "feature": feature_of(c)}
            for c in page["controls"] if c["role"] in (*EDITABLE, "combobox", "file") and (disabled or not c["disabled"])]


def row_value(row, phrase):
    """The value a reference row gives a field, matched by the words of the field's name."""
    wanted = subject_words(phrase)
    for key, value in row["fills"].items():
        if subject_words(key) and overlap(subject_words(key), wanted):
            return value
    return None


def dependency_cases(rule, controls, everything, tables):
    """A value that must fill other fields, and one that must not leave the earlier fill behind. The values
    come from authorized reference data the environment supplies; without it nothing is invented."""
    link = rule["params"]
    source = next(iter(fields_for(link["source"], [c for c in controls if c["role"] in EDITABLE])), None)
    targets = [(t, next(iter(fields_for(t, everything)), None)) for t in link["targets"]]
    if source is None or any(c is None for _, c in targets):
        return []
    table = next((t for t in tables if overlap(subject_words(t["name"]), subject_words(link["source"]))), None)
    if not table or not table.get("rows"):
        return [{**case(rule, source, "dependency+data", "", "blocked", "dependency",
                        f"{source['name']}: fills {', '.join(link['targets'])}"),
                 "blocked": f"No authorized reference data for \"{link['source']}\" is configured, so no value can be entered."}]
    row = table["rows"][0]
    fills = {c["feature"]: row_value(row, t) for t, c in targets}
    if None in fills.values():
        return []
    bad = next(iter(table.get("invalid") or []), "")
    if not bad and all(r["value"].isdigit() for r in table["rows"]):
        bad = made_of(LETTERS, len(row["value"]))
    out = [{**case(rule, source, "dependency+valid", row["value"], "fill", "dependency",
                   f"{source['name']}: {row['value']} fills {', '.join(link['targets'])}"),
            "expect": {"outcome": "fill", "message": "", "derived": None, "fills": fills},
            "watch": [c["feature"] for _, c in targets]}]
    if bad:
        out.append({**case(rule, source, "dependency+stale", bad, "fill", "dependency",
                           f"{source['name']}: {bad} after {row['value']} leaves no stale {', '.join(link['targets'])}",
                           weight=WEIGHT["dependency"] - 1),
                    "expect": {"outcome": "fill", "message": "", "derived": None, "stale": fills},
                    "prelude": row["value"], "watch": [c["feature"] for _, c in targets]})
    return out


SAMPLE_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
                "txt": "text/plain", "csv": "text/csv"}
UPLOAD_CAP = 5 * 1024 * 1024


def upload_cases(rule, controls, cap=UPLOAD_CAP):
    """Harmless synthetic files of each allowed type, one of a type that is not allowed, and the size limit."""
    files = [c for c in controls if c["role"] == "file"]
    if not files:
        return []
    control, params = files[0], rule["params"]
    types = [t for t in params["types"] if t in SAMPLE_TYPES]
    out = []

    def make(tag, name, kind, size, outcome, title):
        c = case(rule, control, tag, name, outcome, "upload", f"{control['name']}: {title}", message=rule.get("message", ""))
        return {**c, "file": {"name": name, "type": SAMPLE_TYPES.get(kind, "application/octet-stream"), "kind": kind, "size": size}}

    for kind in types:
        out.append(make(f"upload+{kind}", f"synthetic.{kind}", kind, 0, "accept", f"a {kind.upper()} file"))
    if params["types"]:
        other = next((k for k in ("txt", "csv", "xyz") if k not in params["types"]), "xyz")
        out.append(make(f"upload+not-{other}", f"synthetic.{other}", other, 0, "reject", f"a .{other} file, which is not an allowed type"))
    limit = params["max_bytes"]
    sized = types[0] if types else "txt"
    if 0 < limit <= cap:
        out.append(make("upload+size-at", f"synthetic-at-limit.{sized}", sized, limit, "accept", f"a file of exactly {limit} bytes"))
        out.append(make("upload+size-over", f"synthetic-over-limit.{sized}", sized, limit + 1, "reject", f"a file of {limit + 1} bytes, one over the limit"))
    return out


def submit_control(page, control):
    """The control that sends or advances the form this field is in, if the page offers one."""
    form = control["form"]
    candidates = [c for c in page["controls"] if c["role"] == "button" and not c["disabled"]
                  and ((form >= 0 and c["form"] == form) or (form < 0 and c.get("context") == control.get("context")))]
    submit = next((c for c in candidates if c.get("type") == "submit"), None)
    return submit or next((c for c in candidates if NEXT.match(c["name"])), None)
