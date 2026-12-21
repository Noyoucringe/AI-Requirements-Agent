"""A session on an authorized environment: applications the agent has never seen, served on loopback.

The mock model chooses by kind of control only. Which defects each application carries is known to this file alone;
the agent receives pages and approved requirements, never a defect, a selector or an expected answer.
"""

import os
import time

import pytest
from pymongo import MongoClient

from .benchmark.policy import choose
from .fixtures.sites import TODAY, Running
from .test_functional_sessions import forget, start, wait_for_session
from .test_functional_testing import BASE, browser, enabled_world

pytestmark = pytest.mark.explicit_scope
ENV = BASE + "/environments"
ROOMY = {"functional_tests_autonomous": True, "functional_tests_slow_mo_ms": 0, "functional_tests_max_actions": 60,
         "functional_tests_agent_requests": 100, "functional_tests_agent_tokens": 500000,
         "functional_tests_timeout_seconds": 900}
WRITES = {
    "shop": [{"method": "POST", "path": "/cart/(add|remove)"}, {"method": "POST", "path": "/checkout"}],
    "register": [{"method": "POST", "path": "/customers"}, {"method": "POST", "path": "/customers/[0-9]+/delete"}],
    "appointments": [{"method": "POST", "path": "/book"}, {"method": "POST", "path": "/appointments/[0-9]+/cancel"}],
}
START = {"shop": "/", "register": "/customers", "appointments": "/"}


def requirement(rid, title, *criteria):
    return {"requirement_id": rid, "version": 1, "title": title, "status": "approved",
            "template": {"criteria": [{"ref": f"AC-{n}", "title": t, "given": g, "when": w, "then": th}
                                      for n, (t, g, w, th) in enumerate(criteria, 1)],
                         "functional": [], "business": {"constraints": {"value": "", "state": "stated"}}}}


REQUIREMENTS = {
    "shop": [
        requirement("REQ-S1", "Add items to the cart",
                    ("Quantity", "a shopper is viewing the catalog", "the shopper adds an item with Add to cart",
                     "the quantity is between 1 and 10 and \"Added to cart.\" is shown")),
        requirement("REQ-S2", "Checkout",
                    ("Name", "a shopper has items in the cart", "the shopper selects Place order",
                     "Full name is required and \"Order placed.\" is shown")),
    ],
    "register": [
        requirement("REQ-C1", "Register a customer",
                    ("Registration", "a member of staff opens the registration form",
                     "the member of staff selects Register customer",
                     "First name is required and at most 18 letters, Age is between 18 and 99, "
                     "Email must be a valid email address, and \"Customer registered.\" is shown")),
    ],
    "appointments": [
        requirement("REQ-A1", "Book an appointment",
                    ("Booking", "a patient opens the booking form", "the patient selects Book appointment",
                     "Service, date, time and patient name are required, dates in the past are refused and "
                     "\"Appointment booked.\" is shown")),
    ],
}


def run(world, su, kind, defects, monkeypatch, seconds=600, device="desktop"):
    """One session on one fixture application; returns the finished session view and the running site."""
    app = world.client.app
    secret = "fixture-" + kind
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_USER", "tester")
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_SECRET", secret)
    org = app.state.store.org_id
    project = world.ids["PA1"]
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as client:
        client[world.cfg.mongodb_database].requirements.insert_many(
            [dict(r, organization_id=org, project_id=project) for r in REQUIREMENTS[kind]],
            bypass_document_validation=True)  # the engine reads only the approved wording
    with Running(kind, defects, user="tester", secret=secret) as site:
        auth = ({"method": "form", "credential_ref": "FIXTURE", "login_path": "/login", "user_label": "Username",
                 "secret_label": "Password", "submit_label": "Sign in"}
                if site.site.needs_login else {"method": "none"})
        body = {"project_id": project, "name": f"{kind} fixture", "type": "local", "base_url": site.url,
                "start_path": START[kind], "auth": auth, "allowed_writes": WRITES[kind],
                "reference": {"date": TODAY}, "evidence": {"video": False, "trace": False}}
        made = su.post(ENV, json=body)
        assert made.status_code == 201, made.text
        eid = made.json()["environment_id"]
        assert su.post(f"{ENV}/{eid}/authorize", json={"note": "Throwaway loopback fixture."}).status_code == 200
        sid = start(su, strategy="environment", environment_id=eid, mode="headless", device=device)
        try:
            return wait_for_session(su, sid, seconds=seconds), site, sid
        finally:
            forget(app.state.functional.runs, sid)


