"""What a recorded real-model session showed, as properties of the autonomous tester.

No browser, model or database: the pieces that decide what is attached, expected and reported are pure.
Every example is made up and varied. The code under test names no screen, field, route or requirement.
"""

import asyncio
import re
from types import SimpleNamespace

from backend.functional_testing.exploration import graph
from backend.functional_testing.exploration.browser import Browser
from backend.functional_testing.exploration.rules import ENTRY, check_expectation, evaluate, options
from backend.functional_testing.redaction import Redactor

from .test_grounding import LOANS, PROJECTS


def screen(**over):
    return {"actor": "analyst", "path": "/w", "heading": "Widgets", "controls": [], "messages": [], "modal": False,
            "error": "", "text": "", "screenshot": "x.png", **over}


def control(index, role, name, **over):
    return {"index": index, "role": role, "name": name, "type": "text" if role == "textbox" else "", "form": 0,
            "chrome": False, "disabled": False, "context": "", "required": False, "invalid": False, "filled": False,
            "synthetic": False, "min": "", "max": "", "limit": -1, "minimum": -1, "problem": "", **over}


def form(*, filled=False, extra=()):
    controls = [control(0, "textbox", "Title", required=True, filled=filled, synthetic=filled),
                control(1, "textbox", "Notes", required=True, filled=filled, synthetic=filled),
                control(2, "button", "Save", type="submit"), *extra]
    return screen(heading="New widget", modal=True, controls=controls)


def explorer(**over):
    subject = graph.Explorer.__new__(graph.Explorer)
    subject.cfg = SimpleNamespace(functional_tests_max_actions=100)
    subject.browser = SimpleNamespace(check=lambda: None, **over)
    return subject


def state(page, history=(), **over):
    choices = options(page, {}, "qa-test", 0, 8, step=len(history) + 1)
    return {"page": page, "choices": choices, "history": list(history), "agenda": [], "references": [], "planned": "",
            "frontier": {}, **over}


# An action the page offers and the server refuses.

def subject_with_routes():
    subject = Browser.__new__(Browser)
    subject.routes = [("POST", re.compile(r"^/api/widgets$"), [("widgets.create", "project")]),
                      ("POST", re.compile(r"^/api/open$"), [])]
    return subject


def test_an_action_the_page_offers_and_the_server_refuses_to_the_account_is_a_defect():
    subject = subject_with_routes()
    lacking, holding = {"organization": set(), "project": set()}, {"organization": set(), "project": {"widgets.create"}}
    refused = [{"method": "POST", "path": "/api/widgets", "status": 403}]
    [found] = subject.offered(refused, lacking)
    assert "POST /api/widgets" in found and "widgets.create" in found
    # A route that checks inside its handler declares nothing, and its refusal is the same defect, said without
    # naming a permission. A refusal that is not a 403, or an action that succeeded, is something else.
    [unnamed] = subject.offered([{"method": "POST", "path": "/api/open", "status": 403}], lacking)
    assert "POST /api/open" in unnamed and "does not hold" not in unnamed
    assert subject.offered([{"method": "POST", "path": "/api/unknown", "status": 403}], lacking)
    assert subject.offered([{**refused[0], "status": 422}], lacking) == []
    assert subject.offered([{**refused[0], "status": 201}], lacking) == []
    assert "does not hold" not in subject.offered(refused, holding)[0], "it holds the declared permission"

    option = {"feature": "button Add widget", "tool": "click", "rule": "unknown", "args": {}}
    verdict = evaluate(option, screen(), screen(messages=["You do not have permission."]), [],
                       {"writes": [refused[0]], "affordance": [found]})
    assert verdict[:2] == ("failed", "affordance") and verdict[2] == found
    # One refused route is one finding, whichever control or account met it.
    assert graph.fingerprint("affordance", found) == graph.fingerprint("affordance", found.replace("account", "user"))
    again = "The page offered an action, but POST /api/widgets returned HTTP 403: the account does not hold x.y."
    assert graph.fingerprint("affordance", found) == graph.fingerprint("affordance", again)


