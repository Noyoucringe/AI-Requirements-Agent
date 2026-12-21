"""One report, and one workbook, for one application tested on one or more device profiles.

Entries are ``(session, reviews)`` for finished autonomous or environment sessions. Nothing here reads the application: every
number comes from what the sessions recorded. A device that was not tested is shown as "not tested", never as passing.
Device profiles are browser emulation; the report says so wherever it names one.
"""

from io import BytesIO
from urllib.parse import urlsplit

from openpyxl import Workbook
from reportlab.platypus import PageBreak, Spacer

from . import devices, workbook
from .reports import (
    EVIDENCE_ROOT,
    LISTED,
    SEVERITY_ORDER,
    Writer,
    _duration,
    _finding,
    _label,
    _masthead,
    _pdf,
    _when,
)

BUILT_IN = "Requirements Studio (isolated test copy)"
DEVICE_ORDER = ("desktop", "android", "iphone", "tablet")


def public_url(url):
    """The address with only scheme, host, port and path: no user name, password, query or fragment, which may carry a
    token or a session."""
    if not url:
        return "An isolated copy on the testing server"
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{parts.path}".rstrip("/") or url.split("?")[0]


def device_of(session):
    return session.get("device") or (session.get("exploration") or {}).get("device") or "desktop"


def application_of(session):
    environment = session.get("environment") or {}
    return environment.get("name") or BUILT_IN, public_url(environment.get("base_url", ""))


def entries_sorted(entries):
    return sorted(entries, key=lambda e: (DEVICE_ORDER.index(device_of(e[0])) if device_of(e[0]) in DEVICE_ORDER else 9,
                                          e[0]["session_id"]))


def model(entries):
    """What the report is about, from sessions that were run: per device totals, defects grouped across devices, the
    checks, requirement references and the features that stayed untested."""
    entries = entries_sorted(entries)
    first = entries[0][0]
    name, url = application_of(first)
    shown = []
    for session, _ in entries:
        data = session.get("exploration") or {}
        tests = data.get("tests", [])
        checks = [t for t in tests if t.get("kind", "test") == "test" or t["status"] == "failed"]
        usage = data.get("usage", {})
        shown.append({
            "device": device_of(session), "label": devices.label(device_of(session)), "session": session,
            "data": data, "counts": {k: sum(t["status"] == k for t in checks)
                                     for k in ("passed", "failed", "blocked", "unverified")},
            "features": len(data.get("inventory", [])), "tokens": usage.get("total_tokens") or 0,
            "requests": usage.get("attempts", 0), "cost": usage.get("estimated_cost_usd"),
        })
    groups = {}
    for entry, (session, reviews) in zip(shown, entries, strict=True):
        for d in entry["data"].get("defects", []):
            if d["status"] == "dismissed":
                continue
            group = groups.setdefault((d["rule"], d["feature"]), {"first": d, "entry": entry, "devices": {}, "key": (d["rule"], d["feature"])})
            group["devices"].setdefault(entry["device"], (d, reviews.get(d["id"]) or {}))
            if SEVERITY_ORDER.get(d["severity"], 9) < SEVERITY_ORDER.get(group["first"]["severity"], 9):
                group["first"] = d
    ordered = sorted(groups.values(), key=lambda g: (SEVERITY_ORDER.get(g["first"]["severity"], 9), g["first"]["feature"]))
    return {"application": name, "url": url, "entries": entries, "shown": shown, "defects": ordered}


def traceability(m):
    """One row per approved criterion that any check was tied to, across devices."""
    rows = {}
    for entry in m["shown"]:
        for t in entry["data"].get("tests", []):
            refs = list(t.get("references") or [])
            if quote := t.get("expectation"):
                refs.append(quote)
            for r in refs:
                key = (r.get("requirement_id") or r.get("requirement") or "", r.get("version", ""), r.get("ref") or r.get("criterion") or "")
                if not key[0]:
                    continue
                row = rows.setdefault(key, {"checks": set(), "passed": 0, "failed": 0, "other": 0, "devices": set()})
                if t["id"] in row["checks"] and entry["device"] in row["devices"]:
                    continue
                row["checks"].add(t["id"])
                row["devices"].add(entry["device"])
                row["passed" if t["status"] == "passed" else "failed" if t["status"] == "failed" else "other"] += 1
    return rows


