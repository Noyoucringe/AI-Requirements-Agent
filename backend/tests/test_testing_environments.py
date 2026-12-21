"""Testing environments: who may manage them, and what an authorization is allowed to cover.

No browser starts and no request leaves the machine: names are resolved by a stand-in resolver.
"""

import socket

import pytest

from backend.functional_testing.external import config, safety

from .test_functional_testing import BASE, enabled_world

ENV = BASE + "/environments"
PUBLIC, METADATA = "93.184.216.34", "169.254.169.254"


def resolver(answers):
    def resolve(host, port, **_):
        if host not in answers:
            raise socket.gaierror
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers[host], port))]
    return resolve


def body(world, **changes):
    row = {"project_id": world.ids["PA1"], "name": "Golf staging", "type": "staging",
           "base_url": "https://staging.golf.example", "scope": {"paths": ["/customers"]},
           "auth": {"method": "form", "credential_ref": "GOLF_STAGING", "login_path": "/login",
                    "user_label": "Email", "secret_label": "Password", "submit_label": "Sign in",
                    "password": "must-never-be-kept"},
           "allowed_writes": [{"method": "POST", "path": "/api/customers"}]}
    return {**row, **changes}


@pytest.mark.explicit_scope
def test_an_environment_is_authorized_by_an_administrator_and_only_for_the_settings_given(provider_server):
    with enabled_world(provider_server[0]) as world:
        app = world.client.app
        app.state.resolver = resolver({"staging.golf.example": PUBLIC, "evil.staging.golf.example": METADATA})
        su, qe, rev = world.user("su"), world.user("qe"), world.user("rev")

        # Only the Super User manages, validates and authorizes.
        assert qe.post(ENV, json=body(world)).status_code == 403
        made = su.post(ENV, json=body(world))
        assert made.status_code == 201, made.text
        row = made.json()
        eid = row["environment_id"]
        assert row["authorization"]["state"] == "pending" and row["read_only"] is False
        # A secret in the request is never kept anywhere.
        stored = app.state.functional.runs.db.functional_test_environments.find_one({"environment_id": eid})
        assert "must-never-be-kept" not in repr(stored)
        for person in (qe, rev):
            assert person.post(f"{ENV}/{eid}/validate").status_code == 403
            assert person.post(f"{ENV}/{eid}/authorize", json={}).status_code == 403
        # Readers see the environment but not which credential it uses.
        seen = qe.get(ENV).json()["environments"]
        assert [e["environment_id"] for e in seen] == [eid] and "credential_ref" not in seen[0]["auth"]
        assert su.get(ENV).json()["environments"][0]["auth"]["credential_ref"] == "GOLF_STAGING"
        for key in ("ba", "mem", "outsider", "newbie"):
            assert world.user(key).get(ENV).status_code == 403, key
        assert qe.get(ENV, params={"project_id": world.ids["PB1"]}).status_code == 404

        # The credential is not configured on this server, so validation says so; authorization does not need it.
        checks = su.post(f"{ENV}/{eid}/validate").json()
        assert {c["name"]: c["ok"] for c in checks["checks"]}["Credential reference"] is False
        approved = su.post(f"{ENV}/{eid}/authorize", json={"note": "Staging copy, synthetic data only."})
        assert approved.status_code == 200 and approved.json()["authorization"]["current"] is True
        assert config.usable(app.state.functional.environments.get(eid, app.state.store.org_id)) == ""

        # Changing what an authorization covers withdraws it; changing a limit does not.
        kept = su.put(f"{ENV}/{eid}", json=body(world, limits={"max_actions": 5}))
        assert kept.json()["authorization"]["current"] is True and kept.json()["limits"]["max_actions"] == 5
        wider = su.put(f"{ENV}/{eid}", json=body(world, allowed_writes=[{"method": "POST", "path": "/api/orders"}]))
        assert wider.json()["authorization"]["current"] is False
        assert su.post(f"{ENV}/{eid}/revoke", json={}).json()["authorization"]["state"] == "revoked"

        # Destinations a run may never use.
        for changes in ({"type": "production"}, {"base_url": "http://staging.golf.example"},
                        {"base_url": "https://user:pw@staging.golf.example"}, {"base_url": "https://10.0.0.5"},
                        {"base_url": "https://golf.example"},  # nothing says it is not production
                        {"allowed_origins": ["https://other.example"], "type": "local"},
                        {"allowed_writes": [{"method": "POST", "path": "/.*"}]},
                        {"auth": {"method": "form", "credential_ref": "bad ref"}}):
            assert su.post(ENV, json=body(world, name="x" + str(sorted(changes)), **changes)).status_code == 422, changes
        confirmed = su.post(ENV, json=body(world, name="Confirmed", base_url="https://golf.example",
                                            confirmed_non_production=True))
        assert confirmed.status_code == 201
        # A name that resolves to the cloud metadata address is not authorized.
        evil = su.post(ENV, json=body(world, name="Evil", base_url="https://evil.staging.golf.example")).json()
        assert su.post(f"{ENV}/{evil['environment_id']}/authorize", json={}).status_code == 409
        # A project of another team cannot be targeted by a project member.
        assert su.post(ENV, json=body(world, project_id="PROJ-none")).status_code == 404
        assert world.count("audit_logs", {"action": "testing_environment.authorized", "resource_id": eid}) == 1


def test_a_loopback_fixture_needs_a_local_environment_and_never_this_applications_ports():
    class Cfg:
        backend_port, gateway_port = 8000, 5173
        origins = ["http://localhost:5173"]

        class mongodb_uri:
            @staticmethod
            def get_secret_value():
                return "mongodb://127.0.0.1:27017"

        functional_tests_max_actions, functional_tests_timeout_seconds = 40, 300

    ok = config.build({"project_id": "P", "name": "Fixture", "type": "local", "base_url": "http://127.0.0.1:9100"}, Cfg)
    assert ok["base_url"] == "http://127.0.0.1:9100" and ok["limits"]["max_actions"] == 40
    for url in ("http://127.0.0.1:8000", "http://127.0.0.1:27017"):
        with pytest.raises(safety.Unsafe):
            config.build({"project_id": "P", "name": "F", "type": "local", "base_url": url}, Cfg)
    with pytest.raises(safety.Unsafe):
        config.build({"project_id": "P", "name": "F", "type": "staging", "base_url": "http://127.0.0.1:9100"}, Cfg)
    # A limit can be shortened, never lengthened past the server's.
    assert config.build({"project_id": "P", "name": "F", "type": "local", "base_url": "http://127.0.0.1:9100",
                         "limits": {"max_actions": 999}}, Cfg)["limits"]["max_actions"] == 40
