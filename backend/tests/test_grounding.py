"""Requirement grounding: a criterion is attached to a control only for what the control is about.

Pure functions, no browser or database. The requirements are made-up and varied on purpose: the matching
must come from the words and the embeddings, never from knowledge of one application.
"""

import numpy as np

from backend.functional_testing.grounding import Grounder, split_feature, stem, subject_words


def requirement(rid, title, *criteria, version=1):
    return {"requirement_id": rid, "title": title, "version": version, "template": {"criteria": [
        {"ref": f"AC-{n}", "title": t, "given": g, "when": w, "then": th}
        for n, (t, g, w, th) in enumerate(criteria, 1)]}}


LOANS = requirement("REQ-1", "Renew borrowed books", (
    "Renewal shows the new due date", "a member has an active loan", "the member renews the loan",
    "the system shows the new due date"))
PROJECTS = requirement("REQ-2", "Create a project", (
    "A project needs a name", "an administrator opens the project form", "the administrator saves the project",
    "the project is listed with its name"))
INVOICES = requirement("REQ-3", "Pay an invoice", (
    "Payment is acknowledged", "an invoice is outstanding", "the customer pays the invoice",
    "the system shows a payment receipt"))


class Vectors:
    """Embeddings chosen by the test: a criterion and a query are close when they share a topic tag."""

    def __init__(self, topics):
        self.topics = topics

    def encode(self, texts):
        rows = []
        for text in texts:
            vector = np.zeros(len(self.topics) + 1, dtype=np.float32)
            for i, tag in enumerate(self.topics):
                if tag in text.casefold():
                    vector[i] = 1.0
            vector[-1] = 0.2
            rows.append(vector / np.linalg.norm(vector))
        return np.vstack(rows)


def applied(grounder, feature, scene=""):
    name, context = split_feature(feature)
    return [(r["requirement_id"], r["ref"]) for r in grounder.ground(name, context, scene)]


def test_words_about_the_interface_do_not_attach_a_requirement_about_something_else():
    # "new" and "save" occur in the criterion, but they are interface words on both sides.
    grounder = Grounder([LOANS])
    assert applied(grounder, "button Save", "New test scenario Title Objective") == []
    assert applied(grounder, "button New scenario", "Test scenarios") == []
    assert applied(grounder, "button Approve", "Quality and alignment") == []
    # The subject of the control is what attaches it.
    assert applied(grounder, "button Renew", "Loans Member") == [("REQ-1", "AC-1")]


def test_one_requirement_is_not_attached_to_every_control():
    grounder = Grounder([LOANS, PROJECTS, INVOICES])
    controls = {
        "button Renew": ("Loans member", {"REQ-1"}),
        "button Save": ("New project Name Description", {"REQ-2"}),
        "button Pay": ("Invoice payment", {"REQ-3"}),
        "button Sign out": ("", set()),
        "link Reports": ("Dashboard", set()),
        "button Close": ("Settings", set()),
    }
    found = {}
    for feature, (scene, wanted) in controls.items():
        found[feature] = {rid for rid, _ in applied(grounder, feature, scene)}
        assert found[feature] == wanted, (feature, found[feature])
    assert len({tuple(sorted(v)) for v in found.values()}) > 2


def test_inflections_meet_at_a_root_and_a_row_of_the_page_names_the_subject():
    assert stem("renews") == stem("renewed") == stem("renewal") == "renew"
    assert {"loan", "renew"} <= subject_words("Renewing the loans")
    assert "save" not in subject_words("Save the new item in the dialog")
    grounder = Grounder([LOANS])
    # A bare "Open" says nothing, but the row it belongs to does.
    assert applied(grounder, "button Open (Borrowed books loan renewal)") == [("REQ-1", "AC-1")]


def test_a_row_records_the_revision_and_why_it_was_attached():
    grounder = Grounder([requirement("REQ-9", "Renew borrowed books", *[
        ("Renewal", "a loan", "a member renews it", "the due date moves")], version=4)])
    [row] = grounder.ground("Renew", "", "Loans member")
    assert (row["requirement_id"], row["version"], row["ref"], row["basis"]) == ("REQ-9", 4, "AC-1", "requirement")
    assert {"renew", "loan"} <= set(row["shared"]) and row["similarity"] is None and row["hash"]


def test_meaning_attaches_a_paraphrase_and_a_distant_text_does_not():
    couriers = requirement("REQ-4", "Parcel pickup", ("Pickup", "a parcel is ready", "the courier collects it",
                                                     "the status becomes collected"))
    # Topic tags stand in for what the model would find similar.
    grounder = Grounder([couriers], Vectors(["parcel", "courier", "invoice"]))
    assert applied(grounder, "button Dispatch", "Parcel courier") == [("REQ-4", "AC-1")]
    [row] = grounder.ground("Dispatch", "", "Parcel courier")
    assert row["similarity"] >= 0.68
    far = Grounder([couriers], Vectors(["parcel", "courier", "invoice"]))
    assert applied(far, "button Dispatch", "Invoice") == []
    # Without the model, a paraphrase without shared words is not attached.
    assert applied(Grounder([couriers]), "button Dispatch", "Shipment") == []


def test_a_single_shared_word_needs_the_embeddings_to_agree():
    # "parcel" is shared and the tags agree, so it attaches; with disagreeing tags it does not.
    couriers = requirement("REQ-4", "Parcel pickup", ("Pickup", "a parcel is ready", "the courier collects it",
                                                     "the status becomes collected"))
    agree = Grounder([couriers], Vectors(["parcel", "courier"]))
    assert applied(agree, "button Dispatch", "Parcel courier") == [("REQ-4", "AC-1")]
    assert applied(Grounder([couriers]), "button Dispatch", "Parcel") == []
    disagree = Grounder([couriers], Vectors(["parcel", "courier", "tax", "invoice"]))
    assert applied(disagree, "button Dispatch", "Parcel tax invoice") == []


def test_an_empty_or_chrome_only_query_attaches_nothing():
    grounder = Grounder([LOANS, PROJECTS])
    assert grounder.ground("Save") == [] and grounder.ground("", "", "") == []
    assert Grounder([]).ground("Renew", "", "Loans") == []
