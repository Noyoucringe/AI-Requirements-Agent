"""The web entry for a forwarded demonstration: host and origin rules, proxying, and cookies.

No network is used. The backend is replaced by a recording transport, and the one test that
needs the real application uses an isolated database.
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.testclient import TestClient as Starlette

from backend.app.config import Settings
from backend.gateway import NoCookies, make_gateway

HOST = "abc123-5173.inc1.devtunnels.ms"
ORIGIN = "https://" + HOST


def settings(**extra):
    return Settings(_env_file=None, llm_provider="lmstudio", llm_model="m", **extra)


def demo(**extra):
    return settings(demo_mode_enabled=True, demo_public_origin=ORIGIN, demo_allowed_host=HOST, **extra)


@pytest.fixture
def built(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (dist / ".env").write_text("SECRET=1", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    return dist


class Chunks(httpx.AsyncByteStream):
    """A response body that is genuinely streamed, as a real server's is."""

    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self):
        yield self.data


class Backend:
    """Records what the gateway sends and answers like a small backend."""

    def __init__(self):
        self.seen = []

    def __call__(self, request: httpx.Request):
        self.seen.append(request)
        if request.url.path.endswith("/boom"):
            raise httpx.ConnectError("down")
        body = json.dumps({"path": request.url.path, "query": request.url.query.decode()}).encode()
        return httpx.Response(
            200,
            stream=Chunks(body),
            headers=[("set-cookie", "a=1; HttpOnly"), ("set-cookie", "b=2; HttpOnly"), ("content-type", "application/json")],
        )


def gateway(cfg, dist):
    backend = Backend()
    client = httpx.AsyncClient(transport=httpx.MockTransport(backend))
    return Starlette(make_gateway(cfg, dist, client=client), base_url="http://localhost:5173"), backend


# --- configuration -----------------------------------------------------------------------------


def test_demonstration_mode_is_off_by_default():
    cfg = settings()
    assert cfg.demo_mode_enabled is False and cfg.demo_origin == "" and cfg.demo_host == ""


@pytest.mark.parametrize(
    "origin,host",
    [
        ("", ""),
        ("http://abc.example.com", "abc.example.com"),
        ("https://*.example.com", "*.example.com"),
        ("https://abc.example.com/path", "abc.example.com"),
        ("https://abc.example.com", "other.example.com"),
        ("https://abc.example.com:8443", "abc.example.com"),
        ("https://localhost", "localhost"),
        ("https://127.0.0.1", "127.0.0.1"),
        ("https://user:pass@abc.example.com", "abc.example.com"),
        ("https://abc.example.com,https://evil.example.com", "abc.example.com"),
    ],
)
def test_an_invalid_demonstration_address_stops_startup(origin, host):
    with pytest.raises(ValidationError):
        settings(demo_mode_enabled=True, demo_public_origin=origin, demo_allowed_host=host)


def test_the_gateway_only_proxies_to_this_machine(built):
    with pytest.raises(ValueError):
        make_gateway(settings(), built, upstream="http://10.0.0.5:8000")


# --- host and origin ---------------------------------------------------------------------------


def test_loopback_works_and_other_hosts_are_refused(built):
    c, backend = gateway(settings(), built)
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/health", headers={"host": "evil.example.com"}).status_code == 421
    assert c.get("/", headers={"host": HOST}).status_code == 421  # the forwarded host is not served unless enabled
    assert len(backend.seen) == 1


def test_only_the_configured_forwarded_host_is_served_in_demonstration_mode(built):
    c, _ = gateway(demo(), built)
    assert c.get("/", headers={"host": HOST}).status_code == 200
    assert c.get("/", headers={"host": "other.inc1.devtunnels.ms"}).status_code == 421
    assert c.get("/", headers={"host": "x." + HOST}).status_code == 421
    assert c.get("/", headers={"host": "localhost:5173"}).status_code == 200


