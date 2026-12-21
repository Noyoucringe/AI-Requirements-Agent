"""The checks that compare one observation with another, on hand-made pages. No browser and no model are involved.

Each check must fire when its evidence is plain and stay silent when the page is merely unusual.
"""

from backend.functional_testing.exploration import workflow as wf


def page(path="/cart", heading="Cart", rows=(), text="", messages=(), controls=(), kind="list"):
    return {"path": path, "heading": heading, "text": text, "messages": list(messages), "controls": list(controls),
            "structures": [{"kind": kind, "rows": list(rows), "count": len(rows), "headers": []}] if rows is not None else []}


def button(index, name, row="", form=0):
    return {"index": index, "role": "button", "name": name, "form": form, "row": row, "context": ""}


def test_a_total_that_is_not_the_sum_of_its_lines_is_reported_and_a_right_one_is_not():
    lines = ["Trail shoes x 2 = $160 Remove", "Rain jacket x 1 = $120 Remove", "Water bottle x 1 = $15 Remove"]
    wrong = page(rows=lines, text="Cart Total: $135")
    right = page(rows=lines, text="Cart Total: $295")
    found = wf.arithmetic(wrong)
    assert found["rule"] == "arithmetic" and "295" in found["actual"] and "135" in found["actual"]
    assert "Total" in found["feature"]
    assert wf.arithmetic(right) is None
    assert wf.arithmetic(page(rows=lines[:1], text="Total: $1")) is None, "one line is not enough to compare"
    assert wf.arithmetic(page(rows=lines, text="Cart")) is None, "no total is shown"
    assert wf.arithmetic(page(rows=["Order 1: Pat - $80", "Order 2: Sam - $15"], text="Orders")) is None


def test_a_row_the_page_says_it_removed_must_be_gone():
    row = "Ada - ada@mail.example Delete customer"
    before = page("/customers", "Customers", [row, "Boris - b@mail.example Delete customer"],
                  controls=[button(3, "Delete customer", row), button(4, "Delete customer", "Boris - b@mail.example Delete customer")])
    option = {"tool": "submit", "name": "Delete customer", "args": {"index": 3}}
    still = page("/customers", "Customers", [row], messages=["Customer deleted."], controls=[button(3, "Delete customer", row)])
    gone = page("/customers", "Customers", [], messages=["Customer deleted."], controls=[])
    silent = page("/customers", "Customers", [row], messages=[], controls=[button(3, "Delete customer", row)])
    assert wf.not_removed(option, before, still)["rule"] == "removal"
    assert wf.not_removed(option, before, gone) is None
    assert wf.not_removed(option, before, silent) is None, "a page that claims nothing is not caught out"
    assert wf.not_removed({"tool": "submit", "name": "Save", "args": {"index": 3}}, before, still) is None


def test_a_record_the_page_says_was_saved_must_be_where_records_are_listed():
    form = page("/checkout", "Checkout", None, controls=[button(5, "Place order", form=0)])
    option = {"tool": "submit", "name": "Place order", "feature": "button Place order (Checkout)", "args": {"index": 5}}
    memory = wf.new_memory()
    memory["typed"]["/checkout#0"] = {"1": "Abcdef"}
    empty = page("/orders", "Orders", [], messages=["Order placed."])
    listed = page("/orders", "Orders", ["Order 1: Abcdef - $80"], messages=["Order placed."])
    assert wf.not_kept(memory, option, form, empty)["rule"] == "unsaved"
    assert wf.not_kept(memory, option, form, listed) is None
    # A list that shows only the first page of many proves nothing about a record on another page.
    paged = page("/customers", "Customers", ["Ada", "Boris"], messages=["Customer registered."], text="Customers Next page")
    memory["seen"]["/customers"] = ["Ada", "Boris"]
    assert wf.not_kept(memory, option, form, paged) is None
    # Refusals and other buttons are not claims.
    assert wf.not_kept(memory, option, form, page("/orders", "Orders", [], messages=["Your cart is empty."])) is None
    assert wf.not_kept(memory, {**option, "name": "Find"}, form, empty) is None
    assert wf.not_kept(memory, {**option, "name": "Delete order"}, form, empty) is None


def test_memory_keeps_what_was_typed_until_the_form_is_sent_and_the_rows_last_seen():
    before = page("/checkout", "Checkout", None, controls=[button(1, "Full name", form=0), button(5, "Place order", form=0)])
    memory = wf.new_memory()
    fill = {"tool": "fill", "name": "Full name", "args": {"index": 1, "value": "Abcdef"}}
    memory = wf.remember(memory, fill, before, before)
    assert memory["typed"] == {"/checkout#0": {"1": "Abcdef"}}
    memory = wf.remember(memory, {"tool": "fill", "name": "Full name", "args": {"index": 1, "value": ""}}, before, before)
    assert memory["typed"]["/checkout#0"] == {}
    seen = page("/orders", "Orders", ["Order 1"])
    memory = wf.remember(memory, {"tool": "navigate", "name": "Orders", "args": {"index": 9}}, before, seen)
    assert memory["seen"]["/orders"] == ["Order 1"]


def test_a_claim_is_checked_against_the_list_it_names_and_only_that_list():
    memory = wf.new_memory()
    orders = page("/orders", "Orders", [])
    memory = wf.remember(memory, {"tool": "navigate", "name": "Orders", "args": {}}, orders, orders)
    form = page("/checkout", "Checkout", None, controls=[button(5, "Place order")])
    sent = page("/checkout", "Checkout", None, messages=["Order placed."])
    memory = wf.remember(memory, {"tool": "submit", "name": "Place order", "args": {"index": 5}}, form, sent)
    assert wf.next_check(memory, sent) == "/orders"
    assert wf.stale_list(memory, orders)["rule"] == "unsaved"
    # A list that grew keeps the promise, and a list about something else is not owed anything.
    assert wf.stale_list(memory, page("/orders", "Orders", ["Order 1"])) is None
    assert wf.stale_list(memory, page("/catalog", "Catalog", [])) is None
    # Once a list has been looked at the claim is settled.
    memory = wf.remember(memory, {"tool": "navigate", "name": "Orders", "args": {}}, sent, page("/orders", "Orders", ["Order 1"]))
    assert memory["claims"] == [] and wf.next_check(memory, sent) is None
    # Removal claims are for the removal check, not this one.
    gone = page("/cart", "Cart", [], messages=["Item removed."])
    assert wf.remember(wf.new_memory(), {"tool": "submit", "name": "Remove", "args": {}}, form, gone)["claims"] == []
