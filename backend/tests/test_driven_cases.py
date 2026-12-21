"""Rules read from approved requirements, and the cases a page's fields call for.

Pure functions: no browser, model or database. The wording, labels and limits are varied on purpose. Nothing
the code under test knows names a field, a limit or a product: change the requirement and the cases change.
"""

from datetime import date

from backend.functional_testing.driven import cases
from backend.functional_testing.driven.constraints import extract, message_of, required_fields, rules


def requirement(*criteria, rid="REQ-1", version=1, functional=(), constraints=""):
    return {"requirement_id": rid, "version": version, "title": "Customer registration", "status": "approved",
            "template": {"criteria": [{"ref": f"AC-{n}", "title": t, "given": g, "when": w, "then": th}
                                      for n, (t, g, w, th) in enumerate(criteria, 1)],
                         "functional": [{"ref": f"FR-{n}", "behaviour": b} for n, b in enumerate(functional, 1)],
                         "business": {"constraints": {"value": constraints, "state": "stated"}}}}


def kinds(text):
    return sorted((kind, tuple(sorted((k, v) for k, v in params.items() if k != "bands"))) for kind, params in rules(text))


def field(index, name, role="textbox", **over):
    return {"index": index, "role": role, "name": name, "type": "text", "form": 0, "chrome": False, "disabled": False,
            "context": "", "required": False, "invalid": False, "filled": False, "synthetic": False, "min": "", "max": "",
            "limit": -1, "minimum": -1, "problem": "", **over}


def page(*controls):
    return {"actor": "analyst", "path": "/register", "heading": "Register", "controls": list(controls), "messages": []}


def test_lengths_are_read_from_the_wording_and_only_where_a_length_is_meant():
    assert ("max_length", (("unit", "character"), ("value", 18))) in kinds("First name must be at most 18 characters.")
    assert ("max_length", (("unit", "character"), ("value", 12))) in kinds("The nickname cannot exceed 12 characters")
    assert ("max_length", (("unit", "letter"), ("value", 25))) in kinds("Surname is limited to 25 letters")
    assert ("max_length", (("unit", "character"), ("value", 20))) in kinds("A name longer than 20 characters is refused")
    assert ("min_length", (("unit", "character"), ("value", 3))) in kinds("Username should have at least 3 characters")
    assert ("exact_length", (("unit", "digit"), ("value", 10))) in kinds("Phone number must be 10 digits")
    assert ("exact_length", (("unit", "digit"), ("value", 6))) in kinds("The code is a 6-digit number")
    assert ("max_length", (("unit", "character"), ("value", 8))) in kinds("Alphabetic characters, max 8")
    both = kinds("The reference must be between 4 and 9 characters")
    assert ("min_length", (("unit", "character"), ("value", 4))) in both and ("max_length", (("unit", "character"), ("value", 9))) in both
    # Numbers that are not lengths, and examples that are not rules, state nothing.
    assert kinds("Customers up to 18 years old get a discount") == []
    assert kinds("Upload at most 3 files at a time") == []
    assert kinds("When a member enters 19 characters, an error is shown") == []
    assert kinds("The session lasts at most 30 minutes") == []
    assert kinds("The first name is stored") == [], "no limit is stated, so none is invented"


def test_character_sets_requirements_formats_and_messages():
    assert ("charset", (("extra", []), ("set", "letters"))) in kinds("First name: alphabetic, max 18")
    assert ("charset", (("extra", [" ", "-", "'"]), ("set", "letters"))) in kinds(
        "Surname holds letters, spaces, hyphens and apostrophes only")
    assert ("charset", (("extra", []), ("set", "digits"))) in kinds("The code is numeric")
    assert ("required", ()) in kinds("Email is required") and ("required", ()) in kinds("The last name must not be left blank")
    assert ("required", ()) in kinds("Date of birth is a mandatory field")
    assert ("optional", ()) in kinds("Middle name is optional") and ("required", ()) not in kinds("Middle name is optional")
    assert ("format", (("type", "email"),)) in kinds("Email must be a valid e-mail address")
    assert message_of('Then "Enter a valid email" is shown') == "Enter a valid email"
    assert message_of("nothing quoted") == ""
    assert required_fields("Step 1 requires first name, last name and email before continuing") == [
        "first name", "last name", "email"]


def test_numeric_bands_a_derived_value_a_range_files_and_automatic_fills():
    [(_, band)] = [r for r in rules("Customer type is determined by age: Juniors 5–16, Young adults 17–25, "
                                    "Players 26-54 and Seniors 55-100") if r[0] == "bands"]
    assert band["basis"] == "age"
    assert [(b["label"], b["low"], b["high"]) for b in band["bands"]] == [
        ("Juniors", 5, 16), ("Young adults", 17, 25), ("Players", 26, 54), ("Seniors", 55, 100)]
    assert [r for r in rules("Plans A 1-2") if r[0] == "bands"] == [], "one pair is not a table"
    assert rules("Quantity must be between 1 and 12")[0][0] == "range"
    [(_, files)] = [r for r in rules("Documents must be PDF or JPG files up to 5 MB") if r[0] == "upload"]
    assert files == {"types": ["jpg", "pdf"], "max_bytes": 5 * 1024 * 1024}
    assert [r for r in rules("Uploads are stored securely") if r[0] == "upload"] == []
    [(_, link)] = [r for r in rules("A valid ZIP code auto-populates city and state.") if r[0] == "dependency"]
    assert link == {"source": "ZIP code", "targets": ["city", "state"]}
    [(_, link)] = [r for r in rules("City and state are populated from the postal code") if r[0] == "dependency"]
    assert link["source"] == "postal code" and link["targets"] == ["City", "state"]