def test_origins_are_matched_exactly(built):
    c, backend = gateway(demo(), built)
    ok = c.post("/api/auth/federated", headers={"host": HOST, "origin": ORIGIN}, content=b"{}")
    assert ok.status_code == 200
    for origin in ("https://evil.example.com", "http://" + HOST, ORIGIN + ".evil.com", "null", "https://x." + HOST):
        bad = c.post("/api/auth/federated", headers={"host": HOST, "origin": origin}, content=b"{}")
        assert bad.status_code == 403, origin
    assert len(backend.seen) == 1
    off, _ = gateway(settings(), built)
    assert off.post("/api/x", headers={"origin": ORIGIN}, content=b"{}").status_code == 403


# --- proxying ----------------------------------------------------------------------------------


def test_the_proxy_keeps_method_body_query_and_cookies_and_states_the_forwarded_scheme_itself(built):
    c, backend = gateway(demo(), built)
    answer = c.post(
        "/api/requirements/REQ-000001/decision?project_id=P%201&x=1&x=2",
        headers={
            "host": HOST, "origin": ORIGIN, "cookie": "qcoe_session=abc", "x-csrf-token": "tok",
            "x-forwarded-proto": "http", "x-forwarded-host": "evil.example.com", "x-forwarded-for": "6.6.6.6",
            "content-type": "application/json",
        },
        content=b'{"status":"approved"}',
    )
    assert answer.status_code == 200
    sent = backend.seen[-1]
    assert sent.method == "POST" and sent.read() == b'{"status":"approved"}'
    assert sent.url.path == "/api/requirements/REQ-000001/decision"
    assert sent.url.query.decode() == "project_id=P%201&x=1&x=2"
    assert sent.headers["cookie"] == "qcoe_session=abc" and sent.headers["x-csrf-token"] == "tok"
    assert sent.headers["host"] == "127.0.0.1:8000"
    # What a browser claims about forwarding is replaced by the gateway's own statement.
    assert sent.headers["x-forwarded-proto"] == "https" and sent.headers["x-forwarded-host"] == HOST
    assert "x-forwarded-for" not in sent.headers
    # Every Set-Cookie reaches the browser untouched.
    assert [v for k, v in answer.headers.multi_items() if k == "set-cookie"] == ["a=1; HttpOnly", "b=2; HttpOnly"]
    assert answer.headers["x-content-type-options"] == "nosniff"


def test_one_visitor_s_cookie_is_never_replayed_to_another(built):
    """The proxy must hold no cookies of its own: each browser sends and receives only its own."""
    c, backend = gateway(settings(), built)
    c.cookies.jar.set_policy(NoCookies())  # the test client is a browser stand-in that must not replay either
    assert c.get("/api/auth/session", headers={"cookie": "qcoe_session=alice"}).status_code == 200
    first = c.post("/api/auth/login", content=b"{}")  # the backend answers with Set-Cookie
    assert [v for k, v in first.headers.multi_items() if k == "set-cookie"]
    for _ in range(3):
        c.get("/api/auth/session")
    anonymous = [r for r in backend.seen if "cookie" not in r.headers]
    assert len(anonymous) == 4, [r.headers.get("cookie") for r in backend.seen]
    bob = c.get("/api/auth/session", headers={"cookie": "qcoe_session=bob"})
    assert bob.status_code == 200
    assert backend.seen[-1].headers["cookie"] == "qcoe_session=bob"


def test_local_requests_are_not_marked_as_https(built):
    c, backend = gateway(demo(), built)
    c.get("/api/health", headers={"x-forwarded-proto": "https"})
    assert "x-forwarded-proto" not in backend.seen[-1].headers


@pytest.mark.parametrize("path", ["/api/a/..%2fb", "/api/a/%2e%2e/b", "/api/a%5cb", "/api/%00", "/api/a b"])
def test_traversal_and_odd_paths_never_reach_the_backend(built, path):
    c, backend = gateway(settings(), built)
    answer = c.get(path)
    assert answer.status_code in {400, 404}
    assert not backend.seen or "passwd" not in str(backend.seen[-1].url)


