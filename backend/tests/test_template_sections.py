"""Template 2.0: the controlled upgrade, the people-authored sections and the authoring checklist.

Synthetic organization, isolated database, mocked inference. The upgrade is the only way a
requirement gains the new sections; these cases prove it changes nothing else and never touches
approved or legacy content.
"""

import pytest
from pymongo import MongoClient

from backend.app.template_sections import SECTIONS_VERSION, Sections, authoring_checklist, empty_sections

from .rbac_world import analyze, context, open_world, populate

pytestmark = pytest.mark.explicit_scope


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as w:
        yield populate(w)


def guard(row):
    return {"version": row["version"], "sequence": row["sequence"], "expected_status": row["status"]}


def fresh(world, rid):
    return world.user("ba").get(f"/api/requirements/{rid}", params={"project_id": world.ids["PA1"]}).json()


def content_of(row):
    return {k: row[k] for k in ("title", "description", "acceptance_criteria", "clarification_notes", "template")}


def upgraded(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    row = rows[0]
    done = world.user("ba").post(
        f"/api/requirements/{row['requirement_id']}/upgrade", params={"project_id": world.ids["PA1"]}, json=guard(row)
    )
    assert done.status_code == 200, done.text
    return row, done.json()


def test_the_upgrade_adds_blank_sections_and_changes_nothing_else(world):
    before, after = upgraded(world)
    assert after["requirement_id"] == before["requirement_id"]
    assert after["version"] == before["version"] + 1 and after["status"] == "pending"
    assert after["sections"] == empty_sections() and after["sections"]["sections_version"] == SECTIONS_VERSION
    for key in ("title", "description", "acceptance_criteria", "clarification_notes", "template"):
        assert after[key] == before[key], key
    # Nothing is invented: every list is empty and every entry unknown.
    sections = after["sections"]
    assert sections["rules"] == sections["exceptions"] == sections["nfrs"] == sections["open_items"] == []
    assert all(sections["data"][k]["state"] == "tbd" and not sections["data"][k]["value"] for k in sections["data"])
    history = world.user("ba").get(
        f"/api/requirements/{before['requirement_id']}/history", params={"project_id": world.ids["PA1"]}
    ).json()
    assert history[-1]["action"] == "revised" and history[-1]["content"]["sections"] == empty_sections()
    assert "sections" not in history[0].get("content", {})


def test_a_version_1_requirement_is_left_alone_by_every_other_path(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    row = rows[0]
    assert "sections" not in row
    plain = world.user("ba").post(
        f"/api/requirements/{row['requirement_id']}/revision",
        params={"project_id": world.ids["PA1"]},
        json={**guard(row), "content": content_of(row)},
    )
    assert plain.status_code == 200, plain.text
    assert "sections" not in world.find("requirements", {"requirement_id": row["requirement_id"]})[0]
    # Sections cannot be slipped in through an ordinary edit.
    sneaky = world.user("ba").post(
        f"/api/requirements/{row['requirement_id']}/revision",
        params={"project_id": world.ids["PA1"]},
        json={**guard(plain.json()), "content": {**content_of(row), "sections": empty_sections()}},
    )
    assert sneaky.status_code == 422 and "Upgrade" in sneaky.json()["detail"]


def test_the_upgrade_is_refused_for_approved_legacy_repeated_and_unauthorized(world):
    ba, pid = world.user("ba"), world.ids["PA1"]
    _, rows = analyze(ba, context(world, "PA1"))
    first = rows[0]
    rid = first["requirement_id"]
    # Not allowed without the edit permission, and not visible from another project.
    assert world.user("mem").post(f"/api/requirements/{rid}/upgrade", params={"project_id": pid}, json=guard(first)).status_code == 403
    assert world.user("ba_b").post(f"/api/requirements/{rid}/upgrade", params={"project_id": world.ids["PB1"]}, json=guard(first)).status_code == 404
    assert world.user("ba_b").post(f"/api/requirements/{rid}/upgrade", params={"project_id": pid}, json=guard(first)).status_code == 404
    # A stale guard loses.
    assert ba.post(f"/api/requirements/{rid}/upgrade", params={"project_id": pid}, json={**guard(first), "version": 9}).status_code == 409
    done = ba.post(f"/api/requirements/{rid}/upgrade", params={"project_id": pid}, json=guard(first))
    assert done.status_code == 200
    again = ba.post(f"/api/requirements/{rid}/upgrade", params={"project_id": pid}, json=guard(done.json()))
    assert again.status_code == 409 and "already" in again.json()["detail"]
    # Approved content is frozen: another requirement, approved first, cannot be upgraded.
    _, more = analyze(ba, context(world, "PA1"), "Members may place a hold on a title that is on loan.")
    other = next(r for r in more if r["requirement_id"] != rid)
    world.grant("outsider", "business_analyst", "project", pid, permissions=["requirements.approve"])
    approved = world.user("outsider").post(
        f"/api/requirements/{other['requirement_id']}/decision", params={"project_id": pid}, json={**guard(other), "status": "approved"}
    )
    assert approved.status_code == 200, approved.text
    frozen = ba.post(f"/api/requirements/{other['requirement_id']}/upgrade", params={"project_id": pid}, json=guard(approved.json()))
    assert frozen.status_code == 409 and "frozen" in frozen.json()["detail"]


def test_a_legacy_requirement_without_a_template_cannot_be_upgraded(world):
    ba, pid = world.user("ba"), world.ids["PA1"]
    _, rows = analyze(ba, context(world, "PA1"))
    row = rows[0]
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[world.cfg.mongodb_database].requirements.update_one({"requirement_id": row["requirement_id"]}, {"$set": {"template": None}})
    refused = ba.post(f"/api/requirements/{row['requirement_id']}/upgrade", params={"project_id": pid}, json=guard(row))
    assert refused.status_code == 409 and "inventing" in refused.json()["detail"]
    checked = ba.get(f"/api/requirements/{row['requirement_id']}/checklist", params={"project_id": pid}).json()
    assert checked["available"] is False and checked["items"] == []


def test_upgraded_sections_are_edited_through_the_ordinary_revision(world):
    ba, pid = world.user("ba"), world.ids["PA1"]
    row, after = upgraded(world)
    rid = row["requirement_id"]
    sections = {
        **after["sections"],
        "rules": [{"ref": "BR-1", "rule": "A loan may be renewed twice.", "behaviour": "Refuse a third renewal.", "owner": "Lending policy"}],
        "exceptions": [{"scenario": "Third renewal", "condition": "Two renewals used", "response": "Refused with a message", "criterion_ref": "AC-1"}],
        "nfrs": [{"category": "Performance", "target": "Under 2 seconds", "measurement": "95th percentile", "applicable": "yes", "rationale": ""}],
    }
    ok = ba.post(f"/api/requirements/{rid}/revision", params={"project_id": pid}, json={**guard(after), "content": {**content_of(after), "sections": sections}})
    assert ok.status_code == 200, ok.text
    stored = ok.json()
    assert stored["sections"]["rules"][0]["ref"] == "BR-1" and stored["version"] == after["version"] + 1
    # An unknown criterion, a repeated category and dropping the sections are all refused.
    bad = {**sections, "exceptions": [{"scenario": "x", "criterion_ref": "AC-99"}]}
    assert ba.post(f"/api/requirements/{rid}/revision", params={"project_id": pid}, json={**guard(stored), "content": {**content_of(stored), "sections": bad}}).status_code == 422
    twice = {**sections, "nfrs": sections["nfrs"] * 2}
    assert ba.post(f"/api/requirements/{rid}/revision", params={"project_id": pid}, json={**guard(stored), "content": {**content_of(stored), "sections": twice}}).status_code == 422
    dropped = ba.post(f"/api/requirements/{rid}/revision", params={"project_id": pid}, json={**guard(stored), "content": content_of(stored)})
    assert dropped.status_code == 422 and "keeps" in dropped.json()["detail"]


def test_the_checklist_reports_what_is_recorded_and_says_unknown_otherwise(world):
    ba, pid = world.user("ba"), world.ids["PA1"]
    row, after = upgraded(world)
    items = {i["key"]: i for i in ba.get(f"/api/requirements/{row['requirement_id']}/checklist", params={"project_id": pid}).json()["items"]}
    assert len(items) == 12
    assert items["story"]["state"] == "met" and items["testable"]["state"] == "met"
    assert items["rules"]["state"] == "not_met" and items["boundaries"]["state"] == "not_met"
    assert items["questions"]["state"] == "unknown" and items["traceable"]["state"] in {"not_met", "unknown"}


def test_the_checklist_of_a_version_1_requirement_marks_new_sections_unknown(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    row = rows[0]
    got = world.user("ba").get(f"/api/requirements/{row['requirement_id']}/checklist", params={"project_id": world.ids["PA1"]}).json()
    by = {i["key"]: i["state"] for i in got["items"]}
    assert by["rules"] == by["boundaries"] == by["nfrs"] == by["data"] == by["reviewed"] == "unknown"
    # It is read-only and needs the read permission and project reach.
    assert world.user("ba_b").get(f"/api/requirements/{row['requirement_id']}/checklist", params={"project_id": world.ids["PB1"]}).status_code == 404


def test_sections_validate_in_isolation():
    sections = Sections.model_validate({"sections_version": "9.9", "rules": [{"ref": "R", "rule": "a"}, {"ref": "R", "rule": "b"}]})
    assert sections.sections_version == SECTIONS_VERSION
    assert [r.ref for r in sections.rules] == ["R", "R-2"]
    with pytest.raises(ValueError):
        Sections.model_validate({"nfrs": [{"category": "Performance"}, {"category": "Performance"}]})
    with pytest.raises(ValueError):
        Sections.model_validate({"nfrs": [{"category": "Speed"}]})
    with pytest.raises(ValueError):
        Sections.model_validate({"unexpected": 1})
    assert authoring_checklist({"template": None})["available"] is False
