"""One report over several device profiles: the cover, severity grouping, device comparison, traceability and the workbook.

Sessions are synthetic records. Nothing runs a browser. A device that was not tested is never shown as passing."""

import io
from datetime import UTC, datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from backend.functional_testing import consolidated

from .test_defect_review import DEFECT
from .test_functional_testing import BASE, enabled_world

ENV = {"environment_id": "TE-" + "1" * 32, "name": "Golf staging",
       "base_url": "https://user:hunter2@golf.example.test:8443/app/?token=SECRET123#frag"}


def defect(ident, feature, severity="high", rule="input"):
    return {**DEFECT, "id": ident, "feature": feature, "severity": severity, "rule": rule, "status": "suspected",
            "actual": "The page is wider than a screen.", "requirement": ""}


def make_session(device, defects, passed, failed, sid):
    return {"session_id": "FTS-" + sid * 32, "status": "failed", "summary": "Done", "device": device, "environment": ENV,
            "requested_by": {"name": "Super"}, "started_at": datetime(2026, 12, 21, 9, tzinfo=UTC),
            "finished_at": datetime(2026, 12, 21, 9, 5, tzinfo=UTC),
            "exploration": {"device": device, "run_id": "FTR-x", "defects": defects,
                            "tests": [{"id": f"T{n:03d}", "status": "passed", "kind": "test", "objective": "o", "action": "a",
                                       "expected": "e", "actual": "ok", "source": "requirement", "references": [
                                           {"requirement_id": "REQ-1", "version": 1, "ref": "AC-1"}]} for n in range(passed)]
                            + [{"id": f"T9{n:02d}", "status": "failed", "kind": "test", "objective": "o", "action": "a",
                                "expected": "e", "actual": "bad", "source": "rule", "references": []} for n in range(failed)],
                            "inventory": [{"feature": "link Orders", "page": "/", "status": "untested", "reason": "not reached"}],
                            "usage": {"attempts": 2, "total_tokens": 50, "estimated_cost_usd": 0.01}}}


@pytest.fixture
def pair():
    desktop = make_session("desktop", [defect("BUG-1", "textbox Quantity", "medium")], 3, 1, "a")
    phone = make_session("android", [defect("BUG-1", "textbox Quantity", "medium"),
                                   defect("BUG-2", "Page width (Cart)", "high", "layout")], 2, 2, "b")
    return [(phone, {}), (desktop, {})]  # given out of order on purpose


def test_the_address_loses_credentials_query_and_fragment():
    assert consolidated.public_url(ENV["base_url"]) == "https://golf.example.test:8443/app"
    assert "SECRET123" not in consolidated.public_url(ENV["base_url"]) and "hunter2" not in consolidated.public_url(ENV["base_url"])
    assert consolidated.public_url("") == "An isolated copy on the testing server"


def test_defects_are_grouped_across_devices_and_ordered_by_severity(pair):
    m = consolidated.model(pair)
    assert [e["device"] for e in m["shown"]] == ["desktop", "android"]
    assert [g["first"]["feature"] for g in m["defects"]] == ["Page width (Cart)", "textbox Quantity"]
    quantity = m["defects"][1]
    assert set(quantity["devices"]) == {"desktop", "android"}
    assert set(m["defects"][0]["devices"]) == {"android"}


def test_the_workbook_compares_devices_traces_requirements_and_says_what_was_not_tested(pair):
    book = load_workbook(BytesIO(consolidated.workbook_bytes(pair)))
    assert book.sheetnames == ["Summary", "Test cases", "Defects", "Device comparison", "Requirement traceability", "Coverage"]
    summary = dict(book["Summary"].iter_rows(min_row=2, values_only=True))
    assert summary["Address (sanitized)"] == "https://golf.example.test:8443/app"
    assert "not native" in summary["Device note"]
    rows = list(book["Device comparison"].iter_rows(min_row=1, values_only=True))
    header = rows[0]
    assert header[2:] == ("Desktop", "Android phone (Pixel 7 emulation)", "iPhone (iPhone 14 emulation)", "Tablet (iPad emulation)")
    layout = next(r for r in rows if r[1] == "Page width (Cart)")
    assert layout[2:] == ("Not found", "Found", "Not tested", "Not tested")
    passed = next(r for r in rows if r[0] == "Passed checks")
    assert passed[2:] == (3, 2, "Not tested", "Not tested")
    trace = list(book["Requirement traceability"].iter_rows(min_row=2, values_only=True))
    assert trace[0][:3] == ("REQ-1", 1, "AC-1") and trace[0][3] >= 3
    assert {c.value for c in book["Test cases"]["A"][1:]} == {"Desktop", "Android phone (Pixel 7 emulation)"}
    for page in book:
        for line in page.iter_rows():
            for cell in line:
                assert cell.data_type != "f"


def test_the_pdf_has_a_cover_severity_groups_devices_and_no_secret(pair):
    data = consolidated.pdf_bytes(pair)
    reader = PdfReader(io.BytesIO(data))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert data[:5] == b"%PDF-" and len(reader.pages) >= 3
    for wanted in ("Functional testing report", "Golf staging", "https://golf.example.test:8443/app", "Device profiles",
                   "not native", "High severity", "Medium severity", "Found on:", "Device comparison", "Requirement traceability",
                   "Untested functionality", "AI usage and cost", "Not found"):
        assert wanted in text, wanted
    assert "SECRET123" not in text and "hunter2" not in text
    assert text.index("High severity") < text.index("Medium severity")


@pytest.mark.explicit_scope
def test_the_report_is_served_for_sessions_of_one_application_only(provider_server):
    with enabled_world(provider_server[0]) as world:
        app = world.client.app
        store = app.state.functional.runs
        a = make_session("desktop", [defect("BUG-1", "textbox Quantity")], 2, 1, "c")
        b = make_session("iphone", [], 2, 0, "d")
        other = make_session("tablet", [], 1, 0, "e")
        other["environment"] = {**ENV, "environment_id": "TE-" + "2" * 32}
        for row in (a, b, other):
            store.sessions.insert_one({**row, "organization_id": app.state.store.org_id, "strategy": "autonomous",
                                       "active": False, "created_at": datetime.now(UTC)})
        su, qe = world.user("su"), world.user("qe")
        url = f"{BASE}/../reports/consolidated"
        url = url.replace("/functional-tests/../reports", "/functional-tests/reports")
        ids = f"sessions={a['session_id']}&sessions={b['session_id']}"
        pdf = su.get(f"{url}.pdf?{ids}")
        assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-", pdf.text
        sheet = su.get(f"{url}.xlsx?{ids}")
        assert sheet.status_code == 200 and sheet.content[:2] == b"PK"
        assert su.get(f"{url}.xlsx?sessions={a['session_id']}&sessions={other['session_id']}").status_code == 422
        assert su.get(f"{url}.xlsx?sessions={a['session_id']}&sessions={a['session_id']}").status_code == 200  # one session twice is one
        assert su.get(f"{url}.xlsx?sessions=nope").status_code in (404, 422)
        assert qe.get(f"{url}.pdf?{ids}").status_code in (403, 404)
        assert world.count("audit_logs", {"action": "functional_test.consolidated_report_downloaded"}) == 1