def test_an_unreachable_backend_is_a_clean_502(built):
    c, _ = gateway(settings(), built)
    answer = c.get("/api/boom")
    assert answer.status_code == 502 and answer.json() == {"detail": "The service is not reachable."}


def test_uploads_are_streamed_with_their_length(built):
    c, backend = gateway(settings(), built)
    payload = b"x" * 300_000
    assert c.post("/api/analyses", content=payload, headers={"content-type": "application/octet-stream"}).status_code == 200
    assert len(backend.seen[-1].read()) == len(payload)


# --- the built client --------------------------------------------------------------------------


def test_the_gateway_serves_only_the_build_and_falls_back_to_the_page(built):
    c, _ = gateway(settings(), built)
    assert c.get("/").text == "<html>app</html>"
    assert c.get("/some/route").text == "<html>app</html>"
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/assets/missing.js").status_code == 404
    assert c.get("/index.html").headers["cache-control"] == "no-cache"
    for path in ("/.env", "/..%2foutside.txt", "/%2e%2e/outside.txt", "/assets/../../outside.txt", "/..\\outside.txt", "/backend/gateway.py"):
        answer = c.get(path)
        assert "SECRET" not in answer.text and "outside" not in answer.text, path
    assert c.get("/.env").status_code in {404}
    assert c.delete("/").status_code == 405


def test_an_unbuilt_client_is_reported_not_guessed(tmp_path):
    c, _ = gateway(settings(), tmp_path / "missing")
    assert c.get("/").status_code == 503


def test_the_health_report_names_each_part(built):
    c, _ = gateway(settings(), built)
    assert c.get("/gateway/health").json() == {"gateway": "ok", "backend": "ok", "client": True}


# --- cookies behind the gateway ---------------------------------------------------------------


def test_the_session_cookie_is_secure_only_for_the_trusted_forwarded_host(provider_server, tmp_path):
    from uuid import uuid4

    from pymongo import MongoClient

    from backend.app.auth import hash_password
    from backend.app.main import make_app

    name = "requirements_studio_test_" + uuid4().hex
    cfg = Settings(
        _env_file=None, mongodb_database=name, llm_provider="lmstudio", llm_model="m", llm_base_url=provider_server[0],
        auth_required=True, demo_mode_enabled=True, demo_public_origin=ORIGIN, demo_allowed_host=HOST,
    )
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_one({"_id": "demo@example.test", "password_hash": hash_password("synthetic demo pass"), "name": "Demo"})
    try:
        login = {"email": "demo@example.test", "password": "synthetic demo pass"}

        def cookie(headers, client=("127.0.0.1", 50000), origin=None, host="localhost"):
            with TestClient(make_app(cfg), base_url=f"http://{host}", client=client) as app:
                answer = app.post("/api/auth/login", json=login, headers={**headers, **({"origin": origin} if origin else {})})
                return answer.status_code, answer.headers.get("set-cookie", "")

        secure = {"x-forwarded-proto": "https", "x-forwarded-host": HOST}
        code, header = cookie(secure, origin=ORIGIN)
        assert code == 200 and "Secure" in header and "HttpOnly" in header and "SameSite=strict" in header and "Domain" not in header
        # The same claim from another machine, or for another host, or without HTTPS, is not believed.
        assert "Secure" not in cookie(secure, client=("10.1.2.3", 1))[1]
        assert "Secure" not in cookie({**secure, "x-forwarded-host": "evil.example.com"})[1]
        assert "Secure" not in cookie({"x-forwarded-proto": "http", "x-forwarded-host": HOST})[1]
        assert "Secure" not in cookie({})[1]
        # The demonstration origin is accepted by the backend, any other site's origin is not.
        assert cookie(secure, origin="https://evil.example.com")[0] == 403
        assert cookie({}, origin="http://localhost:5173")[0] == 200
        # The backend itself still refuses a forwarded Host, so exposing it by mistake serves nothing.
        assert cookie(secure, host=HOST)[0] == 400
    finally:
        assert name.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)
