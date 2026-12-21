"""The verdict of one case: what the page did with a value against what the approved rule requires.

Pure functions again. Each test builds a case from a stated rule and feeds the oracle what a browser would have
observed, so the failures and the passes here are the ones a real page could produce.
"""

from datetime import date

from backend.functional_testing.driven import cases
from backend.functional_testing.driven.constraints import extract
from backend.functional_testing.driven.oracle import judge
from backend.tests.test_driven_cases import field, page, requirement


def screen(*controls, path="/register", messages=(), text="", heading="Register"):
    return {**page(*controls), "path": path, "modal": False, "messages": list(messages), "text": text, "heading": heading,
            "actor": "tester"}


def case_for(clause, control, tag, *controls, message="", today=date(2026, 12, 18)):
    rules = extract(requirement(("Rule", "g", "w", clause + (f' The message is "{message}".' if message else ""))))
    found = cases.build(rules, screen(control, *controls), today)
    return next(c for c in found if c["tag"] == tag)


def write(status, path="/api/customers"):
    return {"method": "POST", "path": path, "status": status, "marks": [], "stored": status == 201, "ack": status == 201}


def facts(*writes):
    return {"writes": list(writes)}


NAME = field(0, "First name")
LIMIT = "The first name must be at most 18 characters"


def test_a_value_the_rule_refuses_is_refused_by_the_field_the_form_or_the_server():
    over = case_for(LIMIT, NAME, "max_length+1")
    before = screen(NAME)
    held = {"typed": over["value"], "kept": over["value"][:18], "error": "", "invalid": False}
    status, rule, actual, why = judge(over, held, before, before, facts())
    assert (status, rule, why) == ("passed", "input", "") and "kept 18 of 19" in actual and "REQ-1 AC-1 v1" in actual
    inline = {"typed": over["value"], "kept": over["value"], "error": "Too long", "invalid": True}
    assert judge(over, inline, before, before, facts())[0] == "passed"
    server = {"typed": over["value"], "kept": over["value"], "error": "", "invalid": False, "attempted": True}
    assert judge(over, server, before, before, facts(write(422)))[0] == "passed"
    # The page says nothing, and the form has not been sent yet: the case cannot be settled from the field alone.
    quiet = {"typed": over["value"], "kept": over["value"], "error": "", "invalid": False}
    assert judge(over, quiet, before, before, facts())[::3] == ("unverified", "no_signal")


def test_a_refused_value_that_was_accepted_is_a_failure_however_smoothly_the_page_behaved():
    over = case_for(LIMIT, NAME, "max_length+1")
    before = screen(NAME)
    after = screen(path="/thanks", heading="Thank you")
    trial = {"typed": over["value"], "kept": over["value"], "error": "", "invalid": False, "attempted": True}
    status, rule, actual, _ = judge(over, trial, before, after, facts(write(201)))
    assert status == "failed" and f"\"{over['value']}\" was accepted" in actual and "must be refused" in actual
    # An HTTP 200 for the submission is not a pass for a value that had to be refused, and moving on is not either.
    assert judge(over, trial, before, after, facts(write(200)))[0] == "failed"
    assert judge(over, trial, before, after, facts())[0] == "failed", "the form moved on with no request seen"
    # Clicking a button that did nothing is not an acceptance, and not a refusal either.
    still = judge(over, trial, before, screen(NAME), facts())
    assert still[0] == "passed" and "did not move on" in still[2]


def test_the_documented_message_is_compared_when_the_rule_states_one():
    over = case_for(LIMIT, NAME, "max_length+1", message="First name is too long")
    before = screen(NAME)
    wrong = {"typed": over["value"], "kept": over["value"], "error": "Invalid value", "invalid": True}
    status, rule, actual, _ = judge(over, wrong, before, before, facts())
    assert (status, rule) == ("failed", "requirement") and "First name is too long" in actual
    right = {**wrong, "error": "First name is too long (max 18)"}
    assert judge(over, right, before, before, facts())[0] == "passed"
    alert = screen(NAME, messages=["First name is too long"])
    assert judge(over, {**wrong, "error": ""}, before, alert, facts())[0] == "passed"


def test_a_value_the_rule_allows_must_be_kept_and_not_refused():
    at = case_for(LIMIT, NAME, "max_length")
    before = screen(NAME)
    kept = {"typed": at["value"], "kept": at["value"], "error": "", "invalid": False}
    status, _, actual, _ = judge(at, kept, before, before, facts())
    assert status == "passed" and "field level only" in actual, "the weaker evidence is said to be weaker"
    cut = {**kept, "kept": at["value"][:17]}
    status, _, actual, _ = judge(at, cut, before, before, facts())
    assert status == "failed" and "kept 17 of the 18 characters" in actual
    assert judge(at, {**kept, "error": "Invalid", "invalid": True}, before, before, facts())[0] == "failed"
    sent = {**kept, "attempted": True}
    assert judge(at, sent, before, screen(path="/thanks"), facts(write(201)))[0] == "passed"
    assert judge(at, sent, before, before, facts(write(422)))[0] == "failed"
    assert judge(at, sent, before, before, facts())[0] == "unverified", "submitted, and nothing happened"