def workbook_bytes(entries):
    m = model(entries)
    book = Workbook()
    book.remove(book.active)
    shown = m["shown"]
    total = lambda k: sum(e["counts"][k] for e in shown)  # noqa: E731
    summary = [
        ("Application", m["application"]), ("Address (sanitized)", m["url"]),
        ("Devices tested", ", ".join(e["label"] for e in shown)),
        ("Device note", devices.NOTE + " Device profiles are the same browser at another screen size."),
        ("Sessions", ", ".join(e["session"]["session_id"] for e in shown)),
        ("Checks passed", total("passed")), ("Checks failed", total("failed")), ("Blocked", total("blocked")),
        ("Unverified", total("unverified")), ("Distinct defects", len(m["defects"])),
        ("Model requests", sum(e["requests"] for e in shown)),
        ("Tokens", sum(e["tokens"] for e in shown) or "unreported"),
        ("Note", "A partial exploration. Nothing is claimed about functionality it did not test."),
    ]
    workbook.sheet(book, "Summary", ("Item", "Value"), summary, (28, 90))
    workbook.sheet(book, "Test cases", ("Device", "Id", "Status", "Kind", "Objective", "Action", "Expected", "Authority", "Actual", "Why"),
                   [(e["label"], t["id"], t["status"], t.get("kind", "test"), t.get("objective"), t.get("action"),
                     t.get("expected"), t.get("authority") or t.get("source"), t.get("actual"), t.get("reason"))
                    for e in shown for t in e["data"].get("tests", [])], (24, 8, 12, 12, 40, 40, 40, 16, 50, 40))
    rows = []
    for g in m["defects"]:
        for device, (d, review) in sorted(g["devices"].items(), key=lambda kv: DEVICE_ORDER.index(kv[0]) if kv[0] in DEVICE_ORDER else 9):
            issue = review.get("issue") or {}
            rows.append((devices.label(device), d["id"], d["severity"], review.get("state", "pending_review"), d["feature"],
                         d["description"], d["expected"], d["actual"],
                         "\n".join(f"{n}. {s}" for n, s in enumerate(d.get("steps") or [], 1)), d.get("cause"),
                         ", ".join(d.get("screenshots") or []), d.get("requirement") or "", issue.get("key", "")))
    workbook.sheet(book, "Defects", ("Device", "Id", "Severity", "Review", "Feature", "Description", "Expected", "Actual", "Steps",
                                     "Suspected cause", "Screenshots", "Requirement", "Issue"),
                   rows, (24, 8, 10, 18, 30, 36, 36, 40, 50, 24, 30, 24, 14))
    tested = [e["device"] for e in shown]
    compare = [(g["first"]["severity"], g["first"]["feature"],
                *[("Found" if d in g["devices"] else "Not found") if d in tested else "Not tested" for d in DEVICE_ORDER])
               for g in m["defects"]]
    compare += [("", "", *[""] * 4)] + [
        (k.capitalize() + " checks", "", *[next((e["counts"][k] for e in shown if e["device"] == d), "Not tested")
                                          for d in DEVICE_ORDER]) for k in ("passed", "failed", "unverified")]
    workbook.sheet(book, "Device comparison", ("Severity / measure", "Feature", *[devices.label(d) for d in DEVICE_ORDER]),
                   compare, (22, 40, 22, 22, 22, 22))
    trace = traceability(m)
    workbook.sheet(book, "Requirement traceability", ("Requirement", "Version", "Criterion", "Checks", "Passed", "Failed", "Other", "Devices"),
                   [(k[0], k[1], k[2], len(v["checks"]), v["passed"], v["failed"], v["other"],
                     ", ".join(devices.label(d) for d in DEVICE_ORDER if d in v["devices"])) for k, v in sorted(trace.items())],
                   (22, 9, 12, 8, 8, 8, 8, 50))
    workbook.sheet(book, "Coverage", ("Device", "Feature", "Page", "Status"),
                   [(e["label"], i.get("feature") or i.get("name"), i.get("page"), i["status"])
                    for e in shown for i in e["data"].get("inventory", [])], (24, 50, 30, 12))
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def render(entries, pictures):
    m = model(entries)
    shown, first = m["shown"], m["shown"][0]["session"]
    w = Writer()
    # Cover page.
    _masthead(w, "Functional testing report", "TF AI QCoE · AI Functional Testing Agent")
    w.story.append(Spacer(1, 40))
    w.add(m["application"], "title")
    w.add(m["url"], "small")
    w.story.append(Spacer(1, 14))
    w.table([
        ["Application", m["application"]], ["Address (sanitized)", m["url"]],
        ["Device profiles", "; ".join(e["label"] for e in shown)],
        ["Requested by", first["requested_by"].get("name") or "Not recorded"],
        ["Tested", _when(min((e["session"].get("started_at") for e in shown if e["session"].get("started_at")), default=None))],
        ["Sessions", ", ".join(e["session"]["session_id"] for e in shown)],
    ], [42, 132], header=False)
    w.story.append(Spacer(1, 10))
    w.add(devices.NOTE + " A device profile is the same browser at another screen size, with touch input and the device's "
          "user-agent. It finds layout and responsiveness problems; it does not run a native Android or iOS application.", "small")
    w.story.append(PageBreak())

    w.heading("A. Executive summary")
    rows = [["Device", "Result", "Passed", "Failed", "Blocked", "Unverified", "Features found", "Duration"]]
    for e in shown:
        s = e["session"]
        rows.append([e["label"], w.status(s["status"]), str(e["counts"]["passed"]), str(e["counts"]["failed"]),
                     str(e["counts"]["blocked"]), str(e["counts"]["unverified"]), str(e["features"]),
                     _duration(s.get("started_at"), s.get("finished_at"))])
    w.table(rows, [44, 20, 15, 15, 16, 20, 22, 22])
    w.story.append(Spacer(1, 4))
    by_severity = {}
    for g in m["defects"]:
        by_severity[g["first"]["severity"]] = by_severity.get(g["first"]["severity"], 0) + 1
    w.add(f"{len(m['defects'])} distinct defects: " + (", ".join(f"{n} {_label(k)}" for k, n in sorted(
        by_severity.items(), key=lambda kv: SEVERITY_ORDER.get(kv[0], 9))) or "none") + ".")
    w.add("This exploration is partial. Nothing is claimed about functionality it did not test. A defect that is "
          "not listed for a device may simply not have been reached on it.")

    w.heading("B. Defects by severity")
    if not m["defects"]:
        w.add("No defects identified within the checks actually completed. Other behaviour remains unverified.")
    shown_pictures, severity = 0, None
    for g in m["defects"]:
        d = g["first"]
        if d["severity"] != severity:
            severity = d["severity"]
            w.add(f"{_label(severity)} severity", "sub")
        found_on = [devices.label(x) for x in DEVICE_ORDER if x in g["devices"]]
        missing = [devices.label(e["device"]) for e in shown if e["device"] not in g["devices"]]
        w.add("Found on: " + ", ".join(found_on) + ("  ·  not found on: " + ", ".join(missing) if missing else ""), "small")
        owner = g["entry"] if g["entry"]["device"] in g["devices"] else shown[0]
        by_id = {t["id"]: t for t in owner["data"].get("tests", [])}
        shown_pictures = _finding(w, g["devices"].get(owner["device"], (d, {}))[0], by_id,
                                  owner["data"].get("run_id", ""), EVIDENCE_ROOT, pictures, shown_pictures)

    w.heading("C. Device comparison")
    if len(shown) > 1:
        tested = [e["device"] for e in shown]
        rows = [["Defect", *[e["label"].split(" (")[0] for e in shown]]]
        for g in m["defects"]:
            rows.append([g["first"]["feature"], *[("Found" if e["device"] in g["devices"] else "Not found") for e in shown]])
        w.table(rows, [64, *[110 / len(tested)] * len(tested)])
    else:
        w.add("One device profile was tested. Run the same application on another profile to compare.")

    w.heading("D. Requirement traceability")
    trace = traceability(m)
    if trace:
        w.table([["Requirement", "Criterion", "Checks", "Passed", "Failed", "Devices"]] + [
            [k[0] + (f" v{k[1]}" if k[1] else ""), k[2], str(len(v["checks"])), str(v["passed"]), str(v["failed"]),
             ", ".join(devices.label(d).split(" (")[0] for d in DEVICE_ORDER if d in v["devices"])]
            for k, v in sorted(trace.items())][:LISTED], [46, 22, 18, 18, 18, 52])
    else:
        w.add("No check was tied to an approved requirement criterion in these sessions.")

    w.heading("E. Untested functionality")
    rows = [[e["label"].split(" (")[0], i["page"], i["feature"], i["reason"]]
            for e in shown for i in e["data"].get("inventory", []) if i["status"] == "untested"]
    if rows:
        w.table([["Device", "Page and role", "Feature", "Why"]] + rows[:LISTED], [26, 48, 56, 44])
    else:
        w.add("Every discovered feature had at least one action. That is not every behaviour of each.")
    w.add("Pages the exploration never reached are not listed here, because nothing is known about them.", "small")

    w.heading("F. AI usage and cost")
    rows = [["Device", "Requests", "Tokens", "Estimated cost"]]
    for e in shown:
        cost = e["cost"]
        rows.append([e["label"].split(" (")[0], str(e["requests"]), str(e["tokens"] or "unreported"),
                     "unknown" if cost is None else f"USD {cost}"])
    w.table(rows, [60, 30, 40, 44])
    w.add("A local or mocked provider cannot establish the performance of a production model.", "small")

    w.heading("G. Limitations")
    w.add(devices.NOTE + " Pages are checked at the screen size of each profile only.")
    w.add("External services, arbitrary API calls and unsupported data contracts are outside the checks. Unverified "
          "behaviour and suspected findings require human review. Coverage is partial.")
    return w


def pdf_bytes(entries):
    first = entries_sorted(entries)[0][0]
    return _pdf(first["session_id"], "Functional testing report", lambda pictures: render(entries, pictures))
