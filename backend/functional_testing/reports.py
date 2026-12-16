"""The PDF execution report of one finished run, built only from what the run recorded.

Two variants. The full one is for people who may read the run (``functional_tests.read``). The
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
from . import diagnostics
from .redaction import Redactor
from .scenarios import SCENARIOS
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
    if LOGO.is_file():
        with Picture.open(LOGO) as logo:
            writer.story.append(Image(str(LOGO), width=10 * mm * logo.width / logo.height, height=10 * mm,
                                      hAlign="LEFT"))
    else:
        writer.add("<b>Thought Frameworks</b>", markup=True)
    writer.story.append(Spacer(1, 6))
    writer.add("Functional test execution report", "title")
    writer.add("TF AI QCoE" + ("" if detailed else " · summary for reporting, without evidence"), "small")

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


def build(run, steps, plan=None, project_name=None, detailed=True, events=()):
    """The report as PDF bytes."""

    def page(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#64737F"))
        canvas.drawString(18 * mm, 10 * mm, f"Thought Frameworks · {run['run_id']}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")
        canvas.setFillColor(ACCENT)
        canvas.rect(0, A4[1] - 3 * mm, A4[0], 3 * mm, fill=1, stroke=0)
        canvas.restoreState()

    for pictures in (True, False):
        writer = _render(run, steps, plan, project_name, detailed, pictures, list(events))
        out = io.BytesIO()
        SimpleDocTemplate(
            out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
            title=f"Functional test report {run['run_id']}", author="TF AI QCoE",
        ).build(writer.story, onFirstPage=page, onLaterPages=page)
        data = out.getvalue()
        if len(data) <= MAX_BYTES:
            break
    return data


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
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        for old in REPORT_ROOT.glob(f"{run_id}-{variant}-r*.pdf"):
            old.unlink(missing_ok=True)
        partial = target.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(target)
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
    for path in REPORT_ROOT.glob("FTR-*"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError as exc:
            log.warning("could not remove an old report: %s", type(exc).__name__)


