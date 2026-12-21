"""Smoke-test import: sheets are data, steps are a fixed grammar, and a suite is approved before it could run."""

import io

import pytest
from openpyxl import Workbook

from backend.functional_testing import heal, smoke

from .test_functional_testing import BASE, enabled_world

CSV = (
    "Test ID,Name,Procedure,Expected Results\n"
    'TC-1,Open list,"open /customers\nexpect text ""Customers""",Shown\n'
    'TC-2,Register,"1. open /customers/new\n2. fill ""First name"" with ""Test""\n3. click ""Register customer""\n'
    '4. expect text ""Customer registered.""",\n'
    'TC-3,Unsafe,"open https://evil.example/x\nfill ""Password"" with ""x""\n=cmd|calc",\n'
)


def test_a_sheet_is_mapped_by_header_and_each_case_is_checked_against_the_grammar():
    shown = smoke.preview("cases.csv", CSV.encode())
    assert shown["mapping"] == {"case_id": 0, "title": 1, "steps": 2, "expected": 3}
    good, also, bad = shown["cases"]
    assert good["problems"] == [] and [s["kind"] for s in good["steps"]] == ["open", "expect_text"]
    assert also["problems"] == [] and also["steps"][1] == {"kind": "fill", "label": "First name", "value": "Test"}
    # An address of another site, a secret field and a formula are refused, not interpreted.
    assert len(bad["problems"]) == 3 and bad["steps"] == []
    assert any("secret" in p for p in bad["problems"])


def test_an_excel_file_is_read_as_text_and_limits_are_enforced():
    book = Workbook()
    page = book.active
    page.append(["ID", "Title", "Steps"])
    page.append(["A", "Formula title", 'open /\nexpect text "Home"'])
    page.append(["B", "=1+1", 'open /\nexpect text "Home"'])
    out = io.BytesIO()
    book.save(out)
    shown = smoke.preview("cases.xlsx", out.getvalue())
    assert shown["total"] == 2 and shown["cases"][0]["problems"] == []
    with pytest.raises(smoke.Refused):
        smoke.preview("cases.xlsx", b"not a workbook")
    with pytest.raises(smoke.Refused):
        smoke.preview("cases.exe", b"MZ")
    with pytest.raises(smoke.Refused):
        smoke.preview("big.csv", b"a,b\n" + b"x" * (smoke.MAX_BYTES + 1))
    with pytest.raises(smoke.Refused):
        smoke.build([["a", "b"], ["1", "2"]], {"title": 0})


def test_a_suite_is_saved_pending_and_approved_only_whole_and_current(provider_server):
    with enabled_world(provider_server[0]) as world:
        su, qe = world.user("su"), world.user("qe")
        url, project = BASE + "/smoke", world.ids["PA1"]
        files = lambda text, name="cases.csv": {"file": (name, text.encode(), "text/csv")}  # noqa: E731
        assert qe.post(url + "/preview", data={"project_id": project}, files=files(CSV)).status_code == 403
        assert su.get(url + "/template.csv").status_code == 200
        looked = su.post(url + "/preview", data={"project_id": project}, files=files(CSV))
        assert looked.status_code == 200 and looked.json()["total"] == 3
        assert su.post(url + "/preview", data={"project_id": "PROJECT-nope"}, files=files(CSV)).status_code in (403, 404)
        made = su.post(url, data={"project_id": project}, files=files(CSV))
        assert made.status_code == 201, made.text
        suite = made.json()
        assert suite["state"] == "pending_review"
        assert su.post(url, data={"project_id": project}, files=files(CSV)).status_code == 409  # same file again
        # A suite with an unreadable case cannot be approved; a clean one can, once, at the version seen.
        assert su.post(f"{url}/{suite['suite_id']}/approve", json={"version": 1}).status_code == 409
        clean = CSV.split("TC-3")[0]
        good = su.post(url, data={"project_id": project}, files=files(clean)).json()
        assert su.post(f"{url}/{good['suite_id']}/approve", json={"version": 9}).status_code == 409
        assert su.post(f"{url}/{good['suite_id']}/approve", json={"version": 1}).json()["state"] == "approved"
        assert su.post(f"{url}/{good['suite_id']}/approve", json={"version": 2}).status_code == 409
        assert world.count("audit_logs", {"action": "functional_test.smoke_approved"}) == 1


def test_a_missing_control_is_replaced_only_when_it_is_plainly_the_same_one():
    page = [{"role": "button", "name": "Register customer"}, {"role": "button", "name": "Cancel"},
            {"role": "textbox", "name": "Email address"}]
    assert heal.heal({"label": "Cancel", "role": "button"}, page)[0] == "found"
    kind, control, note = heal.heal({"label": "Register new customer", "role": "button"}, page)
    assert kind == "healed" and control["name"] == "Register customer" and "this run only" in note
    for step in ({"label": "Delete everything", "role": "button"}, {"label": "Cancel", "role": "textbox"}):
        kind, control, why = heal.heal(step, page)
        assert kind == "refused" and control is None and why
    close = [{"role": "button", "name": "Save draft"}, {"role": "button", "name": "Save drafts"}]
    assert heal.heal({"label": "Save drafted", "role": "button"}, close)[0] == "refused"  # ambiguous: never silent