# What a test establishes, and what the model only intended.

def test_the_objective_is_what_the_check_establishes_and_the_models_words_are_only_its_intent():
    submit = {"feature": "button Save", "tool": "submit", "rule": "save", "source": "Form submission",
              "expected": "A submitted value is stored exactly once and reported truthfully.", "variant": "", "args": {},
              "name": "Save"}
    plain = {**submit, "feature": "button Open", "tool": "click", "rule": "unknown",
             "source": "Specification gap", "expected": "Observe effects."}
    assert graph.established(submit) == "Form submission: submit button Save"
    assert "No expected outcome" in graph.established(plain)

    claim = "Attempt to save without a source and verify the required-source validation message."
    page = form()
    test = asyncio.run(explorer(references=lambda *_: []).validate({
        "option": submit, "page": page, "proposal": {"objective": claim, "by": "model"}, "tests": [], "reason": "",
        "attempts": 1}))["tests"][0]
    # The verdict will be about persistence, so the objective says persistence. The claim is kept, apart.
    assert test["objective"] == "Form submission: submit button Save" and test["intent"] == claim
    assert "validation" not in test["objective"] and test["assertion"] == "save"
    routine = asyncio.run(explorer(references=lambda *_: []).validate({
        "option": submit, "page": page, "proposal": {"objective": "Close the dialog", "by": "code"}, "tests": [],
        "reason": "", "attempts": 1}))["tests"][0]
    assert routine["objective"] == "Close the dialog" and routine["intent"] == ""


# A quoted criterion must concern the control that was used.

def test_a_criterion_that_does_not_concern_the_control_is_not_an_expectation():
    references = [{"requirement_id": "REQ-1", "ref": "AC-1", "version": 1,
                   "text": "Renewal shows the new due date: then the system shows the new due date"}]
    expect = {"ref": 1, "quote": "the system shows the new due date", "text": "new due date"}
    blank, shown = screen(), screen(text="the system shows the new due date")
    assert check_expectation(expect, references, blank, shown)[0] == "met"
    assert check_expectation(expect, references, blank, shown, {("REQ-1", "AC-1")})[0] == "met"
    # Quoted for a control whose own grounding did not select it: nothing is expected, and nothing is missing.
    assert check_expectation(expect, references, blank, blank, set()) is None
    assert check_expectation(expect, references, blank, blank, {("REQ-2", "AC-1")}) is None


# Where requirements come from.

def test_references_come_only_from_the_approved_requirements_the_account_may_read():
    subject = Browser.__new__(Browser)
    subject.clean, subject.requirements = Redactor(), [LOANS, PROJECTS]
    subject.embedder = subject.grounder = None
    subject.may_read = lambda actor: actor == "analyst"
    save = control(0, "button", "Save", type="submit")
    page = screen(heading="New project", controls=[control(1, "textbox", "Name"), save])
    [row] = subject.references(page, "button Save")
    assert (row["requirement_id"], row["version"], row["basis"]) == ("REQ-2", 1, "requirement") and row["shared"]
    # A Super User account that may not read requirements, and a page about something else, get none.
    assert subject.references({**page, "actor": "super_user"}, "button Save") == []
    other = screen(heading="New test scenario", controls=[control(1, "textbox", "Title"), save])
    assert subject.references(other, "button Save") == []
    # Page-level references list each criterion once, with the controls it applies to.
    found = subject.page_references(page, ["button Save", "textbox Name", "button Close"])
    assert [r["requirement_id"] for r in found] == ["REQ-2"] and "button Save" in found[0]["applies_to"]


# Opening a dialog is the way into a workflow. Why something stays unverified is said.

