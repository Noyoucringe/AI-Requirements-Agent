"""Canonical requirement template: validation, pipeline, lifecycle and migration."""

import asyncio
import copy
import json
import time

import pytest
from fastapi.testclient import TestClient
from pymongo import AsyncMongoClient, MongoClient

from backend.app import evaluation, schema
from backend.app.ai import combine, evidence, failed_fields, provider_schema
from backend.app.main import make_app
from backend.app.models import Candidate, Content, Extraction
from backend.app.requirement_template import (
    CAPPING,
    NOTES_HELD,
    TEMPLATE_VERSION,
    Entry,
    Template,
    add_note,
    capping,
    clarification_lines,
    criteria_lines,
    harmonize,
    keep_sources,
    merge,
    unresolved,
)

from .support import CANDIDATE, TEMPLATE, context_for


def analyze(client, text="Members must renew library books online."):
    sid = client.post("/api/analyses", data={**context_for(client), "context": text}).json()[
        "session_id"
    ]
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        item = client.get("/api/analyses/" + sid).json()
        if item["status"] in {"completed", "failed"}:
            return item
        time.sleep(0.1)
    raise AssertionError("Analysis did not finish")


# --- The template definition itself -------------------------------------------------------


def test_an_empty_template_is_valid_and_reports_every_gap():
    template = Template()
    assert template.template_version == TEMPLATE_VERSION
    assert template.metadata.priority == "TBD"
    assert criteria_lines(template) == [] and clarification_lines(template) == []
    gaps = unresolved(template)
    assert "metadata.business_owner" in gaps and "story.as_a" in gaps
    assert "metadata.priority" in gaps


def test_the_server_owns_the_template_version():
    assert Template(template_version="99.9").template_version == TEMPLATE_VERSION


def test_unknown_fields_are_typed_rather_than_filled_with_placeholders():
    # A provider writing the placeholder into the value is corrected, not trusted.
    for text in ("TBD", "n/a", "unknown", "  -  "):
        entry = Entry(value=text, state="stated")
        assert entry.value == "" and entry.state == "tbd" and not entry.known
    # A real value carrying a missing-information state keeps its text, labelled inferred.
    kept = Entry(value="Lending", state="tbd")
    assert kept.value == "Lending" and kept.state == "inferred"
    # N/A keeps its reason.
    reason = Entry(value="", state="not_applicable", note="No regulatory scope.")
    assert reason.state == "not_applicable" and reason.note == "No regulatory scope."


def test_a_template_refuses_unknown_sections():
    with pytest.raises(ValueError):
        Template.model_validate({"invented_section": {}})


def test_criteria_keep_their_provenance_through_the_flat_rendering():
    template = Template.model_validate(
        {
            "criteria": [
                {"ref": "AC-1", "then": "the due date changes", "provenance": "source_stated"},
                {"ref": "AC-2", "then": "an error is shown", "provenance": "inferred"},
                {"ref": "AC-3", "provenance": "suggested"},
            ]
        }
    )
    lines = criteria_lines(template)
    # An empty criterion renders nothing; only source-stated criteria are explicit.
    assert [line["origin"] for line in lines] == ["explicit", "suggested"]
    assert lines[0]["description"] == "then the due date changes"
    assert template.criteria[1].provenance == "inferred"


def test_clarifications_render_with_the_existing_note_prefixes():
    template = Template.model_validate(
        {
            "clarifications": {
                "missing_information": ["the renewal limit"],
                "ambiguities": ["\"soon\""],
                "unsupported_claims": ["a two-week default"],
                "questions": ["Who owns lending policy?"],
            }
        }
    )
    assert clarification_lines(template) == [
        "Missing: the renewal limit",
        'Ambiguous: "soon"',
        "Unsupported: a two-week default",
        "Question: Who owns lending policy?",
    ]


