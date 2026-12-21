"""The Excel report of an autonomous testing session: Summary, Test execution, Defects and Coverage.

Every value that came from the tested application, a requirement or a model is text, never a formula: a cell that
would begin with a character a spreadsheet reads as the start of a formula is written with a leading apostrophe and
typed as a string. Evidence stays on the server; a sheet names it and links to nothing.
"""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DANGEROUS = ("=", "+", "-", "@", "\t", "\r", "\n")
HEAD = PatternFill("solid", fgColor="101E2B")
CELL_LIMIT = 32000


def safe(value):
    """A cell value that cannot be executed by a spreadsheet."""
    if value is None:
        return ""
    if isinstance(value, bool | int | float):
        return value
    text = str(value)[:CELL_LIMIT]
    return "'" + text if text.startswith(DANGEROUS) else text


def sheet(book, title, header, rows, widths):
    page = book.create_sheet(title)
    page.append([safe(h) for h in header])
    for cell in page[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
    for row in rows:
        page.append([safe(v) for v in row])
    for line in page.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for number, width in enumerate(widths, 1):
        page.column_dimensions[get_column_letter(number)].width = width
    page.freeze_panes = "A2"
    return page


def build(session, reviews):
    """The workbook of one finished session as bytes. ``reviews`` maps a defect id to its review row."""
    data = session.get("exploration") or {}
    tests, defects, inventory = (data.get(k, []) for k in ("tests", "defects", "inventory"))
    tally = {key: sum(t["status"] == key for t in tests) for key in ("passed", "failed", "blocked", "unverified")}
    covered = {key: sum(i["status"] == key for i in inventory) for key in ("tested", "partial", "untested")}
    usage = data.get("usage", {})
    book = Workbook()
    book.remove(book.active)
    summary = [
        ("Session", session["session_id"]), ("Result", session["status"]), ("Summary", session.get("summary", "")),
        ("Why it stopped", data.get("reason", "")), ("Environment", (session.get("environment") or {}).get("name", "")),
        ("Checks", len(tests)), ("Passed", tally["passed"]), ("Failed", tally["failed"]),
        ("Blocked", tally["blocked"]), ("Unverified", tally["unverified"]), ("Defects reported", len(defects)),
        ("Defects approved", sum(r.get("state") == "approved" for r in reviews.values())),
        ("Features discovered", len(inventory)), ("Tested", covered["tested"]), ("Partly tested", covered["partial"]),
        ("Untested", covered["untested"]), ("Model requests", usage.get("attempts", 0)),
        ("Tokens", usage.get("total_tokens") or "unreported"),
        ("Note", "A partial exploration. Nothing is claimed about functionality it did not test."),
    ]
    sheet(book, "Summary", ("Item", "Value"), summary, (28, 90))
    sheet(book, "Test execution", ("Id", "Status", "Kind", "Objective", "Action", "Expected", "Authority", "Actual", "Why"),
          [(t["id"], t["status"], t.get("kind", "test"), t.get("objective"), t.get("action"), t.get("expected"),
            t.get("authority") or t.get("source"), t.get("actual"), t.get("reason")) for t in tests],
          (8, 12, 12, 40, 40, 40, 16, 50, 40))
    rows = []
    for d in defects:
        review = reviews.get(d["id"]) or {}
        issue = review.get("issue") or {}
        rows.append((d["id"], d["severity"], review.get("state", "pending_review"), d["feature"], d["description"],
                     d["expected"], d["actual"], "\n".join(f"{n}. {s}" for n, s in enumerate(d.get("steps") or [], 1)),
                     d.get("cause"), ", ".join(d.get("screenshots") or []), d.get("requirement") or "",
                     issue.get("key", "")))
    sheet(book, "Defects", ("Id", "Severity", "Review", "Feature", "Description", "Expected", "Actual", "Steps",
                            "Suspected cause", "Screenshots", "Requirement", "Issue"),
          rows, (8, 10, 18, 30, 36, 36, 40, 50, 24, 30, 24, 14))
    sheet(book, "Coverage", ("Feature", "Page", "Status"),
          [(i.get("feature") or i.get("name"), i.get("page"), i["status"]) for i in inventory], (50, 30, 12))
    out = BytesIO()
    book.save(out)
    return out.getvalue()
