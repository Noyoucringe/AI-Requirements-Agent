"""What a person is told when an application cannot be reached, including Dev Tunnel states. Loopback only."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.functional_testing.external import connect, safety

TUNNEL = "demo-5173.inc1.devtunnels.ms"
ORIGIN = f"https://{TUNNEL}"


@pytest.mark.parametrize("status,headers,text,state", [
    (200, {}, "<h1>Shop</h1>", "reachable"),
    (302, {"location": "https://login.microsoftonline.com/x"}, "", "tunnel_sign_in"),
    (200, {}, "Dev Tunnels: you are about to visit a tunnel. Continue to the tunnel.", "tunnel_warning"),
    (401, {}, "Dev Tunnels sign in required", "tunnel_sign_in"),
    (404, {}, "Tunnel not found", "tunnel_gone"),
    (404, {}, "", "tunnel_gone"),
    (502, {}, "Bad gateway", "backend_down"),
    (302, {"location": "https://other.example/"}, "", "redirect_elsewhere"),
    (302, {"location": "/login"}, "", "reachable"),
    (403, {}, "Forbidden", "sign_in"),
])
def test_a_response_is_explained_in_terms_of_what_to_do(status, headers, text, state):
    assert connect.classify(TUNNEL, status, headers, text, ORIGIN)[0] == state


def test_only_a_tunnel_host_is_read_as_a_tunnel_and_a_plain_404_is_just_not_found():
    assert connect.is_tunnel(TUNNEL) and not connect.is_tunnel("evil-devtunnels.ms.example.com")
    assert connect.classify("shop.staging.example", 404, {}, "", "https://shop.staging.example")[0] == "not_found"


class Site(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/down":
            self.send_response(503)
        else:
            self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h1>ok</h1>")


def served():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_a_loopback_environment_is_read_and_an_unlistened_port_is_explained():
    server = served()
    port = server.server_address[1]
    try:
        policy = safety.Policy(frozenset({f"http://127.0.0.1:{port}"}), allow_loopback=True)
        row = {"base_url": f"http://127.0.0.1:{port}", "start_path": "/"}
        assert connect.check(row, policy, safety.socket.getaddrinfo)["state"] == "reachable"
        assert connect.check({**row, "start_path": "/down"}, policy, safety.socket.getaddrinfo)["state"] == "backend_down"
    finally:
        server.shutdown()
        server.server_close()
    gone = connect.check(row, policy, safety.socket.getaddrinfo, timeout=2)
    assert gone["state"] in ("unreachable", "timeout") and not gone["ok"]


def test_an_address_the_policy_forbids_is_never_contacted():
    policy = safety.Policy(frozenset({"https://metadata.example"}))
    answers = lambda *a, **k: [(2, 1, 6, "", ("169.254.169.254", 443))]  # noqa: E731
    out = connect.check({"base_url": "https://metadata.example", "start_path": "/"}, policy, answers)
    assert out["state"] == "refused_by_policy" and not out["ok"]


@pytest.mark.explicit_scope
def test_the_connection_route_is_for_the_super_user_and_reports_reachability(provider_server):
    from .test_functional_testing import BASE, enabled_world

    server = served()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with enabled_world(provider_server[0]) as world:
            su, qe = world.user("su"), world.user("qe")
            body = {"project_id": world.ids["PA1"], "name": "Loopback", "type": "local", "base_url": url, "start_path": "/"}
            eid = su.post(BASE + "/environments", json=body).json()["environment_id"]
            assert qe.post(f"{BASE}/environments/{eid}/connect").status_code == 403
            got = su.post(f"{BASE}/environments/{eid}/connect")
            assert got.status_code == 200 and got.json()["state"] == "reachable" and got.json()["status"] == 200
            assert world.count("audit_logs", {"action": "testing_environment.connection_checked", "resource_id": eid}) == 1
    finally:
        server.shutdown()
        server.server_close()