def test_extraction_keeps_the_revision_the_criterion_and_the_clause_that_state_each_rule():
    found = extract(requirement(("Name", "a customer registers", "the customer enters a first name",
                                 "the first name has at most 18 characters"), version=4))
    [rule] = [r for r in found if r["kind"] == "max_length"]
    assert rule["source"]["requirement_id"] == "REQ-1" and rule["source"]["version"] == 4 and rule["source"]["ref"] == "AC-1"
    assert "18" in rule["clause"] and rule["source"]["hash"]
    other = extract(requirement(("Name", "a customer registers", "the customer enters a first name",
                                 "the first name has at most 20 characters"), version=5))
    assert [r["source"]["hash"] for r in found if r["kind"] == "max_length"] != [
        r["source"]["hash"] for r in other if r["kind"] == "max_length"]
    # Functional behaviours, workflow and business constraints are read too.
    more = extract(requirement(functional=["Nickname is limited to 12 characters"], constraints="Phone number must be 10 digits"))
    assert {(r["kind"], r["source"]["ref"]) for r in more} >= {("max_length", "FR-1"), ("exact_length", "constraints")}


def lengths(found, tag_prefix=""):
    return sorted((len(c["value"]), c["expect"]["outcome"]) for c in found if c["tag"].startswith(tag_prefix))


def test_a_stated_limit_gives_values_just_under_at_and_over_it_in_the_fields_own_alphabet():
    page_ = page(field(0, "First name *"), field(1, "Phone number", type="tel"), field(2, "Comments"))
    found = cases.build(extract(requirement(
        ("Name", "a customer registers", "enters a first name", "First name must contain only letters and be at most 18 characters"),
        ("Phone", "a customer registers", "enters a phone", "Phone number must be 10 digits"))), page_)
    first = [c for c in found if c["control"].startswith("First name")]
    assert lengths(first, "max_length") == [(17, "accept"), (18, "accept"), (19, "reject")]
    assert all(c["value"].isalpha() for c in first if c["tag"].startswith("max_length"))
    # A digit and a special character are the invalid characters of a letters-only field, and are short enough.
    bad = {c["tag"]: c["value"] for c in first if c["tag"].startswith("charset+") and c["expect"]["outcome"] == "reject"}
    assert any(any(ch.isdigit() for ch in v) for v in bad.values()) and any("#" in v for v in bad.values())
    phone = [c for c in found if c["control"] == "Phone number"]
    assert lengths(phone, "exact_length") == [(9, "reject"), (10, "accept"), (11, "reject")]
    assert all(c["value"].isdigit() for c in phone), "digits are the phone's alphabet"
    assert not [c for c in found if c["control"] == "Comments"], "no rule names this field"
    assert all(c["authority"] == "requirement" and c["source"]["ref"] for c in found)
    assert len({c["id"] for c in found}) == len(found)


def test_changing_the_requirement_changes_the_cases_and_no_code():
    page_ = page(field(0, "Nickname"))
    make = lambda limit, version: cases.build(extract(requirement(  # noqa: E731
        ("N", "g", "w", f"The nickname must be at most {limit} characters"), version=version)), page_)
    old, new = make(12, 1), make(30, 2)
    assert lengths(old, "max_length") == [(11, "accept"), (12, "accept"), (13, "reject")]
    assert lengths(new, "max_length") == [(29, "accept"), (30, "accept"), (31, "reject")]
    assert not {c["id"] for c in old} & {c["id"] for c in new}, "a case belongs to one revision of one rule"
    assert {c["source"]["version"] for c in new} == {2}


def test_a_required_field_an_optional_one_and_an_email_each_get_their_own_kind_of_case():
    page_ = page(field(0, "Email address", type="email"), field(1, "Middle name"), field(2, "Last name"))
    found = cases.build(extract(requirement(
        ("Email", "g", "w", "The email address is required and must be a valid email address"),
        ("Middle", "g", "w", "Middle name is optional and at most 10 characters"),
        ("Last", "g", "w", "The last name must not be left blank"))), page_)
    by = lambda control, tag: [c for c in found if c["control"] == control and c["tag"].startswith(tag)]  # noqa: E731
    assert [c["value"] for c in by("Email address", "required")] == [""]
    assert sorted(c["expect"]["outcome"] for c in by("Email address", "email")) == ["accept", "reject", "reject", "reject"]
    assert by("Middle name", "required") == [], "an optional field is not tested for being empty"
    assert by("Middle name", "max_length"), "but its stated limit is"
    assert [c["category"] for c in by("Last name", "required")] == ["mandatory"]


