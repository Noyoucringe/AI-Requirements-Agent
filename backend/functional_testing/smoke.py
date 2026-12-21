"""QA smoke-test import: a spreadsheet of test cases becomes a reviewed suite.

The sheet is data, never code. Each case's steps are lines of a small fixed grammar that names things by what a
person sees on the page, so nothing in a sheet is a selector, a script, an address of another site or a secret.
A suite is run only after a person has approved exactly what was imported.
"""

import csv
import io
import re
from datetime import UTC, datetime
from hashlib import sha256

from openpyxl import load_workbook
from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 500
MAX_COLUMNS = 30
MAX_CELL = 2000
FIELDS = ("case_id", "title", "steps", "expected", "priority")
GUESS = {
    "case_id": ("id", "case id", "test id", "tc id", "key", "number"),
    "title": ("title", "name", "summary", "test case", "scenario", "objective"),
    "steps": ("steps", "step", "procedure", "actions", "test steps", "instructions"),
    "expected": ("expected", "expected result", "expected results", "result", "verify", "assertion"),
    "priority": ("priority", "severity", "importance"),
}
QUOTED = r'"([^"\n]{1,200})"'
PATH = r"(/[A-Za-z0-9_\-./]{0,160})"
STEP = (
    (re.compile(rf"^open\s+{PATH}$", re.I), "open", ("path",)),
    (re.compile(rf"^click\s+{QUOTED}$", re.I), "click", ("label",)),
    (re.compile(rf"^fill\s+{QUOTED}\s+with\s+{QUOTED}$", re.I), "fill", ("label", "value")),
    (re.compile(rf"^select\s+{QUOTED}\s+option\s+{QUOTED}$", re.I), "select", ("label", "value")),
    (re.compile(rf"^expect\s+text\s+{QUOTED}$", re.I), "expect_text", ("text",)),
    (re.compile(rf"^expect\s+page\s+{PATH}$", re.I), "expect_page", ("path",)),
)
SECRET = re.compile(r"(?i)pass(word|code)?|secret|token|api.?key|one.time|otp|\bpin\b|card number|ssn")
GRAMMAR = ('open /path · click "Label" · fill "Label" with "value" · select "Label" option "value" · '
           'expect text "text" · expect page /path')


class Refused(Exception):
    """The file cannot be read as a suite; the message says why and is safe to show."""


def now():
    return datetime.now(UTC)