def test_a_label_a_value_must_produce_is_read_from_the_control_that_shows_it():
    rules = extract(requirement(("Type", "g", "w", "Customer type is determined by age: Juniors 5-16, Young adults 17-25")))
    age, kind = field(0, "Age", role="spinbutton", type="number"), field(1, "Customer type")
    found = cases.build(rules, screen(age, kind), date(2026, 12, 18))
    junior = next(c for c in found if c["tag"] == "band+Juniors+high")
    adult = next(c for c in found if c["tag"] == "band+Young adults+low")
    before = screen(age, kind)
    ok = {"typed": "16", "kept": "16", "watched": {"textbox Customer type": "Juniors"}}
    assert judge(junior, ok, before, before, facts())[0] == "passed"
    wrong = {"typed": "17", "kept": "17", "watched": {"textbox Customer type": "Juniors"}}
    status, _, actual, _ = judge(adult, wrong, before, before, facts())
    assert status == "failed" and "gave \"Juniors\"" in actual and "states \"Young adults\"" in actual
    none = {"typed": "17", "kept": "17", "watched": {}}
    assert judge(adult, none, before, before, facts())[::3] == ("unverified", "no_signal")
    shown = screen(age, kind, text="Customer type: Young adults")
    assert judge(adult, none, before, shown, facts())[0] == "passed"
    assert judge(adult, {**none, "kept": "1"}, before, before, facts())[::3] == ("unverified", "input_not_kept")


def test_an_automatic_fill_is_checked_for_the_valid_value_and_for_a_stale_fill_after_an_invalid_one():
    rules = extract(requirement(("Zip", "g", "w", "A valid ZIP code auto-populates city and state.")))
    zipcode, city, state = field(0, "ZIP code"), field(1, "City", disabled=True), field(2, "State", disabled=True)
    table = [{"name": "ZIP code", "rows": [{"value": "10001", "fills": {"City": "Metropolis", "State": "NY"}}],
              "invalid": ["99999x"]}]
    found = cases.build(rules, screen(zipcode, city, state), tables=table)
    valid = next(c for c in found if c["tag"] == "dependency+valid")
    stale = next(c for c in found if c["tag"] == "dependency+stale")
    assert valid["value"] == "10001" and stale["value"] == "99999x" and stale["prelude"] == "10001"
    before = screen(zipcode, city, state)
    both = {"textbox City": "Metropolis", "textbox State": "NY"}
    assert judge(valid, {"kept": "10001", "watched": both}, before, before, facts())[0] == "passed"
    status, _, actual, _ = judge(valid, {"kept": "10001", "watched": {"textbox City": "", "textbox State": "NY"}},
                                 before, before, facts())
    assert status == "failed" and "City with \"Metropolis\" but it shows \"\"" in actual
    cleared = {"kept": "99999x", "watched": {"textbox City": "", "textbox State": ""}, "watched_before": both}
    assert judge(stale, cleared, before, before, facts())[0] == "passed"
    left = {"kept": "99999x", "watched": both, "watched_before": both}
    status, _, actual, _ = judge(stale, left, before, before, facts())
    assert status == "failed" and "still show the earlier value" in actual
    nothing = {"kept": "99999x", "watched": {}, "watched_before": {"textbox City": "", "textbox State": ""}}
    assert judge(stale, nothing, before, before, facts())[::3] == ("unverified", "no_signal")
    # With no authorized reference data configured, nothing is entered and the case says why.
    blocked = cases.build(rules, screen(zipcode, city, state))
    assert [c["expect"]["outcome"] for c in blocked] == ["blocked"] and "No authorized reference data" in blocked[0]["blocked"]


def test_a_page_built_again_after_a_post_repeating_its_message_still_refuses_the_value():
    spec = requirement(("Quantity", "a shopper views the catalog", "adds an item", "the quantity is between 1 and 10"))
    controls = [field(0, "Quantity", role="spinbutton", type="number")]
    case = next(c for c in cases.build(extract(spec), page(*controls), today=date(2026, 12, 21))
                if c["expect"]["outcome"] == "reject")
    message = "Quantity must be between 1 and 10."
    before = dict(page(*controls), messages=[message], modal="", text="")
    after = dict(before)
    trial = {"typed": case["value"], "kept": case["value"], "error": "", "invalid": False, "attempted": True,
             "blocked": False}
    redirect = {"writes": [{"method": "POST", "path": "/cart/add", "status": 303, "ack": False}]}
    assert judge(case, trial, before, after, redirect)[0] == "passed"
    # Without a rebuilt page, the same unchanged message says nothing about this value.
    quiet = {"writes": [{"method": "POST", "path": "/x", "status": 200, "ack": False}]}
    assert judge(case, trial, before, after, quiet)[0] != "passed"


def test_a_refusal_that_names_another_field_does_not_prove_this_value_was_refused():
    spec = requirement(("Registration", "staff open the form", "staff select Register",
                        "First name is required and at most 18 letters"))
    controls = [field(0, "First name"), field(1, "Email")]
    built = cases.build(extract(spec), page(*controls), today=date(2026, 12, 21))
    empty = next(c for c in built if c["tag"] == "required+empty")
    before = dict(page(*controls), messages=[], modal="", text="")
    trial = {"typed": "", "kept": "", "error": "", "invalid": False, "attempted": True, "blocked": False}
    write = {"writes": [{"method": "POST", "path": "/customers", "status": 303, "ack": False}]}
    other = judge(empty, trial, before, dict(before, messages=["Enter a valid email address."]), write)
    assert other[0] == "unverified" and other[3] == "other_field", other
    own = judge(empty, trial, before, dict(before, messages=["First name is required."]), write)
    assert own[0] == "passed", own