def test_a_dialog_that_opened_is_navigation_and_an_unverified_result_says_why():
    click = {"feature": "button New widget", "tool": "click", "rule": "unknown", "args": {}}
    closed, dialog = screen(), screen(modal=True, heading="New widget")
    assert graph.only_navigated(click, closed, dialog, "unverified", {"writes": []})
    assert "New widget" in graph.opened_view(closed, dialog)
    assert not graph.only_navigated(click, closed, closed, "unverified", {"writes": []}), "nothing opened"
    assert not graph.only_navigated(click, closed, dialog, "unverified", {"writes": [{"status": 200}]})

    code, text = graph.why_unverified(click, closed, {"writes": []})
    assert code == "no_expectation" and "nothing to compare" in text
    assert graph.why_unverified(click, screen(messages=["You do not have permission to do this."]), {})[0] == "refused"
    assert graph.why_unverified(click, closed, {"writes": [{"status": 403}]})[0] == "refused"
    typed = {**click, "tool": "fill", "rule": "fill"}
    assert graph.why_unverified(typed, closed, {})[0] == "input_not_kept"
    assert graph.why_unverified({**click, "rule": "invalid"}, closed, {})[0] == "no_acceptance_signal"


# Workflows before wandering.

def test_a_form_is_completed_and_sent_by_code_before_anything_else_is_chosen():
    subject = explorer()
    page = form()
    step = subject.workflow_step(state(page))
    assert step["by"] == "code" and step["option"]["tool"] == "fill" and step["option"]["tier"] == ENTRY
    assert "Fill in what the form needs" in step["objective"]

    done = form(filled=True)
    sent = {"tool": "fill", "role": "analyst", "stale": False, "signature": ["x"]}
    step = subject.workflow_step(state(done, [sent]))
    assert step["option"]["tool"] == "submit" and "Send the completed form" in step["objective"]
    # Only straight after filling it in: arriving at a form that was already full does not send it.
    assert subject.workflow_step(state(done, [{**sent, "tool": "click"}])) is None
    assert subject.workflow_step(state(done, [{**sent, "role": "super_user"}])) is None
    assert subject.workflow_step(state(done, [{**sent, "stale": True}])) is None


def test_where_a_requirement_applies_the_model_plans_first_and_elsewhere_code_does_not_ask():
    subject = explorer()
    page = form()
    asked = subject.next_step(state(page, references=[{"requirement_id": "REQ-1", "ref": "AC-1"}]))
    assert asked[0] == graph.ASK, "a page a criterion applies to is planned by the model first"
    step, _ = subject.next_step(state(page))
    assert step["by"] == "code" and step["option"]["tool"] == "fill"
    # Once the model has planned this page, code completes what the plan left.
    planned = state(page, references=[{"requirement_id": "REQ-1", "ref": "AC-1"}], planned=graph.identity(page))
    assert subject.next_step(planned)[0]["by"] == "code"


def test_every_select_of_a_form_is_chosen_once_not_once_for_each_of_its_options():
    options_ = [{"i": 1, "label": "Alpha"}, {"i": 2, "label": "Beta"}, {"i": 3, "label": "Gamma"}]
    pick = control(0, "combobox", "Kind", required=True, options=options_, selected=0, current="Select kind",
                   **{"type": "select-one"})
    page = screen(controls=[pick, control(1, "button", "Save", type="submit")])
    subject = explorer()
    first = subject.workflow_step(state(page))
    assert first["option"]["tool"] == "select"
    taken = {"tool": "select", "role": "analyst", "stale": False, "signature": list(graph.signature(page, first["option"]))}
    again = subject.workflow_step(state(page, [taken]))
    assert again is None or again["option"]["tool"] != "select"


# What the approved criteria say the screen shows is fixed before the action, and compared after it.

