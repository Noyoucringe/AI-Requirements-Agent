"""Defect review, the Jira adapter (against a mock tracker only) and the Excel report."""

import os
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from pymongo import MongoClient

from backend.functional_testing import defects, workbook
from backend.functional_testing.jira import Jira, JiraError

from .fixtures.jira_mock import MockJira
from .test_functional_testing import BASE, enabled_world

DEFECT = {
    "id": "BUG-1", "rule": "requirement", "feature": "textbox Name", "role": "tester", "severity": "high",
    "status": "suspected", "description": "A rule was broken.", "expected": "Refused", "actual": "=HYPERLINK(\"http://x\")",
    "test": "T001", "cause": "Unknown", "recommendation": "", "preconditions": "", "steps": ["Open the form", "+Enter a value"],
    "diagnostics": {}, "screenshots": ["a.png"], "requirement": "REQ-1 AC-1 v1", "authority": "requirement",
}


def session(**changes):
    return {"session_id": "FTS-" + "a" * 32, "project_id": "PA1", "status": "failed", "summary": "Done",
            "exploration": {"tests": [{"id": "T001", "status": "failed", "objective": "@cmd", "action": "x", "expected": "y",
                                      "actual": "-1+1", "source": "requirement"}],
                            "defects": [DEFECT], "inventory": [{"feature": "textbox Name", "page": "/", "status": "tested"}],
                            "usage": {"attempts": 3, "total_tokens": 90}}, **changes}


