"""The PDF reports, built only from what runs recorded: one finished run, or a whole testing session.

A run has two variants. The full one is for people who may read the run (``functional_tests.read``). The
summary is for a holder of ``functional_tests.report`` alone: outcomes, criteria, step statuses and
reviews, and nothing that is evidence or free text from the run (no instruction, screenshot, error
message, browser log or trace reference).

A report is written when a run reaches a finished state and kept apart from the evidence, so it
outlives the evidence's retention. It is rebuilt from the records when a review is added or the file
is missing.
"""

import io
import logging
import os
import threading
import time
from datetime import UTC
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image as Picture
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

from ..app.config import ROOT, STATE
from . import bugs, coverage, diagnostics, sessions
from .redaction import Redactor
from .scenarios import SCENARIOS, SEVERITIES
from .storage import BLOCKED, CANCELLED, FAILED, FINISHED, PASSED

log = logging.getLogger("requirements_studio.functional_testing")

REPORT_ROOT = STATE / "functional-reports"
EVIDENCE_ROOT = STATE / "functional-tests"
LOGO = ROOT / "frontend" / "public" / "brand" / "tf-logo-black-text-192h.png"
MAX_PICTURES = 16
MAX_STEPS = 200
MAX_EVENTS = 30
MAX_TEXT = 1500
MAX_BYTES = 15 * 1024 * 1024

NAVY, ACCENT = colors.HexColor("#101E2B"), colors.HexColor("#07739A")
LINE, SHADE = colors.HexColor("#CBD5DE"), colors.HexColor("#F0F4F7")
TONES = {PASSED: "#2F7A1F", FAILED: "#B42318", BLOCKED: "#8A5300", CANCELLED: "#64737F", "not_verified": "#64737F"}
# One report at a time: layout is memory-hungry, and it shares the cache directory.
_building = threading.Lock()