def test_age_bands_are_tested_at_their_edges_only_and_a_birth_date_is_made_for_a_controlled_day():
    clause = ("Customer type is determined by age: Juniors 5-16, Young adults 17-25, Players 26-54, Seniors 55-100.")
    found = extract(requirement(("Type", "g", "w", clause)))
    by_age = cases.build(found, page(field(0, "Age", role="spinbutton", type="number"), field(1, "Customer type")),
                         date(2026, 12, 18))
    values = [(c["value"], c["expect"]["derived"]["label"]) for c in by_age]
    assert ("5", "Juniors") in values and ("16", "Juniors") in values and ("17", "Young adults") in values
    assert ("100", "Seniors") in values and ("55", "Seniors") in values
    assert not [v for v, _ in values if int(v) < 5 or int(v) > 100], "nothing is asked outside the stated bands"
    assert {c["expect"]["derived"]["output"] for c in by_age} == {"textbox Customer type"}
    assert all(c["category"] == "band" and c["expect"]["outcome"] == "derive" for c in by_age)

    # The requirement speaks of age and the page asks for a date of birth: the age is made from a date.
    born = cases.build(found, page(field(0, "Date of birth", type="date"), field(1, "Customer type")), date(2026, 12, 18))
    values = {c["tag"]: c["value"] for c in born}
    assert values["band+Juniors+low"] == "2021-12-18", "exactly five years old on the controlled day"
    assert values["band+Juniors+high"] == "2009-12-19", "one day before turning seventeen is still sixteen"
    assert values["band+Young adults+first-day"] == "2009-12-18", "the day the band starts"
    assert cases.build(found, page(field(0, "Customer type"))) == [], "no age or birth date field, nothing to enter"
    # A leap day does not break the date of birth.
    assert cases.years_before(date(2028, 2, 29), 1) == date(2027, 2, 28)


def test_a_control_with_no_stated_rule_gets_nothing_and_the_form_is_asked_for_its_way_forward():
    items = [field(0, "Notes"), {**field(1, "Next", role="button"), "type": "button"}, field(2, "Other", role="button")]
    assert cases.build(extract(requirement(("A", "g", "w", "Something happens"))), page(*items)) == []
    found = cases.submit_control(page(*items), items[0])
    assert found["name"] == "Next"
    assert cases.valid_sample(field(0, "x"), []) == "" and cases.valid_sample(
        field(0, "Code"), extract(requirement(("C", "g", "w", "The code must be exactly 4 digits")))) == "1234"


def test_a_confirmation_is_never_what_a_refused_value_is_expected_to_show():
    assert message_of('the quantity is between 1 and 10 and "Added to cart." is shown') == ""
    assert message_of('"Customer registered." is shown') == ""
    assert message_of('"First name is required." is shown when it is empty') == "First name is required."
    assert message_of('"Registration is closed" is shown') == "Registration is closed"
    assert message_of('"You do not have access" is shown') == "You do not have access"


def test_a_rule_belongs_to_the_field_of_its_own_statement_not_to_every_field_a_sentence_names():
    spec = requirement(("Registration", "staff open the form", "staff select Register",
                        "First name is required and at most 18 letters, Age is between 18 and 99, and "
                        "\"Customer registered.\" is shown"))
    controls = [field(0, "First name"), field(1, "Age", role="spinbutton", type="number")]
    built = cases.build(extract(spec), page(*controls))
    by_field = {}
    for item in built:
        by_field.setdefault(item["control"], set()).add(item["tag"])
    assert not any(tag.startswith("range") for tag in by_field["First name"])
    assert by_field["Age"] >= {"range-low", "range-high", "range-under", "range-over"}
    # Lists inside one statement stay together, and a quoted message with commas is not split.
    assert kinds("Surname holds letters, spaces, hyphens and apostrophes only")
    assert [c["clause"] for c in extract(requirement(("A", "g", "w", 'Name is required, "Name, as typed, is required." is shown')))]


def test_a_date_that_must_not_lie_on_one_side_of_today_is_tried_on_that_side_and_on_today():
    from backend.functional_testing.driven.constraints import date_side

    assert date_side("Dates in the past are refused") == "past"
    assert date_side("A date before today cannot be chosen") == "past"
    assert date_side("A future date is not allowed") == "future"
    assert date_side("Past appointments are listed") is None, "listing says nothing about refusing"
    assert date_side("The date is shown") is None
    spec = requirement(("Booking", "a patient opens the form", "selects Book", "Dates in the past are refused"))
    built = cases.build(extract(spec), page(field(0, "Date", type="date")), today=date(2026, 12, 21))
    by_tag = {c["tag"]: (c["value"], c["expect"]["outcome"]) for c in built}
    assert by_tag == {"date-refused": ("2026-12-20", "reject"), "date-today": ("2026-12-21", "accept")}
    assert cases.build(extract(spec), page(field(0, "Date")), today=date(2026, 12, 21)) == []