class TestStore:
    @pytest.fixture
    def store(self):
        client = MongoClient(os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017"))
        name = f"requirements_studio_test_{uuid4().hex[:12]}"
        found = defects.DefectStore(client[name])
        found.setup()
        yield found
        client.drop_database(name)
        client.close()

    def test_a_decision_is_recorded_once_and_cannot_be_overwritten_by_a_stale_reviewer(self, store):
        org, row = "org", session()
        assert store.decide(org, row, "BUG-1", defects.INVESTIGATE, "Cannot repeat it", {"name": "A"}, 0) == 1
        with pytest.raises(defects.Conflict):
            store.decide(org, row, "BUG-1", defects.APPROVED, "", {"name": "B"}, 0)  # both saw nothing
        with pytest.raises(defects.Conflict):
            store.decide(org, row, "BUG-1", defects.APPROVED, "", {"name": "B"}, 7)  # stale version
        assert store.decide(org, row, "BUG-1", defects.APPROVED, "", {"name": "B"}, 1) == 2
        with pytest.raises(defects.Conflict):  # a decision is final once approved
            store.decide(org, row, "BUG-1", defects.REJECTED, "changed my mind", {"name": "B"}, 2)
        got = store.get(org, row["session_id"], "BUG-1")
        assert [h["state"] for h in got["history"]] == [defects.INVESTIGATE, defects.APPROVED]

    def test_a_note_is_required_to_reject_or_to_ask_for_investigation(self, store):
        with pytest.raises(defects.Conflict):
            store.decide("org", session(), "BUG-1", defects.REJECTED, " ", {"name": "A"}, 0)

    def test_the_issue_is_remembered_once(self, store):
        org, row = "org", session()
        store.decide(org, row, "BUG-1", defects.APPROVED, "", {"name": "A"}, 0)
        assert store.record_issue(org, row["session_id"], "BUG-1", {"key": "QA-1", "url": "u"}, {"name": "A"})
        assert not store.record_issue(org, row["session_id"], "BUG-1", {"key": "QA-2", "url": "u"}, {"name": "A"})


def test_the_tracker_is_asked_before_an_issue_is_made_and_one_defect_never_makes_two():
    label = defects.label_of("org", "FTS-1", "BUG-1")
    issue = defects.issue_of(DEFECT, session(), label)
    with MockJira() as tracker:
        client = Jira(tracker.url, "QA", (tracker.user, tracker.secret), allow_loopback=True)
        first = client.publish(issue, label)
        second = client.publish(issue, label)
        assert first[2] is True and second[2] is False and first[0] == second[0] == "QA-1"
        assert len(tracker.issues) == 1
        assert label in tracker.issues[0]["fields"]["labels"]
        body = tracker.issues[0]["fields"]["description"]
        assert "a.png" in body and "Evidence" in body
        client.close()


def test_a_wrong_account_or_an_unreachable_tracker_is_reported_without_the_credential():
    with MockJira() as tracker:
        bad = Jira(tracker.url, "QA", (tracker.user, "wrong-secret-value"), allow_loopback=True)
        with pytest.raises(JiraError) as refused:
            bad.find("x")
        assert "wrong-secret-value" not in str(refused.value)
        tracker.fail_next = 1
        good = Jira(tracker.url, "QA", (tracker.user, tracker.secret), allow_loopback=True)
        with pytest.raises(JiraError, match="503"):
            good.find("x")
    with pytest.raises(JiraError):
        Jira("http://127.0.0.1:9", "QA", ("u", "s"), allow_loopback=False)  # loopback not allowed here
    with pytest.raises(JiraError):
        Jira("https://169.254.169.254", "QA", ("u", "s"))


def test_the_workbook_never_contains_a_formula():
    data = workbook.build(session(), {"BUG-1": {"state": "approved", "issue": {"key": "QA-1"}}})
    book = load_workbook(BytesIO(data))
    assert book.sheetnames == ["Summary", "Test cases", "Defects", "Device comparison", "Requirement traceability", "Coverage"]
    for page in book:
        for line in page.iter_rows():
            for cell in line:
                assert cell.data_type != "f", (page.title, cell.coordinate, cell.value)
                if isinstance(cell.value, str):
                    assert not cell.value.startswith(("=", "+", "-", "@")), (page.title, cell.coordinate)
    defect_row = [c.value for c in book["Defects"][2]]
    assert defect_row[3] == "approved" and defect_row[-1] == "QA-1"
    assert defect_row[7].startswith("'=HYPERLINK")


@pytest.mark.explicit_scope
def test_only_an_approved_defect_is_published_and_only_by_the_super_user(provider_server, monkeypatch):
    with enabled_world(provider_server[0]) as world, MockJira() as tracker:
        app = world.client.app
        cfg = app.state.functional.cfg
        object.__setattr__(cfg, "functional_tests_jira_url", tracker.url)
        object.__setattr__(cfg, "functional_tests_jira_project", "QA")
        object.__setattr__(cfg, "functional_tests_jira_credential", "TRACKER")
        object.__setattr__(cfg, "functional_tests_jira_allow_loopback", True)
        env = {"FUNCTIONAL_TESTS_CRED_TRACKER_USER": tracker.user, "FUNCTIONAL_TESTS_CRED_TRACKER_SECRET": tracker.secret}
        store = app.state.functional.runs
        row = {**session(), "organization_id": app.state.store.org_id, "requested_by": {"name": "Super"},
               "strategy": "autonomous", "active": False, "created_at": datetime.now(UTC)}
        store.sessions.insert_one(row)
        sid = row["session_id"]
        su, qe = world.user("su"), world.user("qe")
        base = f"{BASE}/sessions/{sid}"
        for key, value in env.items():
            monkeypatch.setenv(key, value)

        got = su.get(f"{base}/defects")
        assert got.status_code == 200, got.text
        listed = got.json()["defects"]
        assert listed[0]["review"]["state"] == "pending_review"
        assert su.post(f"{base}/defects/BUG-1/publish").status_code == 409  # nothing approved
        assert qe.post(f"{base}/defects/BUG-1/review", json={"decision": "approved"}).status_code in (403, 404)
        assert su.post(f"{base}/defects/BUG-1/review", json={"decision": "rejected"}).status_code == 409  # needs a note
        approved = su.post(f"{base}/defects/BUG-1/review", json={"decision": "approved", "note": "Reproduced."})
        assert approved.status_code == 200 and approved.json()["version"] == 1
        assert tracker.calls == []  # nothing reached the tracker before publishing

        made = su.post(f"{base}/defects/BUG-1/publish")
        assert made.status_code == 200 and made.json()["created"] is True, made.text
        again = su.post(f"{base}/defects/BUG-1/publish").json()
        assert again["created"] is False and again["issue"]["key"] == made.json()["issue"]["key"]
        assert len(tracker.issues) == 1
        assert qe.post(f"{base}/defects/BUG-1/publish").status_code in (403, 404)

        sheet = su.get(f"{base}/report.xlsx")
        assert sheet.status_code == 200 and sheet.content[:2] == b"PK"
        assert world.count("audit_logs", {"action": "functional_test.defect_reviewed", "resource_id": sid}) == 1
        assert world.count("audit_logs", {"action": "functional_test.defect_published", "resource_id": sid}) == 1