#: Harness-only: which planted defect each finding is about, judged from the finding's own feature and words.
#: The agent never receives these names, patterns or this table.
DEFECTS = {
    "shop": {"quantity_unbounded": r"quantity", "blank_name": r"full name", "cart_total": r"\btotal\b",
             "order_not_saved": r"place order|orders", "remove_noop": r"remove",
             "wide_layout": r"page width"},
    "register": {"blank_first_name": r"first name", "age_floor": r"\bage\b", "duplicate_email": r"email",
                 "delete_noop": r"delete", "search_ignored": r"search|find"},
    "appointments": {"past_date": r"\bdate\b", "double_booking": r"book appointment|\btime\b",
                     "cancel_noop": r"cancel"},
}


def measure(kind, planted, view, calls, seconds):
    """Detected, missed and false positives for one finished session, from what the agent reported."""
    import re

    data = view["exploration"]
    findings = [d for d in data["defects"] if d["status"] != "dismissed"]
    text = lambda d: d["feature"].lower()  # noqa: E731  # attributed by the control it is about, nothing else
    detected = {name for name in planted if any(re.search(DEFECTS[kind][name], text(d)) for d in findings)}
    unexplained = [d for d in findings if not any(re.search(DEFECTS[kind][name], text(d)) for name in planted)]
    counts = data["counts"]
    return {"app": kind, "planted": sorted(planted), "detected": sorted(detected), "missed": sorted(set(planted) - detected),
            "false_positives": [ascii(d["feature"] + " | " + d["actual"][:100]) for d in unexplained],
            "passed": counts["passed"], "failed": counts["failed"], "unverified": counts["unverified"],
            "tests": len(data["tests"]), "model_requests": len(calls),
            "tokens": data["usage"]["total_tokens"], "seconds": round(seconds)}


def session(provider_server, kind, defects, monkeypatch, device="desktop"):
    url, state = provider_server
    calls = []

    def recorded(data):
        calls.append(data)
        return choose(data)

    state.update(explore=recorded, usage=True)
    started = time.monotonic()
    with enabled_world(url, **ROOMY) as world:
        view, site, _ = run(world, world.user("su"), kind, defects, monkeypatch, device=device)
    if os.environ.get("ENV_RUN_VERBOSE"):
        data = view["exploration"]
        print("REASON", ascii(data["reason"]), view["status"])
        print("  REQUESTS", site.site.requests[-40:])
        for h in data.get("history", [])[-40:]:
            print("  STEP", h["step"], ascii(h["action"][:70]), "|", ascii(str(h.get("messages"))[:90]), "|", h.get("result", {}).get("status"))
        print("  INVENTORY", [ascii(i)[:200] for i in data["inventory"] if "Date" in i["feature"]][:3])
        for d in data["defects"]:
            print("  DEFECT", d["status"], d["rule"], ascii(d["feature"]), "|", ascii(d["actual"][:160]))
        for t in data["tests"]:
            print("  TEST", t["status"], ascii(t["feature"]), "|", ascii(t["action"][:70]), "|", ascii(t["actual"][:110]))
    return measure(kind, defects, view, calls, time.monotonic() - started), view


@browser
@pytest.mark.parametrize("kind", ["shop", "register", "appointments"])
def test_defective_and_healthy_applications_are_told_apart(provider_server, monkeypatch, kind):
    healthy, healthy_view = session(provider_server, kind, (), monkeypatch)
    print("HEALTHY", healthy)
    assert healthy["false_positives"] == [] and healthy["failed"] == 0, healthy
    assert healthy["passed"] >= 3 and healthy["model_requests"] <= 40, healthy
    planted, view = session(provider_server, kind, tuple(DEFECTS[kind]), monkeypatch)
    print("PLANTED", planted)
    assert planted["false_positives"] == [], planted
    assert len(planted["detected"]) >= FLOOR[kind], planted
    assert view["exploration"]["usage"]["attempts"] == planted["model_requests"]


#: What the label-blind mock model and the engine are demonstrated to find today, not a target.
FLOOR = {"shop": 4, "register": 2, "appointments": 2}