def test_harmonize_derives_the_flat_fields_and_leaves_legacy_content_alone():
    content = harmonize(
        {"acceptance_criteria": [{"description": "stale", "origin": "explicit"}],
         "clarification_notes": ["stale"], "template": copy.deepcopy(TEMPLATE)}
    )
    assert content["acceptance_criteria"][0]["origin"] == "suggested"
    assert "new due date" in content["acceptance_criteria"][0]["description"]
    assert content["clarification_notes"] == []
    legacy = harmonize({"acceptance_criteria": [], "clarification_notes": ["kept"], "template": None})
    assert legacy["clarification_notes"] == ["kept"]


def test_a_candidate_carries_the_template_and_content_accepts_either_shape():
    assert Candidate(**CANDIDATE, evidence=[]).template.metadata.module.value == "Lending"
    assert Content(title="t", category="Functional", description="d",
                   acceptance_criteria=[], clarification_notes=[]).template is None


# --- Generation ---------------------------------------------------------------------------


def test_generation_stores_the_template_and_derives_the_flat_fields(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert analyze(c)["status"] == "completed"
        row = c.get("/api/requirements").json()[0]
        template = row["template"]
        assert template["template_version"] == TEMPLATE_VERSION
        assert template["metadata"]["product"]["state"] == "stated"
        # A field no source supplies stays TBD with the question to ask, not a guess.
        owner = template["metadata"]["business_owner"]
        assert owner["value"] == "" and owner["state"] == "tbd" and owner["note"]
        assert template["metadata"]["priority"] == "TBD"
        assert template["criteria"][0]["provenance"] == "suggested"
        assert row["acceptance_criteria"] == criteria_lines(Template.model_validate(template))
        # Evidence and the system-controlled fields are untouched by the template.
        assert row["sources"] and row["version"] == 1 and row["status"] == "pending"
        assert row["requirement_id"].startswith("REQ-")


@pytest.mark.parametrize(
    "template",
    [
        dict(TEMPLATE, criteria="not a list"),
        # A whole section left out is incomplete, not "nothing to say".
        {k: v for k, v in TEMPLATE.items() if k != "criteria"},
    ],
)
def test_an_invalid_or_partial_template_fails_the_analysis_openly(cfg, provider_server, template):
    provider_server[1]["candidate"] = dict(CANDIDATE, template=template)
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        info = analyze(c)
        assert info["status"] == "failed" and "invalid structured output" in info["error"]
        assert c.get("/api/requirements").json() == []


@pytest.mark.parametrize("mode", ["json_schema", "json_object", "prompt"])
def test_every_output_mode_sends_the_one_template_schema(cfg, provider_server, mode):
    with TestClient(
        make_app(cfg.model_copy(update={"llm_output_mode": mode})), base_url="http://localhost"
    ) as c:
        assert analyze(c)["status"] == "completed"
        assert c.get("/api/requirements").json()[0]["template"]["template_version"] == "1.0"
    sent = provider_server[1]["extraction_request"]
    system = sent["messages"][0]["content"]
    if mode == "json_schema":
        shape = sent["response_format"]["json_schema"]["schema"]
        assert "Return JSON matching this schema: " not in system
    else:
        shape = json.loads(system.split("Return JSON matching this schema: ")[1])
    assert shape == provider_schema(Extraction)
    assert shape["$defs"]["Proposed"]["required"][:2] == ["metadata", "business"]
    # Property names that read like annotations survive the compaction.
    assert {"title", "description"} <= set(shape["$defs"]["Candidate"]["properties"])
    expected = {"json_schema": "json_schema", "json_object": "json_object", "prompt": None}[mode]
    assert (sent.get("response_format") or {}).get("type") == expected


def test_every_unknown_field_carries_a_question_until_it_is_answered():
    template = Template.model_validate(
        {"metadata": {"author": {"state": "not_applicable"}}, "story": {}}
    )
    assert template.metadata.business_owner.note == "Who is the business owner?"
    assert template.metadata.author.note == "Why does this not apply?"
    assert template.metadata.priority_note == "Which MoSCoW priority applies?"
    answered = template.model_dump()
    answered["metadata"]["business_owner"].update(value="Head of Lending", state="stated")
    answered["metadata"]["priority"] = "Must Have"
    again = Template.model_validate(answered)
    assert again.metadata.business_owner.note == "" and again.metadata.priority_note == ""


def test_unknown_source_references_are_removed_and_reported():
    candidate = copy.deepcopy(CANDIDATE)
    candidate["template"]["criteria"][0]["sources"] = ["s.1", "invented.9"]
    lookup = {"s.1": {"segment_id": "s.1", "source_id": "src", "text": "renew",
                      "reference": {"paragraph": 1}}}
    content, _ = evidence(
        Candidate(**candidate, evidence=[{"segment_id": "s.1", "quote": "renew"}]),
        lookup,
        {"src": {"source_type": "text", "filename": "note"}},
    )
    assert content["template"]["criteria"][0]["sources"] == ["s.1"]
    assert content["clarification_notes"] == [
        "An unrecognized source reference was removed from the template."
    ]


def test_evidence_checks_stay_visible_behind_many_provider_notes():
    template = copy.deepcopy(TEMPLATE)
    template["clarifications"] = {"notes": [f"Assumption: detail {i}" for i in range(45)]}
    content = harmonize(
        {"template": template, "acceptance_criteria": [], "clarification_notes": []}
    )
    add_note(content, "A proposed quotation could not be verified against this source chunk.")
    assert "could not be verified" in content["clarification_notes"][0]
    assert len(content["clarification_notes"]) == 30


# --- Review lifecycle --------------------------------------------------------------------


def test_a_structured_revision_is_editable_and_invalidates_the_evaluation(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        rid = row["requirement_id"]
        base = "/api/requirements/" + rid
        edited = copy.deepcopy(row["template"])
        edited["metadata"]["business_owner"] = {
            "value": "Head of Lending",
            "state": "stated",
            "note": "",
        }
        edited["criteria"][0]["provenance"] = "source_stated"
        edited["clarifications"]["questions"] = ["Confirm the renewal limit."]
        guard = {"expected_status": "pending", "version": row["version"], "sequence": row["sequence"]}
        content = {
            "title": row["title"],
            "category": row["category"],
            "description": row["description"],
            "acceptance_criteria": [],
            "clarification_notes": [],
            "template": edited,
        }
        saved = c.post(base + "/revision", json=dict(guard, content=content))
        assert saved.status_code == 200, saved.text
        after = saved.json()
        assert after["version"] == row["version"] + 1
        assert after["template"]["metadata"]["business_owner"]["value"] == "Head of Lending"
        # The flat fields are derived, never taken from the request.
        assert after["acceptance_criteria"][0]["origin"] == "explicit"
        assert after["clarification_notes"] == ["Question: Confirm the renewal limit."]
        assert after["clarification_required"] is True
        assert after["evaluation"]["evaluation_status"] == "required"
        assert after["evaluation"]["content_version"] == after["version"]
        assert after["evaluation"].get("alignment_score") is None
        # Server-controlled values survive the edit.
        assert after["requirement_id"] == rid and after["sources"] == row["sources"]
        assert after["status"] == "pending" and after["template"]["template_version"] == TEMPLATE_VERSION


def test_revision_history_keeps_the_template_of_every_version(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        base = "/api/requirements/" + row["requirement_id"]
        edited = copy.deepcopy(row["template"])
        edited["business"]["objective"] = {
            "value": "Cut branch visits.",
            "state": "inferred",
            "note": "",
        }
        content = dict(
            {k: row[k] for k in ("title", "category", "description")},
            acceptance_criteria=[],
            clarification_notes=[],
            template=edited,
        )
        c.post(
            base + "/revision",
            json={
                "expected_status": "pending",
                "version": row["version"],
                "sequence": row["sequence"],
                "content": content,
            },
        ).raise_for_status()
        history = c.get(base + "/history").json()
        versions = {e["version"]: e for e in history if e.get("content")}
        assert versions[1]["quality_evaluation"]["quality_score"] is not None
        assert versions[2]["previous_quality_evaluation"] == versions[1]["quality_evaluation"]
        assert versions[2]["quality_evaluation"]["evaluation_status"] == "required"
        assert versions[2]["quality_evaluation"]["content_version"] == 2
        assert versions[1]["content"]["template"]["template_version"] == TEMPLATE_VERSION
        assert versions[1]["content"]["template"]["business"]["objective"]["value"] != "Cut branch visits."
        assert versions[2]["content"]["template"]["business"]["objective"]["value"] == "Cut branch visits."
        reevaluated = c.post(
            base + "/reevaluation", json={"version": 2, "sequence": 2, "expected_status": "pending"}
        )
        reevaluated.raise_for_status()
        current = reevaluated.json()
        assert current["template"] == versions[2]["content"]["template"]
        for key in ("evaluation", "quality_evaluation"):
            assert current[key]["content_version"] == 2
            assert current[key]["evaluation_status"] == "evaluated"


def test_an_approved_requirement_keeps_its_template_frozen(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        base = "/api/requirements/" + row["requirement_id"]
        c.post(
            base + "/decision",
            json={
                "expected_status": "pending",
                "version": row["version"],
                "sequence": row["sequence"],
                "status": "approved",
            },
        ).raise_for_status()
        frozen = c.get(base).json()
        guard = {
            "expected_status": "approved",
            "version": frozen["version"],
            "sequence": frozen["sequence"],
        }
        content = dict(
            {k: frozen[k] for k in ("title", "category", "description")},
            acceptance_criteria=[],
            clarification_notes=[],
            template=copy.deepcopy(TEMPLATE),
        )
        assert c.post(base + "/revision", json=dict(guard, content=content)).status_code == 409
        assert c.post(base + "/proposal", json=dict(guard, instructions="Rewrite")).status_code == 409
        assert c.get(base).json() == frozen


def test_a_rewrite_proposal_returns_the_whole_template(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        base = "/api/requirements/" + row["requirement_id"]
        proposed = c.post(
            base + "/proposal",
            json={
                "expected_status": "pending",
                "version": row["version"],
                "sequence": row["sequence"],
                "instructions": "Clarify active loans",
            },
        )
        assert proposed.status_code == 200, proposed.text
        body = proposed.json()
        assert body["template"]["template_version"] == TEMPLATE_VERSION
        assert body["template"]["story"]["as_a"]["value"] == "library member"
        # A proposal is not stored until it is confirmed.
        assert c.get(base).json()["title"] == row["title"]


# --- Legacy records and migration ---------------------------------------------------------


def legacy_row(cfg, rid="REQ-900001"):
    """One requirement written without a template, as a pre-Phase-1 record would be."""
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
        db = client[cfg.mongodb_database]
        row = db.requirements.find_one({}, {"_id": 0})
        legacy = dict(
            row,
            requirement_id=rid,
            session_number=row["session_number"] + 1,
            acceptance_criteria=[{"description": "The due date changes.", "origin": "explicit"}],
            clarification_notes=["Question: which loans qualify?"],
        )
        legacy.pop("template", None)
        db.requirements.insert_one(legacy)
        return legacy


def test_a_legacy_requirement_stays_readable_and_is_reported_as_unrecorded(cfg):
    app = make_app(cfg)
    with TestClient(app, base_url="http://localhost") as c:
        analyze(c)
        legacy = legacy_row(cfg)
        row = c.get("/api/requirements/" + legacy["requirement_id"]).json()
        assert row.get("template") is None
        # The original approved content is preserved exactly, not rewritten.
        assert row["acceptance_criteria"] == legacy["acceptance_criteria"]
        assert row["clarification_notes"] == legacy["clarification_notes"]
    # A restart migrates it additively: the field appears, the content does not change.
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        row = c.get("/api/requirements/" + legacy["requirement_id"]).json()
        assert row["template"] is None
        assert row["acceptance_criteria"] == legacy["acceptance_criteria"]
        assert row["version"] == legacy["version"] and row["status"] == legacy["status"]


def test_the_template_migration_is_idempotent_and_touches_nothing_else(cfg):
    async def migrate_twice():
        client = AsyncMongoClient(cfg.mongodb_uri.get_secret_value())
        try:
            db = client[cfg.mongodb_database]
            before = await db.requirements.find_one({"requirement_id": "REQ-900001"}, {"_id": 0})
            first = await schema._migrate_template(db)
            second = await schema._migrate_template(db)
            after = await db.requirements.find_one({"requirement_id": "REQ-900001"}, {"_id": 0})
            marker = await db.schema_metadata.find_one({"_id": "schema"})
            return before, first, second, after, marker
        finally:
            await client.close()

    with TestClient(make_app(cfg), base_url="http://localhost"):
        pass
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        legacy_row(cfg)
    before, first, second, after, marker = asyncio.run(migrate_twice())
    assert before is not None and after is not None
    # The second pass changes nothing, and the first changed only the new field.
    assert second == 0
    assert after["template"] is None
    assert {k: v for k, v in after.items() if k != "template"} == {
        k: v for k, v in before.items() if k != "template"
    }
    assert "requirement-template" in (marker or {}).get("migrations", [])
    assert (marker or {}).get("version") == schema.SCHEMA_VERSION


def test_a_legacy_requirement_can_still_be_revised_and_deleted(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        legacy = legacy_row(cfg)
        base = "/api/requirements/" + legacy["requirement_id"]
        row = c.get(base).json()
        content = dict(
            {k: row[k] for k in ("title", "category", "description")},
            acceptance_criteria=[{"description": "The due date changes.", "origin": "explicit"}],
            clarification_notes=[],
            template=None,
        )
        saved = c.post(
            base + "/revision",
            json={
                "expected_status": row["status"],
                "version": row["version"],
                "sequence": row["sequence"],
                "content": content,
            },
        )
        assert saved.status_code == 200, saved.text
        # No template is invented for a record that never had one.
        assert saved.json()["template"] is None
        assert saved.json()["acceptance_criteria"] == content["acceptance_criteria"]
        assert c.delete(base).status_code == 200


# --- Nothing is lost between the template and the flat fields ------------------------------


def test_evidence_check_notes_survive_a_later_derivation():
    candidate = Candidate(**CANDIDATE, evidence=[{"segment_id": "unknown", "quote": "No"}])
    content, refs = evidence(candidate, {}, {})
    assert refs == []
    # The score cap keys off these notes, so deriving again from the template must keep them.
    again = harmonize(copy.deepcopy(content))
    assert again["clarification_notes"] == content["clarification_notes"]
    assert any("could not be verified" in n for n in again["clarification_notes"])
    assert any("No verified source evidence" in n for n in again["clarification_notes"])
    conflicted = add_note(again, "Conflict: stakeholders disagree.")
    assert "Conflict: stakeholders disagree." in harmonize(conflicted)["clarification_notes"]


def test_consolidating_duplicates_keeps_both_sides_and_records_disagreement():
    first = harmonize({"template": copy.deepcopy(TEMPLATE), "clarification_notes": [],
                       "acceptance_criteria": []})
    other = copy.deepcopy(TEMPLATE)
    other["metadata"]["module"] = {"value": "Circulation", "state": "stated", "note": ""}
    other["metadata"]["author"] = {"value": "A. Writer", "state": "stated", "note": ""}
    other["metadata"]["priority"] = "Must Have"
    other["metadata"]["dependencies"] = ["Member accounts"]
    other["criteria"][0].update(then="the loan is extended", title="Loan is extended")
    repeated = copy.deepcopy(TEMPLATE["criteria"][0])
    repeated.update(ref="AC-9", provenance="source_stated", sources=["s.2"])
    other["criteria"].append(repeated)
    second = harmonize({"template": other, "clarification_notes": [], "acceptance_criteria": []})
    kept, dropped = [first, []], [second, []]
    combine(kept, dropped)
    template = kept[0]["template"]
    assert template["metadata"]["module"]["value"] == "Lending"
    assert template["metadata"]["author"]["value"] == "A. Writer"
    assert template["metadata"]["priority"] == "Must Have"
    assert template["metadata"]["dependencies"] == ["Member accounts"]
    # Both criteria survive with distinct references, in the template and the flat list.
    assert [c["ref"] for c in template["criteria"]] == ["AC-1", "AC-1-2"]
    # A criterion stated twice keeps the firmer provenance and the citation.
    assert template["criteria"][0]["provenance"] == "source_stated"
    assert template["criteria"][0]["sources"] == ["s.2"]
    assert len(kept[0]["acceptance_criteria"]) == 2
    assert any(n.startswith("Conflict: ") and "Circulation" in n
               for n in kept[0]["clarification_notes"])


def test_the_flat_note_limit_is_reported_and_blank_lines_are_not_content():
    template = Template.model_validate(
        {
            "business": {"personas": ["Member", "", "   "]},
            "clarifications": {
                "notes": ["A proposed quotation could not be verified."],
                "missing_information": [f"detail {i}" for i in range(20)],
                "questions": [f"question {i}" for i in range(20)],
            },
        }
    )
    assert template.business.personas == ["Member"]
    lines = clarification_lines(template)
    assert len(lines) == 30 and lines[0].startswith("A proposed quotation")
    assert "more notes are listed" in lines[-1]


def revise_guard(row):
    return {"expected_status": row["status"], "version": row["version"], "sequence": row["sequence"]}


def test_a_standardized_requirement_cannot_lose_its_template(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        base = "/api/requirements/" + row["requirement_id"]
        flat = {k: row[k] for k in ("title", "category", "description",
                                    "acceptance_criteria", "clarification_notes")}
        refused = c.post(base + "/revision", json=dict(revise_guard(row), content=flat))
        assert refused.status_code == 422
        invented = copy.deepcopy(row["template"])
        invented["criteria"][0]["sources"] = ["someone-elses-segment"]
        refused = c.post(base + "/revision",
                         json=dict(revise_guard(row), content=dict(flat, template=invented)))
        assert refused.status_code == 422 and "source evidence" in refused.json()["detail"]
        # A provider that omits the template, or a section of it, is reported and not accepted.
        for template in (None, {"criteria": []}):
            provider_server[1]["rewrite"] = dict(flat, template=template)
            answer = c.post(base + "/proposal",
                            json=dict(revise_guard(row), instructions="Shorten"))
            assert answer.status_code == 502, answer.text
        assert c.get(base).json() == row


def test_rewriting_a_legacy_requirement_does_not_create_a_template(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        legacy = legacy_row(cfg)
        row = c.get("/api/requirements/" + legacy["requirement_id"]).json()
        answer = c.post(
            "/api/requirements/" + legacy["requirement_id"] + "/proposal",
            json=dict(revise_guard(row), instructions="Clarify"),
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["template"] is None


# --- Merging duplicates -------------------------------------------------------------------


def known(value, state="stated"):
    return {"value": value, "state": state, "note": ""}


def template_with(**changes):
    """A stored template with `section__field` replacements applied."""
    data = copy.deepcopy(TEMPLATE)
    for key, value in changes.items():
        section, _, field = key.partition("__")
        if field:
            data[section][field] = value
        else:
            data[section] = value
    return Template.model_validate(data).model_dump()


def test_the_cap_words_match_the_evaluation_rules():
    assert set(CAPPING) == {*evaluation.CONFLICT_TERMS, evaluation.UNVERIFIED_NOTE}


def test_differently_worded_duplicates_are_not_reported_as_source_conflicts():
    first = template_with(
        metadata__source_reference=known("Kickoff notes"),
        metadata__author=known("A. Writer"),
        story__i_want_to=known("sign in"),
        business__objective=known("Let members sign in."),
    )
    second = template_with(
        metadata__source_reference=known("Design workshop", "inferred"),
        metadata__author=known("B. Writer"),
        story__i_want_to=known("log in"),
        # Quoted wording that happens to use a cap word must not cap the score either.
        business__objective=known("Avoid conflicting sessions."),
    )
    merged = merge(first, second)
    assert merged["metadata"]["source_reference"]["value"] == "Kickoff notes; Design workshop"
    # A joined value claims no more than its weaker half.
    assert merged["metadata"]["source_reference"]["state"] == "inferred"
    assert merged["metadata"]["author"]["value"] == "A. Writer; B. Writer"
    notes = merged["clarifications"]["notes"]
    assert "Alternative wording for i want to: log in" in notes
    assert any("worded the objective differently" in note for note in notes)
    assert not any(capping(note) for note in notes)
    # Merging the same pair again adds nothing.
    again = merge(copy.deepcopy(merged), second)
    assert again["metadata"]["source_reference"]["value"] == "Kickoff notes; Design workshop"
    assert again["clarifications"]["notes"] == notes


def test_merging_keeps_the_duplicates_workflow_priorities_and_questions():
    first = template_with(metadata__priority_note="Is this needed for the pilot?")
    second = copy.deepcopy(first)
    second["metadata"]["priority_note"] = "Which MoSCoW priority applies?"
    second["functional"][0].update(priority="Must Have", notes="After the audit.")
    second["criteria"][0]["clarification"] = "For how long?"
    second["workflow"].append(
        {"step": 2, "actor_action": "The member confirms.", "system_response": "", "next_step": ""}
    )
    merged = merge(copy.deepcopy(first), second)
    assert merged["metadata"]["priority_note"] == "Is this needed for the pilot?"
    assert merged["functional"][0]["priority"] == "Must Have"
    assert merged["functional"][0]["notes"] == "After the audit."
    assert merged["criteria"][0]["clarification"] == "For how long?"
    assert any(
        note.startswith("Another workflow was described:") and "The member confirms." in note
        for note in merged["clarifications"]["notes"]
    )
    # Two different known behaviour priorities are a real disagreement.
    third = copy.deepcopy(merged)
    third["functional"][0]["priority"] = "Could Have"
    disputed = merge(merged, third)
    assert disputed["clarifications"]["notes"][0].startswith(
        "Conflict: sources give different priorities for FR-1"
    )


def test_merging_many_differing_duplicates_stays_within_the_note_limit():
    merged = template_with()
    add = {"template": merged, "clarification_notes": [], "acceptance_criteria": []}
    add_note(add, "A proposed quotation could not be verified against this source chunk.")
    merged = add["template"]
    for i in range(60):
        merged = merge(
            merged,
            template_with(
                metadata__module=known(f"Module {i}"),
                metadata__business_owner=known(f"Owner {i}"),
                business__objective=known(f"Objective {i}"),
                business__background=known(f"Background {i}"),
                story__as_a=known(f"Role {i}"),
                story__so_that=known(f"Value {i}"),
            ),
        )
    notes = merged["clarifications"]["notes"]
    assert len(notes) <= NOTES_HELD
    assert any("more entries than the template allows" in note for note in notes)
    # The evidence check survives, in the template and in the shorter flat list.
    assert any("could not be verified" in note for note in notes)
    flat = clarification_lines(Template.model_validate(merged))
    assert any("could not be verified" in note for note in flat)


# --- Provider variations and rewrites -----------------------------------------------------


def test_small_provider_variations_do_not_fail_the_whole_response():
    data = copy.deepcopy(TEMPLATE)
    data["metadata"].update(priority="must-have", dependencies=None)
    data["metadata"]["business_owner"] = {"value": None, "state": "TBD", "note": None}
    data["workflow"][0].update(next_step=2, system_response=None)
    data["criteria"][0]["provenance"] = "Source-stated"
    data["business"]["assumptions"] = ["x" * 400]
    data["business"]["in_scope"] = [f"item {i}" for i in range(20)] + ["", "  "]
    candidate = dict(CANDIDATE, template=data, evidence=[])
    parsed = Extraction.model_validate_json(
        json.dumps({"session_title": "Library", "summary": "s", "requirements": [candidate]})
    ).requirements[0].template
    assert parsed.metadata.priority == "Must Have" and parsed.metadata.dependencies == []
    assert parsed.metadata.business_owner.state == "tbd"
    assert parsed.workflow[0].next_step == "2" and parsed.workflow[0].system_response == ""
    assert parsed.criteria[0].provenance == "source_stated"
    assert len(parsed.business.in_scope) == 20
    # A missing section, or a choice outside the list, is still refused.
    for broken in (dict(data, criteria=None), dict(data, metadata={"priority": "Urgent"})):
        with pytest.raises(ValueError) as refused:
            Extraction.model_validate_json(
                json.dumps(
                    {
                        "session_title": "Library",
                        "summary": "s",
                        "requirements": [dict(candidate, template=broken)],
                    }
                )
            )
        hint = failed_fields(refused.value)
        # The retry names the failing place and repeats no value.
        assert "requirements.0.template" in hint and "Urgent" not in hint


def test_a_reason_is_asked_for_rather_than_reusing_the_unknown_question():
    template = template_with(
        metadata__business_analyst={"value": "", "state": "not_applicable",
                                    "note": "Who is the business analyst?"},
        metadata__author={"value": "", "state": "tbd", "note": "Why does this not apply?"},
    )
    assert template["metadata"]["business_analyst"]["note"] == "Why does this not apply?"
    assert template["metadata"]["author"]["note"] == "Who authored this requirement?"


def test_a_removed_citation_does_not_leave_a_source_stated_claim():
    content = {"template": template_with(), "clarification_notes": [], "acceptance_criteria": []}
    content["template"]["criteria"][0].update(provenance="source_stated", sources=["invented"])
    assert keep_sources(content, {"s.1"})
    assert harmonize(content)["acceptance_criteria"][0]["origin"] == "suggested"
    assert content["template"]["criteria"][0]["provenance"] == "inferred"


def test_an_extractor_cannot_mark_its_own_assumptions_validated():
    data = copy.deepcopy(TEMPLATE)
    data["clarifications"]["assumption_status"] = "validated"
    content, _ = evidence(Candidate(**dict(CANDIDATE, template=data), evidence=[]), {}, {})
    assert content["template"]["clarifications"]["assumption_status"] == "unvalidated"


def test_a_compact_rewrite_keeps_what_it_left_out(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        analyze(c)
        row = c.get("/api/requirements").json()[0]
        base = "/api/requirements/" + row["requirement_id"]
        before = row["template"]
        flat = {k: row[k] for k in ("title", "category", "description")}
        provider_server[1]["rewrite"] = dict(
            flat,
            acceptance_criteria=[],
            clarification_notes=[],
            template={
                "metadata": {"priority": "Should Have"},
                "business": {"personas": []},
                "story": {},
                "functional": [{"ref": "FR-1", "behaviour": "The system renews a loan."}],
                "workflow": before["workflow"],
                "criteria": [{"ref": "AC-1", "title": "Renewal shows the date"}],
                "clarifications": {"assumption_status": "validated"},
            },
        )
        answer = c.post(base + "/proposal", json=dict(revise_guard(row), instructions="Shorten"))
        assert answer.status_code == 200, answer.text
        proposed = answer.json()["template"]
        assert proposed["metadata"]["priority"] == "Should Have"
        assert proposed["metadata"]["module"] == before["metadata"]["module"]
        assert proposed["business"]["objective"] == before["business"]["objective"]
        # An explicitly empty list is a requested removal.
        assert proposed["business"]["personas"] == []
        assert proposed["story"] == before["story"]
        assert proposed["functional"][0]["sources"] == before["functional"][0]["sources"]
        criterion = proposed["criteria"][0]
        assert criterion["title"] == "Renewal shows the date"
        assert criterion["then"] == before["criteria"][0]["then"]
        assert proposed["clarifications"]["notes"] == before["clarifications"]["notes"]
        assert proposed["clarifications"]["assumption_status"] == "unvalidated"
        assert c.get(base).json() == row