def test_the_outcomes_a_criterion_states_are_its_quoted_then_texts_and_never_a_control_name():
    from backend.functional_testing.grounding import outcome_texts, outcomes

    kept = 'Keep notes: Given a member is on the page, when the member selects "Save notes", then "Notes saved" is shown'
    assert outcome_texts(kept) == ["Notes saved"]
    assert outcome_texts('Close: when the member selects "Close it", then the dialog goes away') == []
    assert outcome_texts('then "ok" is shown and “Balance updated” too') == ["Balance updated"], "short text is not an outcome"
    assert outcome_texts('Registration: then "Registration is closed" is shown, "Registration is closed" again') == [
        "Registration is closed"]
    rows = [{"requirement_id": "REQ-7", "version": 3, "ref": "AC-2", "text": kept}]
    assert outcomes(rows) == [{"requirement_id": "REQ-7", "version": 3, "ref": "AC-2", "text": "Notes saved"}]


def test_an_outcome_counts_only_if_this_action_put_it_on_screen():
    from backend.functional_testing.exploration.rules import stated_outcome

    wanted = [{"requirement_id": "REQ-7", "version": 3, "ref": "AC-2", "text": "Notes saved"}]
    blank, shown = screen(), screen(messages=["Notes SAVED."])
    assert stated_outcome(wanted, blank, shown) == wanted[0]
    assert stated_outcome(wanted, shown, shown) is None, "it was already there"
    assert stated_outcome(wanted, blank, blank) is None, "absence proves nothing here"
    assert stated_outcome([], blank, shown) is None


def verified(option, page, observed, *, facts=None, references=(), history=None, defects=()):
    """Run only the verdict step of the graph on what was seen. The page, the model and the store are stand-ins."""
    from backend.functional_testing.grounding import outcomes

    async def record(*_):
        return None

    subject = explorer(policy=None)
    subject.step = record
    subject.browser.policy = SimpleNamespace()
    test = {"id": "T001", "feature": option["feature"], "role": "analyst", "kind": "test", "status": "running",
            "references": list(references), "outcomes": outcomes(references)}
    entry = {"step": "A1", "tool": option["tool"], "expect": None, "result": None}
    state = {"observed": observed, "tests": [test], "history": history or [entry], "repeating": False, "queue": [],
             "events": [], "facts": facts or {"writes": []}, "option": option, "page": page, "defects": list(defects),
             "errors": [], "proposal": {}, "references": list(references)}
    out = asyncio.run(subject.verify(state))
    return out["tests"][0], out["defects"]


def test_a_stated_outcome_that_appeared_is_a_pass_and_the_documented_refusal_is_not_a_defect():
    click = {"feature": "button Archive old items", "tool": "click", "rule": "unknown", "args": {}, "source": "x",
             "expected": "x", "name": "Archive old items", "variant": ""}
    reference = {"requirement_id": "REQ-9", "version": 2, "ref": "AC-1", "title": "Archive",
                 "text": 'Only administrators: when a member selects "Archive old items", then "You do not have access" is shown'}
    before = screen()
    refused = {"writes": [{"method": "POST", "path": "/api/items/archive", "status": 403}],
               "affordance": ["The page offered an action, but POST /api/items/archive returned HTTP 403: refused."]}
    shown = screen(messages=["You do not have access to archive items."])
    test, defects = verified(click, before, shown, facts=refused, references=[reference])
    # The requirement says a refusal is what is shown, and it was: neither a defect nor an unexplained result.
    assert test["status"] == "passed" and test["checked"] == "requirement" and not defects
    assert "REQ-9 AC-1 v2" in test["actual"] and test["expectation"]["result"] == "met"

    # The same refusal where no criterion documents it is the page offering something it cannot do.
    test, defects = verified(click, before, shown, facts=refused, references=[])
    assert test["status"] == "failed" and test["checked"] == "affordance"
    # And an unverified click stays unverified when nothing it stated appeared.
    test, defects = verified(click, before, screen(), references=[reference])
    assert test["status"] == "unverified" and test["reason_code"] == "no_expectation"