def table(name, data):
    """The rows of an uploaded file as lists of text, with limits. Formulas are read as their stored text."""
    if len(data) > MAX_BYTES:
        raise Refused(f"The file is larger than {MAX_BYTES // 1024 // 1024} MiB.")
    lower = (name or "").lower()
    if lower.endswith(".xlsx"):
        if not data.startswith(b"PK"):
            raise Refused("This is not an Excel workbook.")
        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            page = book.worksheets[0]
            rows = [["" if c is None else str(c) for c in row[:MAX_COLUMNS]] for row in page.iter_rows(
                max_row=MAX_ROWS + 1, values_only=True)]
        except Exception:
            raise Refused("The workbook could not be read.") from None
    elif lower.endswith((".csv", ".txt")):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Refused("The file is not UTF-8 text.") from None
        rows = [r[:MAX_COLUMNS] for _, r in zip(range(MAX_ROWS + 1), csv.reader(io.StringIO(text)), strict=False)]
    else:
        raise Refused("Upload a .xlsx or .csv file.")
    rows = [[c.strip()[:MAX_CELL] for c in r] for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise Refused("The file needs a header row and at least one test case.")
    return rows


def suggest(header):
    """A mapping of fields to header columns, by name. Whatever cannot be matched is left for a person."""
    found = {}
    for field in FIELDS:
        for index, name in enumerate(header):
            if index not in found.values() and name.strip().lower() in GUESS[field]:
                found[field] = index
                break
    return found


def parse_steps(text):
    """(steps, problems) of one cell: one step per line, each in the grammar, nothing else."""
    steps, problems = [], []
    lines = [re.sub(r"^\s*(?:\d+[.)]|[-*])\s*", "", line).strip() for line in re.split(r"[\r\n]+", text or "")]
    for number, line in enumerate((x for x in lines if x), 1):
        for pattern, kind, names in STEP:
            if found := pattern.match(line):
                step = {"kind": kind, **dict(zip(names, found.groups(), strict=True))}
                if kind in ("fill", "select") and SECRET.search(step["label"]):
                    problems.append(f"Step {number}: a secret field is never filled from a sheet.")
                elif kind == "fill" and SECRET.search(step["value"]):
                    problems.append(f"Step {number}: the value looks like a secret.")
                else:
                    steps.append(step)
                break
        else:
            problems.append(f'Step {number} is not understood: "{line[:60]}". Use {GRAMMAR}.')
    return steps, problems


def build(rows, mapping):
    """The cases of a sheet under a mapping, each with its problems. A case with problems is never run."""
    for required in ("title", "steps"):
        if required not in mapping:
            raise Refused(f"Choose which column holds the {required}.")
    width = len(rows[0])
    for field, index in mapping.items():
        if field not in FIELDS or not isinstance(index, int) or not 0 <= index < width:
            raise Refused("The column mapping is not valid.")
    cases, seen = [], set()
    for number, row in enumerate(rows[1:], 2):
        get = lambda f: row[mapping[f]].strip() if f in mapping and mapping[f] < len(row) else ""  # noqa: E731
        steps, problems = parse_steps(get("steps"))
        case_id = get("case_id") or f"ROW-{number}"
        if case_id in seen:
            problems.append("Another row has the same id.")
        seen.add(case_id)
        if not get("title"):
            problems.append("The title is empty.")
        if not steps and not problems:
            problems.append("The case has no steps.")
        if not any(s["kind"].startswith("expect") for s in steps) and not get("expected") and not problems:
            problems.append("The case checks nothing: add an expect step or an expected result.")
        cases.append({"case_id": case_id[:60], "title": get("title")[:200], "steps": steps,
                      "expected": get("expected")[:600], "priority": get("priority")[:20], "row": number,
                      "problems": problems})
    return cases


def preview(name, data, mapping=None):
    rows = table(name, data)
    chosen = mapping or suggest(rows[0])
    return {"header": rows[0], "rows": rows[1:6], "total": len(rows) - 1, "mapping": chosen,
            "cases": build(rows, chosen) if {"title", "steps"} <= chosen.keys() else [],
            "grammar": GRAMMAR, "sha256": sha256(data).hexdigest()}


class SuiteStore:
    PENDING, APPROVED = "pending_review", "approved"

    def __init__(self, db):
        self.rows = db.functional_test_smoke_suites

    def setup(self):
        self.rows.create_index([("organization_id", ASCENDING), ("project_id", ASCENDING), ("digest", ASCENDING)],
                               unique=True, name="one_suite_per_file")

    def save(self, organization_id, project_id, name, digest, cases, by):
        row = {"suite_id": "SMK-" + digest[:24], "organization_id": organization_id, "project_id": project_id,
               "name": name[:120], "digest": digest, "cases": cases, "state": self.PENDING, "version": 1,
               "created_by": by, "created_at": now(), "approved_by": None}
        try:
            self.rows.insert_one(dict(row))
        except DuplicateKeyError:
            raise Refused("This file was already imported for this project.") from None
        return {k: v for k, v in row.items() if k != "_id"}

    def get(self, organization_id, suite_id):
        return self.rows.find_one({"organization_id": organization_id, "suite_id": suite_id}, {"_id": 0})

    def approve(self, organization_id, suite_id, version, by):
        """Approve exactly what was imported: refused while any case has a problem or the suite changed."""
        done = self.rows.update_one(
            {"organization_id": organization_id, "suite_id": suite_id, "state": self.PENDING, "version": version,
             "cases": {"$not": {"$elemMatch": {"problems.0": {"$exists": True}}}}},
            {"$set": {"state": self.APPROVED, "approved_by": by, "approved_at": now()}, "$inc": {"version": 1}})
        return done.modified_count == 1