def _font():
    """A Unicode font when the machine has one, so names and messages are not lost."""
    for folder, regular, bold in (
        (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", "segoeui.ttf", "segoeuib.ttf"),
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    ):
        if (folder / regular).is_file() and (folder / bold).is_file():
            pdfmetrics.registerFont(TTFont("Report", str(folder / regular)))
            pdfmetrics.registerFont(TTFont("Report-Bold", str(folder / bold)))
            pdfmetrics.registerFontFamily("Report", normal="Report", bold="Report-Bold",
                                          italic="Report", boldItalic="Report-Bold")
            return "Report", "Report-Bold"
    return "Helvetica", "Helvetica-Bold"


def _styles():
    regular, bold = _font()
    base = getSampleStyleSheet()["Normal"]
    body = ParagraphStyle("body", parent=base, fontName=regular, fontSize=9, leading=12.5, textColor=NAVY)
    return {
        "body": body,
        "small": ParagraphStyle("small", parent=body, fontSize=7.8, leading=10, textColor=colors.HexColor("#526372")),
        "title": ParagraphStyle("title", parent=body, fontName=bold, fontSize=17, leading=21),
        "h": ParagraphStyle("h", parent=body, fontName=bold, fontSize=11.5, leading=15, textColor=ACCENT,
                            spaceBefore=9, spaceAfter=4, keepWithNext=True),
        "sub": ParagraphStyle("sub", parent=body, fontName=bold, spaceBefore=5, keepWithNext=True),
    }


class Writer:
    def __init__(self):
        self.style = _styles()
        self.story = []
        self.clean = Redactor()

    def text(self, value, limit=MAX_TEXT):
        value = self.clean.text(str("" if value is None else value))
        if len(value) > limit:
            value = value[:limit] + " [shortened]"
        return escape(value).replace("\n", "<br/>")

    def para(self, value, style="body", markup=False):
        return Paragraph(value if markup else self.text(value), self.style[style])

    def add(self, value, style="body", markup=False):
        self.story.append(self.para(value, style, markup))

    def heading(self, value):
        self.add(value, "h")

    def status(self, value):
        label = str(value).replace("_", " ").capitalize()
        return self.para(f'<font color="{TONES.get(value, "#101E2B")}"><b>{escape(label)}</b></font>', markup=True)

    def table(self, rows, widths, header=True):
        cells = [[c if not isinstance(c, str) else self.para(c) for c in row] for row in rows]
        table = LongTable(cells, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0, splitInRow=1)
        rules = [
            ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]
        rules.append(("BACKGROUND", (0, 0), (-1, 0), SHADE) if header else ("BACKGROUND", (0, 0), (0, -1), SHADE))
        table.setStyle(TableStyle(rules))
        self.story.append(table)

    def bullets(self, lines, empty="None recorded."):
        for line in lines or [empty]:
            self.add("• " + line)


def _when(value):
    return value.astimezone(UTC).strftime("%d %b %Y, %H:%M:%S UTC") if value else "Not recorded"


def _definition(run):
    """What the run was meant to do, as it was when it ran."""
    saved = run.get("scenario_snapshot")
    if saved:
        return saved
    scenario = SCENARIOS.get(run["scenario"])
    if scenario:
        return scenario.snapshot()
    return {"scenario_id": run["scenario"], "title": run["scenario"], "expected_behaviour": "", "steps": [],
            "criteria": []}


def _picture(writer, folder, name, caption, width_mm=160):
    """One screenshot, scaled down, or a line saying why it is not there."""
    path = folder / Path(name).name  # a recorded name is never used to leave the run's folder
    try:
        with Picture.open(path) as source:
            image = source.convert("RGB")
        if all(low == high for low, high in image.getextrema()):  # a participant with no page open yet
            writer.add(f"Blank screen, not shown: {Path(name).name}", "small")
            return
        image.thumbnail((1100, 1400))
        data = io.BytesIO()
        image.save(data, "JPEG", quality=72)
        data.seek(0)
        width = width_mm * mm
        height = width * image.height / image.width
        if height > 105 * mm:
            width, height = width * (105 * mm) / height, 105 * mm
        writer.story.append(KeepTogether([Image(data, width=width, height=height), writer.para(caption, "small")]))
        writer.story.append(Spacer(1, 6))
    except (OSError, ValueError, Picture.DecompressionBombError):
        writer.add(f"Screenshot not available: {Path(name).name} ({caption})", "small")


def _diagnostic_sections(writer, run, steps, events):
    """The suspected causes and the events behind them. Full report only."""
    found = diagnostics.findings(run, steps, events, SCENARIOS.get(run["scenario"]))
    analysis = run.get("analysis") or {}
    writer.add("Suspected causes (not established)", "sub")
    if not found and not analysis.get("hypotheses"):
        writer.add("The recorded evidence points to no particular cause.")
    for item in found:
        cited = f" [{', '.join(item['evidence'])}]" if item["evidence"] else ""
        writer.add(f"• Observed, by rule: {item['cause']}{cited}")
    for item in analysis.get("hypotheses") or []:
        writer.add(f"• Suspected by {analysis.get('model') or 'a model'}, unverified, {item['confidence']} "
                   f"confidence: {item['cause']} [{', '.join(item['evidence'])}]"
                   + (f" To confirm: {item['next_check']}" if item.get("next_check") else ""))
    if not analysis:
        writer.add("No model was asked to investigate this run.", "small")
    elif analysis.get("unavailable"):
        writer.add("A model investigation was requested and gave no result: " + analysis["unavailable"], "small")


def _diagnostic_table(writer, steps, events):
    notable = [e for e in events if e.get("class") in (diagnostics.UNEXPECTED, diagnostics.WARNING)]
    expected = sum(1 for e in events if e.get("class") == diagnostics.EXPECTED)
    requests = sum(1 for e in events if e["kind"] == "network")
    writer.add("Diagnostic events", "sub")
    writer.add(f"{requests} requests recorded. "
               f"{len(notable)} unexpected {'error or warning' if len(notable) == 1 else 'errors or warnings'}; "
               f"{expected} expected {'refusal or harmless failure' if expected == 1 else 'refusals or harmless failures'}"
               ", which are not defects.")
    if notable:
        titles = {s["step_id"]: s["title"] for s in steps}
        writer.story.append(Spacer(1, 4))
        writer.table(
            [["Id", "During", "Participant", "What happened"]]
            + [[diagnostics.evidence_id(e), titles.get(e.get("step_id"), "Between steps"), e.get("actor", ""),
                diagnostics.what(e)[:400]] for e in notable[:MAX_EVENTS]],
            [12, 48, 28, 86],
        )
    if len(notable) > MAX_EVENTS:
        writer.add(f"{len(notable) - MAX_EVENTS} more are in the run.", "small")


def _masthead(writer, title, subtitle):
    if LOGO.is_file():
        with Picture.open(LOGO) as logo:
            writer.story.append(Image(str(LOGO), width=10 * mm * logo.width / logo.height, height=10 * mm,
                                      hAlign="LEFT"))
    else:
        writer.add("<b>Thought Frameworks</b>", markup=True)
    writer.story.append(Spacer(1, 6))
    writer.add(title, "title")
    writer.add(subtitle, "small")


def _render(run, steps, plan, project_name, detailed, pictures, events):
    writer = Writer()
    definition = _definition(run)
    status = run["status"]
    planned = definition["steps"][:MAX_STEPS]
    recorded = {s["step_id"]: s for s in steps}
    criteria = run.get("criteria") or [
        {"criterion_id": c["criterion_id"], "text": c["text"], "verdict": "not_verified"}
        for c in definition["criteria"]
    ]
    checks = run.get("checks") or []
    failed_steps = [s for s in steps if s["status"] == "failed"]
    not_run = [s for s in planned if s["step_id"] not in recorded]
    _masthead(writer, "Functional test execution report",
              "TF AI QCoE" + ("" if detailed else " · summary for reporting, without evidence"))

    writer.heading("A. Executive summary")
    started, finished = run.get("started_at"), run.get("finished_at")
    duration = f"{(finished - started).total_seconds():.1f} seconds" if started and finished else "Not started"
    mode = {"visible": "Visible browser window", "live": "Live preview (background browser)",
            "headless": "Background browser"}.get(run.get("mode", "headless"), run.get("mode"))
    rows = [
        ["Run ID", run["run_id"]],
        ["Project", project_name or "Whole organization"],
        ["Testing environment", (plan or {}).get("environment", {}).get("title") or "Isolated test copy on this server"],
        ["Scenario", definition["title"]],
        ["Execution mode", mode],
    ]
    if detailed:
        rows += [
            ["Testing instruction", run.get("instruction") or "None: the scenario was chosen from the list"],
            ["Requested by", run.get("requested_by", {}).get("name") or "Not recorded"],
        ]
    rows += [
        ["Requested", _when(run.get("requested_at"))], ["Started", _when(started)], ["Finished", _when(finished)],
        ["Total duration", duration], ["Final status", writer.status(status)],
    ]
    writer.table(rows, [42, 132], header=False)
    if detailed and run.get("summary"):
        writer.story.append(Spacer(1, 4))
        writer.add(run["summary"])

    writer.heading("B. Test coverage")
    executed = 1 if steps else 0
    count = lambda value: 1 if executed and status == value else 0  # noqa: E731
    writer.table(
        [
            ["Scenarios", "Planned", "Executed", "Passed", "Failed", "Blocked", "Cancelled", "Not executed"],
            [definition["scenario_id"], "1", str(executed), str(count(PASSED)), str(count(FAILED)),
             str(count(BLOCKED)), str(count(CANCELLED)), str(1 - executed)],
        ],
        [48, 17, 18, 16, 16, 18, 20, 21],
    )
    writer.story.append(Spacer(1, 5))
    tally = {key: sum(1 for s in steps if s["status"] == key) for key in ("passed", "failed", "stopped", "running")}
    writer.add(
        f"Steps: {len(planned)} planned, {len(recorded)} executed, {tally['passed']} passed, "
        f"{tally['failed']} failed, {tally['stopped'] + tally['running']} stopped before finishing, "
        f"{len(not_run)} not executed. Database checks: {len(checks)} run, "
        f"{sum(1 for c in checks if c['passed'])} held."
    )
    writer.story.append(Spacer(1, 4))
    writer.table(
        [["Acceptance criterion", "Requirement", "Verdict"]]
        + [[c["criterion_id"], c["text"], writer.status(c["verdict"])] for c in criteria],
        [24, 122, 28],
    )

    writer.heading("C. Detailed execution results")
    rows = [["#", "Action and expected result", "Actual result", "Status"]]
    for number, step in enumerate(planned, 1):
        done = recorded.get(step["step_id"])
        expected = [c["text"] for c in definition["criteria"] if step["step_id"] in c.get("steps", [])]
        action = f"<b>{writer.text(step['title'])}</b>"
        if expected:
            action += "<br/>Expected: " + " ".join(writer.text(t) for t in expected)
        actual = []
        if done is None:
            actual.append("Not executed.")
        else:
            if done.get("duration_ms") is not None:
                actual.append(f"Duration {done['duration_ms'] / 1000:.1f} s.")
            if done["status"] == "passed":
                actual.append("Every assertion in this step held.")
            if detailed:
                actual += done.get("observations") or []
                if done.get("error"):
                    actual.append("Assertion or error: " + done["error"])
                if done.get("screenshots"):
                    actual.append("Evidence: " + ", ".join(done["screenshots"]))
        state = "not executed" if done is None else done["status"]
        rows.append([str(number), writer.para(action, markup=True), "\n".join(actual),
                     writer.status(state if state in TONES or state == "not executed" else state)])
    writer.table(rows, [8, 72, 70, 24])
    if detailed and checks:
        writer.story.append(Spacer(1, 4))
        writer.table(
            [["Database check", "Result", "Detail"]]
            + [[c["check"], writer.status(PASSED if c["passed"] else FAILED), c.get("detail", "")] for c in checks],
            [92, 20, 62],
        )

    writer.heading("D. Failure analysis")
    broken = [c for c in criteria if c["verdict"] == "failed"]
    if status != FAILED and not failed_steps and not broken:
        writer.add("This run recorded no functional failure." if status == PASSED
                   else "The run did not finish, so it says nothing about whether the application works.")
    else:
        writer.add("Failed feature: " + definition["title"])
        for criterion in broken:
            writer.add(f"Expected behaviour ({criterion['criterion_id']}): {criterion['text']}")
        if detailed:
            for step in failed_steps:
                position = next((i for i, s in enumerate(planned, 1) if s["step_id"] == step["step_id"]), 0)
                writer.add("Steps to reproduce", "sub")
                writer.bullets([f"{i}. {s['title']}" for i, s in enumerate(planned[:position], 1)])
                writer.add("Observed behaviour", "sub")
                writer.add(step.get("error") or "No message was recorded.")
            for check in checks:
                if not check["passed"]:
                    writer.add(f"Database check that did not hold: {check['check']} {check.get('detail', '')}")
            _diagnostic_sections(writer, run, steps, events)

    if detailed and events:
        _diagnostic_table(writer, planned, events)

    writer.heading("E. Evidence")
    if not detailed:
        writer.add("Evidence is not part of this summary. People with access to the run can open it in the "
                   "application.")
    else:
        folder = EVIDENCE_ROOT / run["run_id"]
        if run.get("evidence_removed_at"):
            writer.add("The screenshots, traces and logs were removed under the retention limit on "
                       + _when(run["evidence_removed_at"]) + ".")
        else:
            names = {row["name"] for row in run.get("evidence") or []}
            traces = sorted(n for n in names if n.endswith(".zip"))
            logs = sorted(n for n in names if n.endswith((".log", ".json")))
            writer.add("Playwright traces (download from the run): " + (", ".join(traces) or "none"))
            writer.add("Execution logs (in the run): " + (", ".join(logs) or "none"))
        # Failure and stop screenshots first, then the last one of each step, in order.
        wanted = [n for s in steps for n in (s.get("screenshots") or []) if s["status"] != "passed"]
        wanted += sorted(r["name"] for r in run.get("evidence") or [] if "-failure-" in r["name"]
                         or "-stopped-" in r["name"])
        wanted += [s["screenshots"][-1] for s in steps if s.get("screenshots")]
        wanted = list(dict.fromkeys(wanted))
        if not wanted:
            writer.add("No screenshot was recorded.")
        titles = {name: s["step_id"] for s in steps for name in s.get("screenshots") or []}
        by_id = {s["step_id"]: s["title"] for s in planned}
        for name in wanted[: MAX_PICTURES if pictures else 0]:
            step = recorded.get(titles.get(name), {})
            caption = f"{name}: {by_id.get(titles.get(name), 'screen when the run failed or stopped')}"
            if step.get("at"):
                caption += f" ({step['at']})"
            _picture(writer, folder, name, caption)
        if pictures and len(wanted) > MAX_PICTURES:
            writer.add(f"{len(wanted) - MAX_PICTURES} more screenshots are in the run.", "small")
        if not pictures and wanted:
            writer.add("Screenshots were left out to keep the file within its size limit.", "small")

    writer.heading("F. Conclusion")
    writer.add("Working functionality (criteria that passed)", "sub")
    writer.bullets([f"{c['criterion_id']}: {c['text']}" for c in criteria if c["verdict"] == "passed"])
    writer.add("Detected functional defects (criteria that failed)", "sub")
    writer.bullets([f"{c['criterion_id']}: {c['text']}" for c in broken])
    writer.add("Blocked or cancelled", "sub")
    writer.add("None." if status in (PASSED, FAILED) else f"This run was {status}." +
               (f" {run['summary']}" if detailed and run.get("summary") else ""))
    writer.add("Untested functionality", "sub")
    others = [s.title for key, s in SCENARIOS.items() if key != definition["scenario_id"]]
    writer.bullets(
        [f"Not verified: {c['criterion_id']}: {c['text']}" for c in criteria if c["verdict"] == "not_verified"]
        + ["Other registered scenarios, not run here: " + "; ".join(others)]
    )
    writer.add("Recommended follow-up", "sub")
    follow = []
    if status == FAILED:
        follow.append("Reproduce the failed step using the trace and screenshots, then run this scenario again "
                      "after the fix.")
    if status == BLOCKED:
        follow.append("Remove what stopped the run and run it again before drawing any conclusion.")
    if status == CANCELLED:
        follow.append("Run the scenario again to completion.")
    follow.append("Run the other registered scenarios for wider coverage.")
    follow.append("Test behaviour that needs a real model, real sign-in or shared data separately: this run "
                  "uses none of them.")
    writer.bullets(follow)
    writer.add("How this run was executed", "sub")
    usage = (plan or {}).get("planner") or {}
    planning = (
        f"Planning used {usage.get('model')}: {usage.get('requests')} request(s), "
        f"{usage.get('tokens') if usage.get('tokens') is not None else 'unrecorded'} tokens."
        if usage.get("requests") else "Planning used no model."
    )
    writer.add(planning + " Execution used mocked inference, synthetic identities and a disposable database on a "
               "loopback address, removed after the run. No live data was read or changed, and no token was spent "
               "during execution.")
    if run.get("reviews"):
        writer.add("Reviews", "sub")
        writer.bullets([
            f"{r['decision'].replace('_', ' ').capitalize()} by {r['name']} on {_when(r['at'])}"
            + (f": {r['comment']}" if detailed and r.get("comment") else "")
            for r in run["reviews"][-10:]
        ])
    return writer


def _pdf(reference, title, render):
    """``render(pictures)`` gives the content; pictures are left out if the file would be too large."""

    def page(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#64737F"))
        canvas.drawString(18 * mm, 10 * mm, f"Thought Frameworks · {reference}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")
        canvas.setFillColor(ACCENT)
        canvas.rect(0, A4[1] - 3 * mm, A4[0], 3 * mm, fill=1, stroke=0)
        canvas.restoreState()

    for pictures in (True, False):
        writer = render(pictures)
        out = io.BytesIO()
        SimpleDocTemplate(
            out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
            title=title, author="TF AI QCoE",
        ).build(writer.story, onFirstPage=page, onLaterPages=page)
        data = out.getvalue()
        if len(data) <= MAX_BYTES:
            break
    return data


def build(run, steps, plan=None, project_name=None, detailed=True, events=()):
    """The report of one run as PDF bytes."""
    return _pdf(run["run_id"], f"Functional test report {run['run_id']}",
                lambda pictures: _render(run, steps, plan, project_name, detailed, pictures, list(events)))


def ensure(store, run_id, project_name=None, detailed=True):
    """The stored report of a finished run, writing it first when needed. None while it runs."""
    run = store.get(run_id)
    if run is None or run["status"] not in FINISHED:
        return None
    variant = "full" if detailed else "summary"
    stamp = f"r{len(run.get('reviews') or [])}" + ("a" if run.get("analysis") else "")
    target = REPORT_ROOT / f"{run_id}-{variant}-{stamp}.pdf"
    with _building:
        if target.is_file():
            return target
        plan = store.get_plan(run["plan_id"], run["organization_id"]) if run.get("plan_id") else None
        project_name = project_name or (plan or {}).get("project_name")
        data = build(run, store.steps_of(run_id), plan, project_name, detailed, store.diagnostics_of(run_id))
        _store(target, f"{run_id}-{variant}-r*.pdf", data)
    return target


def write_both(store, run_id):
    """Made as soon as a run finishes. A fault here never changes the run's result."""
    for detailed in (True, False):
        try:
            ensure(store, run_id, detailed=detailed)
        except Exception:
            log.exception("could not write the report of %s", run_id)


def purge_reports(days):
    """Delete stored reports older than ``days``. They can still be rebuilt from the records."""
    if not REPORT_ROOT.is_dir():
        return
    cutoff = time.time() - days * 86400
    for path in [*REPORT_ROOT.glob("FTR-*"), *REPORT_ROOT.glob("FTS-*")]:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError as exc:
            log.warning("could not remove an old report: %s", type(exc).__name__)


def _duration(started, finished):
    return f"{(finished - started).total_seconds():.0f} seconds" if started and finished else "Not recorded"


def _label(value):
    return str(value).replace("_", " ").capitalize()


def _events_table(writer, records):
    rows, requests, expected = [["Feature", "Id", "Participant", "What happened"]], 0, 0
    for record in records:
        events = record["events"]
        requests += sum(1 for e in events if e["kind"] == "network")
        expected += sum(1 for e in events if e.get("class") == diagnostics.EXPECTED)
        notable = [e for e in events if e.get("class") in (diagnostics.UNEXPECTED, diagnostics.WARNING)]
        rows += [
            [record["entry"]["title"], diagnostics.evidence_id(e), e.get("actor", ""), diagnostics.what(e)[:400]]
            for e in notable[:MAX_EVENTS]
        ]
        if len(notable) > MAX_EVENTS:
            rows.append([record["entry"]["title"], "", "", f"{len(notable) - MAX_EVENTS} more are in the run."])
    writer.add(f"{requests} requests recorded across the session. {expected} were refused or failed as the "
               "scenarios require, which is not a defect. Unexpected errors and warnings follow.")
    writer.story.append(Spacer(1, 4))
    if len(rows) == 1:
        writer.add("None was recorded.")
    else:
        writer.table(rows, [34, 12, 26, 102])


def _session_pictures(writer, records, pictures):
    """One screen of each passed scenario and the failure screens of each failed one."""
    shown = 0
    for record in records:
        run, title = record["run"], record["entry"]["title"]
        if run is None:
            continue
        writer.add(title, "sub")
        if run.get("evidence_removed_at"):
            writer.add("The screenshots, traces and logs were removed under the retention limit on "
                       + _when(run["evidence_removed_at"]) + ".")
            continue
        names = sorted(row["name"] for row in run.get("evidence") or [])
        writer.add("Traces: " + (", ".join(n for n in names if n.endswith(".zip")) or "none")
                   + ". Logs: " + (", ".join(n for n in names if n.endswith((".log", ".json"))) or "none")
                   + f". Screenshots: {sum(1 for n in names if n.endswith('.png'))}. Run {run['run_id']}.", "small")
        by_step = {name: s["title"] for s in record["steps"] for name in s.get("screenshots") or []}
        if record["status"] == PASSED:
            wanted = [s["screenshots"][-1] for s in record["steps"] if s.get("screenshots")][-1:]
        else:
            wanted = [n for s in record["steps"] if s["status"] != PASSED for n in s.get("screenshots") or []]
            wanted += [n for n in names if "-failure-" in n or "-stopped-" in n]
            wanted = list(dict.fromkeys(wanted))[:3]
        for name in wanted:
            if not pictures or shown >= MAX_PICTURES:
                break
            _picture(writer, EVIDENCE_ROOT / run["run_id"], name,
                     f"{title}: {by_step.get(name, 'screen when the run failed or stopped')} ({name})", 150)
            shown += 1
    if not pictures:
        writer.add("Screenshots were left out to keep the file within its size limit.", "small")


SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
LISTED = 200


def _finding(w, d, tests, run_id, folder, pictures, shown):
    """One defect with everything needed to check it. Returns how many screenshots are now shown."""
    test = tests.get(d["test"], {})
    w.add(f"{d['id']} · {_label(d['severity'])} · {_label(d['status'])} · {d['feature']} · {d['role']}", "sub")
    w.add(d["description"] + " · " + d["preconditions"] + " · " + test.get("page", ""), "small")
    w.add("Expected · " + d["expected"])
    w.add("Actual · " + d["actual"])
    w.add("Steps to reproduce")
    w.bullets([f"{i}. {step}" for i, step in enumerate(d["steps"], 1)])
    again = (d.get("reproduction") or {}).get("actual")
    w.add("Reproduction · " + (again if again else "Not safely repeated, so this is not confirmed."))
    if d["rule"] == "requirement":
        w.add("The model chose which quoted criterion applies here. A person should confirm that reading.", "small")
    related = ", ".join(f"{r['requirement_id']} v{r['version']} {r['ref']}" for r in test.get("references", []))
    w.add("Requirement references · " + (related or "None retrieved"), "small")
    w.add("Network and console evidence")
    w.bullets([key + " · " + value for key, value in d["diagnostics"].items()], "None recorded for this step.")
    w.add("Cause · " + d["cause"] + (" " + d["lead"] + " (unverified)" if d.get("lead") else ""))
    w.add("Recommended fix · " + d["recommendation"])
    for name in d["screenshots"][:1] + (d["screenshots"][-1:] if len(d["screenshots"]) > 1 else []):
        if pictures and shown < MAX_PICTURES:
            _picture(w, folder / run_id, name, f"{d['id']} · {name}", 140)
            shown += 1
        else:
            w.add("Further screenshots are kept with the run, subject to retention and size limits.", "small")
            break
    return shown


def _outcome(test):
    """A filled field or an opened page is a step taken, not a check that passed."""
    kind, status = test.get("kind", "test"), test["status"]
    if kind == "input" and status == "passed":
        return "entered"
    if kind == "navigation" and status in ("passed", "unverified"):
        return "visited"
    return status


def _application_of(session):
    from .consolidated import application_of

    return application_of(session)


def _device_line(session):
    from . import devices
    from .consolidated import device_of

    key = device_of(session)
    return devices.label(key) + ("" if key == "desktop" else " · " + devices.NOTE)


def _exploration_report(session, pictures):
    from .runner import EVIDENCE_ROOT

    w = Writer()
    data = session.get("exploration") or {}
    tests, defects, inventory, history = (data.get(k, []) for k in ("tests", "defects", "inventory", "history"))
    pages, errors = data.get("pages", []), data.get("errors", [])
    usage = data.get("usage", {})
    replay = session.get("replay")
    by_id = {t["id"]: t for t in tests}
    checks = [t for t in tests if t.get("kind", "test") == "test" or t["status"] == "failed"]
    tally = {key: sum(t["status"] == key for t in checks) for key in ("passed", "failed", "blocked", "unverified")}
    confirmed = [d for d in defects if d["status"] == "confirmed"]
    suspected = [d for d in defects if d["status"] != "confirmed"]
    covered = {key: sum(item["status"] == key for item in inventory) for key in ("tested", "partial", "untested")}
    _masthead(w, "Functional testing session report", "Reviewed regression replay" if replay else "Autonomous AI Testing")

    w.heading("A. Executive summary")
    w.table([
        ["Session", session["session_id"]],
        ["Requested by", session["requested_by"].get("name") or "Not recorded"],
        ["Application", " · ".join(_application_of(session))],
        ["Device profile", _device_line(session)],
        ["Result", w.status(session["status"])],
        ["Why it stopped", data.get("reason") or "Exploration was interrupted before completion."],
        ["Duration", _duration(session.get("started_at"), session.get("finished_at"))],
    ], [38, 136], header=False)
    w.story.append(Spacer(1, 4))
    w.add(session["summary"])
    executed = sum(1 for h in history if not h["reproduction"]
                   and (h.get("result") or {}).get("status") in ("passed", "failed", "unverified"))
    w.add(f"{len(inventory)} discovered features on {len(pages)} pages · {len(tests)} generated objectives · "
          f"{executed} executed")
    w.add(f"{len(checks)} behaviour checks · {tally['passed']} passed · {tally['failed']} failed · "
          f"{tally['blocked']} blocked · {tally['unverified']} unverified")
    w.add(f"{len(confirmed)} confirmed · {len(suspected)} suspected defects")
    w.add("This exploration is partial. Nothing is claimed about functionality it did not test.")
    if replay:
        w.add(f"Approved {replay['test']} from {replay['source']} · no model planning")
    elif usage.get("attempts"):
        cost = usage.get("estimated_cost_usd")
        w.add(f"AI usage · {usage['attempts']} requests to {usage.get('model') or 'the model'} · "
              f"{usage.get('total_tokens') or 'unreported'} tokens ({usage.get('token_coverage')}) · "
              f"estimated cost {'unknown' if cost is None else f'USD {cost}'}")
    else:
        w.add("No planning or investigation requests were made.")

    w.heading("B. Defects")
    if not defects:
        w.add("No defects identified within the checks actually completed. Other behaviour remains unverified.")
    order = lambda d: (SEVERITY_ORDER.get(d["severity"], 9), d["id"])  # noqa: E731
    shown = 0
    for title, group in (("Confirmed defects", confirmed), ("Suspected defects (need review)", suspected)):
        if group:
            w.add(f"<b>{title}</b>", markup=True)
        for d in sorted(group, key=order):
            shown = _finding(w, d, by_id, data.get("run_id", ""), EVIDENCE_ROOT, pictures, shown)

    w.heading("C. Generated tests and results")
    w.add("Every action is also checked for uncaught exceptions, server errors, missing authorization and data "
          "that differs from storage. Filling a field or moving between pages is counted only when it fails.")
    for t in tests:
        start = len(w.story)
        w.add(f"<b>{t['id']} · {w.text(_outcome(t))}</b> · {w.text(t['objective'])}", markup=True)
        w.add(t["preconditions"] + " · " + t["action"], "small")
        w.add("Expected · " + t["expected"] + " (" + t["source"] + ")")
        w.add("Observed · " + (t["actual"] or "Interrupted before verification"))
        if quote := t.get("expectation"):
            outcome = {"met": "shown after the action", "unmet": "not shown after the action",
                       "uninformative": "already shown before the action"}[quote["result"]]
            w.add(f"Criterion {quote['requirement_id']} v{quote['version']} {quote['ref']}: "
                  f"\"{quote.get('quote') or quote.get('text', '')}\" was {outcome}.", "small")
        w.add("Related criteria · " + (", ".join(
            f"{r['requirement_id']} v{r['version']} {r['ref']}" for r in t["references"]) or "None"), "small")
        w.story[start:] = [KeepTogether(w.story[start:] + [Spacer(1, 4)])]

    w.heading("D. Exploration coverage")
    refs = {r["requirement_id"] for test in tests for r in test["references"]}
    w.add(f"Features tested: {covered['tested']}. Partly tested: {covered['partial']}. "
          f"Not tested: {covered['untested']}.")
    w.add(f"Related approved requirements retrieved · {len(refs)}. Relevance alone verifies no acceptance criteria.")
    if pages:
        rows = [["Page and role", "Features tested", "Not tested", "Untried actions remain"]]
        open_by_page = {page["page"]: page["open"] for page in pages}
        for name in dict.fromkeys([*open_by_page, *(item["page"] for item in inventory)]):
            found = [item for item in inventory if item["page"] == name]
            missed = sum(item["status"] == "untested" for item in found)
            rows.append([name, str(len(found) - missed), str(missed),
                         "Yes" if open_by_page.get(name, missed) else "No"])
        w.table(rows, [100, 26, 22, 26])

    w.heading("E. Untested functionality")
    untested = [item for item in inventory if item["status"] == "untested"]
    if not untested:
        w.add("Every discovered feature had at least one action. That is not every behaviour of each.")
    else:
        w.table([["Page and role", "Feature", "Why"]] + [
            [item["page"], item["feature"], item["reason"]] for item in untested[:LISTED]], [62, 76, 36])
        if len(untested) > LISTED:
            w.add(f"{len(untested) - LISTED} more are in the run.", "small")
    w.add("Pages the exploration never reached are not listed here, because nothing is known about them.")

    w.heading("F. Errors observed")
    for title, rows in (("Unexpected errors and warnings (evidence, not necessarily defects)",
                         [e for e in errors if not e["expected"]]),
                        ("Expected errors, including refusals", [e for e in errors if e["expected"]])):
        w.add(title, "sub")
        w.bullets([f"{e['test']} · {e['text']}" for e in rows[:40]])

    w.heading("G. Behaviour with no specification")
    unspecified = [t for t in checks if t["status"] == "unverified" and t.get("assertion") == "unknown"]
    w.bullets([f"{t['id']} · {t['action']}: {t['actual'][:200]}" for t in unspecified[:40]],
              "Every check had a rule or a quoted criterion to compare with.")

    w.heading("H. Limitations")
    w.add("Disposable loopback application · " + data.get("version", "unknown build") +
          " · synthetic accounts and data. Application inference and federated login are simulated.")
    if data.get("local"):
        w.add("Local planning provider. Mocked verification cannot establish DeepSeek performance.")
    w.add("External services, file uploads, arbitrary API calls and unsupported data contracts are outside the checks. "
          "Unverified behaviour, specification gaps and suspected findings require human review. Coverage is partial.")
    return w


def _render_session(session, records, pictures):
    if session.get("strategy", "regression") != "regression":
        return _exploration_report(session, pictures)
    writer = Writer()
    found = sessions.bugs_of(records)
    count = sessions.totals(records)
    unfinished = len(records) - count[PASSED] - count[FAILED]
    _masthead(writer, "Functional testing session report", "TF AI QCoE · all scenarios of one testing session")

    writer.heading("A. Executive summary")
    investigated = [r for r in records if r["run"] and r["run"].get("analysis")]
    writer.table(
        [
            ["Session ID", session["session_id"]],
            ["Requested by", session["requested_by"].get("name") or "Not recorded"],
            ["Started", _when(session.get("started_at"))],
            ["Finished", _when(session.get("finished_at"))],
            ["Duration", _duration(session.get("started_at"), session.get("finished_at"))],
            ["Testing environment", "Isolated test copy on this server, with mocked inference"],
            ["Result", writer.status(session["status"])],
        ],
        [42, 132], header=False,
    )
    writer.story.append(Spacer(1, 4))
    writer.add(session["summary"])
    if found:
        writer.add(f"{len(found)} bug{'s' if len(found) != 1 else ''} found. The most severe: {found[0]['bug_id']} "
                   f"({found[0]['severity']}), {found[0]['title']}.")
    elif unfinished:
        writer.add(f"No bug was found, but {unfinished} scenario{'s' if unfinished != 1 else ''} did not finish, "
                   "so what they cover is not verified.")
    else:
        writer.add("Every scenario passed: no bug was found in what they cover. Section G lists what they do not.")
    writer.story.append(Spacer(1, 4))
    writer.table(
        [["Scenarios", "Passed", "Failed", "Blocked", "Stopped", "Not run"],
         [str(len(records)), str(count[PASSED]), str(count[FAILED]), str(count[BLOCKED]), str(count[CANCELLED]),
          str(count["not_run"])]],
        [29, 29, 29, 29, 29, 29],
    )
    writer.story.append(Spacer(1, 4))
    writer.table(
        [["Bugs", "Critical", "High", "Medium", "Low"],
         [str(len(found)), *(str(sum(1 for b in found if b["severity"] == s)) for s in SEVERITIES)]],
        [34, 35, 35, 35, 35],
    )

    writer.heading("B. Tested features and results")
    rows = [["Feature", "Result", "Steps passed", "Criteria passed", "Time"]]
    for record in records:
        run, scenario = record["run"], record["scenario"]
        criteria = (run or {}).get("criteria") or []
        total = len(scenario.steps) if scenario else len(record["steps"])
        rows.append([
            record["entry"]["title"], writer.status(record["status"]),
            f"{sum(1 for s in record['steps'] if s['status'] == PASSED)} of {total}",
            f"{sum(1 for c in criteria if c['verdict'] == PASSED)} of {len(criteria)}" if criteria else "Not judged",
            _duration(run.get("started_at"), run.get("finished_at")) if run else "Not run",
        ])
    writer.table(rows, [62, 24, 28, 32, 28])
    for record in records:
        run = record["run"]
        writer.add(f"{record['entry']['title']}: {_label(record['status'])}", "sub")
        writer.add(bugs.outcome((run or {}).get("summary") or record["entry"]["summary"]) or "It was not run.")
        if run and run.get("criteria"):
            writer.story.append(Spacer(1, 3))
            writer.table(
                [["Criterion", "Requirement", "Severity", "Verdict"]]
                + [[c["criterion_id"], c["text"], _label(c.get("severity", "high")), writer.status(c["verdict"])]
                   for c in run["criteria"]],
                [22, 108, 20, 24],
            )
        for review in (run or {}).get("reviews", [])[-3:]:
            writer.add(f"Review: {_label(review['decision'])} by {review['name']} on {_when(review['at'])}"
                       + (f": {review['comment']}" if review.get("comment") else ""), "small")

    writer.heading("C. Detected bugs")
    if not found:
        writer.add("None.")
    for bug in found:
        writer.add(f"{bug['bug_id']} · {bug['severity'].capitalize()} · {bug['title']}", "sub")
        writer.table(
            [
                ["Feature", bug["feature"]],
                ["Step", bug["step"]],
                ["Expected", bug["expected"]],
                ["Actual", bug["actual"]],
                ["Error messages", "\n".join(bug["errors"]) or "No network or console error was recorded."],
                ["Suspected cause", bug["cause"] or bugs.NO_CAUSE],
                ["Recommended fix", bug["recommendation"]],
                ["Criteria failed", ", ".join(bug["criteria"]) or "None named"],
            ],
            [32, 142], header=False,
        )
        writer.add("Steps to reproduce", "sub")
        writer.bullets(bug["reproduce"])
        if bug["screenshots"]:
            writer.add("Screenshots (section E): " + ", ".join(bug["screenshots"]), "small")

    writer.heading("D. Network and console errors")
    _events_table(writer, records)

    writer.heading("E. Screenshots and evidence")
    _session_pictures(writer, records, pictures)

    writer.heading("F. Suspected root causes and recommended fixes")
    if not found:
        writer.add("No bug was found, so there is no cause to suspect and nothing to fix.")
    else:
        writer.table(
            [["Bug", "Suspected cause", "Recommended fix"]]
            + [[f"{b['bug_id']} ({b['severity']})",
                "\n".join([b["cause"] or bugs.NO_CAUSE, *(f"Model: {c}" for c in b["model_causes"])]),
                b["recommendation"]] for b in found],
            [24, 78, 72],
        )
        writer.add("Causes are suspicions drawn from what was recorded, not established facts.", "small")
    for record in investigated:
        analysis = record["run"]["analysis"]
        if analysis.get("unavailable"):
            writer.add(f"{record['entry']['title']}: a model investigation gave no result: {analysis['unavailable']}",
                       "small")

    writer.heading("G. Untested functionality")
    words = {"exercised": "Exercised", "partly_exercised": "Partly exercised", "not_exercised": "Not exercised",
             "no_scenario": "No scenario"}
    writer.table(
        [["Feature", "This session", "Not checked"]]
        + [[row["feature"], words[row["coverage"]], row["not_checked"]]
           for row in sessions.coverage_of(records)],
        [52, 28, 94],
    )
    not_run = [f"{r['entry']['title']}: {_label(r['status']).lower()}. "
               f"{bugs.outcome((r['run'] or {}).get('summary') or r['entry']['summary'])}"
               for r in records if r["status"] not in (PASSED, FAILED)]
    if not_run:
        writer.add("Scenarios that did not finish", "sub")
        writer.bullets(not_run)
    unverified = [f"{c['criterion_id']}: {c['text']}" for r in records for c in (r["run"] or {}).get("criteria") or []
                  if c["verdict"] == "not_verified"]
    if unverified:
        writer.add("Acceptance criteria not verified", "sub")
        writer.bullets(unverified)
    writer.add("Never covered by these tests", "sub")
    writer.bullets(list(coverage.NEVER_TESTED))

    writer.heading("H. How this session was executed")
    requests = sum((r["run"]["analysis"].get("requests") or 0) for r in investigated)
    asked = (f"A model was asked about {len(investigated)} failed scenario{'s' if len(investigated) != 1 else ''} "
             f"({requests} request{'s' if requests != 1 else ''}), within the configured limits."
             if investigated else "No model was asked to investigate; causes come from rules.")
    writer.add("Every scenario ran in turn against its own disposable copy of the application, with a throwaway "
               "database, synthetic people and mocked inference on loopback addresses, all removed afterwards. No "
               "live data was read or changed. " + asked)
    return writer


def build_session(session, records):
    """The report of a whole testing session as PDF bytes."""
    return _pdf(session["session_id"], f"Functional testing session {session['session_id']}",
                lambda pictures: _render_session(session, records, pictures))


def _store(target, pattern, data):
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    for old in REPORT_ROOT.glob(pattern):
        old.unlink(missing_ok=True)
    partial = target.with_suffix(".part")
    partial.write_bytes(data)
    partial.replace(target)


def ensure_session(store, session_id):
    """The stored report of a finished session, writing it first when needed. None while it runs."""
    session = store.get_session(session_id)
    if session is None or session["status"] not in FINISHED:
        return None
    runs = store.session_runs(session_id)
    stamp = (f"r{sum(len(r.get('reviews') or []) for r in runs)}"
             f"a{sum(1 for r in runs if r.get('analysis'))}")
    target = REPORT_ROOT / f"{session_id}-full-{stamp}.pdf"
    with _building:
        if not target.is_file():
            records = sessions.gather(store, session, events_of=FINISHED)
            _store(target, f"{session_id}-full-*.pdf", build_session(session, records))
    return target


def write_session(store, session_id):
    """Made as soon as a session finishes. A fault here never changes a result."""
    try:
        ensure_session(store, session_id)
    except Exception:
        log.exception("could not write the report of %s", session_id)


