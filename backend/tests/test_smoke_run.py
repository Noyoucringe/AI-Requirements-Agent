"""Running an approved smoke suite on an authorized application, in a real browser, with no model.

The suite is a spreadsheet of cases in the fixed grammar. Cases that hold pass; a failed expectation is a defect; a control
that cannot be found is reported for a person, never guessed; a control that is plainly the same is used for that run only."""



from .fixtures.sites import TODAY, Running
from .test_environment_runs import ENV, START, WRITES
from .test_functional_sessions import forget, start, wait_for_session
from .test_functional_testing import BASE, browser, enabled_world

SUITE = (
    "Case ID,Title,Steps,Expected result,Priority\n"
    'TC-1,Open the customer list,"open /customers\nexpect text ""Customers""",The list is shown,High\n'
    'TC-2,Register a customer,"open /customers/new\nfill ""First name"" with ""Smokea""\nfill ""Age"" with ""31""\n'
    'fill ""Email"" with ""smokea@mail.example""\nclick ""Register customer""\nexpect text ""Customer registered.""",'
    'A customer is registered,Medium\n'
    'TC-3,Register with a renamed button,"open /customers/new\nfill ""First name"" with ""Smokeb""\nfill ""Age"" with ""32""\n'
    'fill ""Email"" with ""smokeb@mail.example""\nclick ""Register customer now""\nexpect text ""Customer registered.""",'
    'A customer is registered,Medium\n'
    'TC-4,An expectation that does not hold,"open /customers\nexpect text ""Quarterly revenue""",It is shown,High\n'
    'TC-5,A control that is not there,"open /customers\nclick ""Export everything""\nexpect text ""Exported""",It exports,Low\n'
)


@browser
def test_an_approved_suite_runs_and_reports_pass_fail_and_unverified(provider_server, monkeypatch):
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_USER", "tester")
    monkeypatch.setenv("FUNCTIONAL_TESTS_CRED_FIXTURE_SECRET", "fixture-register")
    with enabled_world(provider_server[0], functional_tests_autonomous=False, functional_tests_slow_mo_ms=0,
                       functional_tests_timeout_seconds=300) as world, Running("register", (), user="tester", secret="fixture-register") as site:
        app, su = world.client.app, world.user("su")
        project = world.ids["PA1"]
        body = {"project_id": project, "name": "register fixture", "type": "local", "base_url": site.url,
                "start_path": START["register"], "allowed_writes": WRITES["register"], "reference": {"date": TODAY},
                "auth": {"method": "form", "credential_ref": "FIXTURE", "login_path": "/login", "user_label": "Username",
                         "secret_label": "Password", "submit_label": "Sign in"},
                "evidence": {"video": False, "trace": False}}
        eid = su.post(ENV, json=body).json()["environment_id"]
        assert su.post(f"{ENV}/{eid}/authorize", json={"note": "Throwaway loopback fixture."}).status_code == 200
        smoke = f"{BASE}/smoke"
        saved = su.post(smoke, data={"project_id": project}, files={"file": ("suite.csv", SUITE.encode(), "text/csv")})
        assert saved.status_code == 201, saved.text
        suite = saved.json()
        assert all(not c["problems"] for c in suite["cases"])
        # Not approved yet: nothing runs.
        refused = su.post(f"{BASE}/sessions", json={"strategy": "smoke", "environment_id": eid, "suite_id": suite["suite_id"], "mode": "headless"})
        assert refused.status_code == 409
        assert su.post(f"{smoke}/{suite['suite_id']}/approve", json={"version": suite["version"]}).status_code == 200
        sid = start(su, strategy="smoke", environment_id=eid, suite_id=suite["suite_id"], mode="headless")
        try:
            view = wait_for_session(su, sid, seconds=240)
        finally:
            forget(app.state.functional.runs, sid)
        data = view["exploration"]
        by_case = {t["case"]: t for t in data["tests"]}
        assert view["strategy"] == "smoke" and data["counts"]["passed"] == 3, data["counts"]
        assert {c: t["status"] for c, t in by_case.items()} == {
            "TC-1": "passed", "TC-2": "passed", "TC-3": "passed", "TC-4": "failed", "TC-5": "unverified"}, \
            {c: t["actual"] for c, t in by_case.items()}
        assert "used \"Register customer\"" in by_case["TC-3"]["actual"] and data["healed"][0]["used"] == "Register customer"
        assert "Export everything" in by_case["TC-5"]["actual"] and "was not found" in by_case["TC-5"]["actual"]
        assert [d["feature"] for d in data["defects"]] == ["An expectation that does not hold"]
        assert data["defects"][0]["severity"] == "high" and data["defects"][0]["rule"] == "smoke"
        assert data["usage"]["attempts"] == 0, "a smoke run asks no model"
        # The two registrations really happened, in the application.
        assert {r["first"] for r in site.site.rows} >= {"Smokea", "Smokeb"}
        assert view["status"] == "failed"
