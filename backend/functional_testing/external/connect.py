"""Can the testing server reach an authorized application, and if not, why?

One read of the start page, to an address that has been checked against the environment's rules and pinned, with no
redirect followed. The answer says what a person can do about it. A Dev Tunnel sign-in or warning page is reported,
never passed: nothing here signs in, clicks through or sends a credential.
"""

import re
from urllib.parse import urlsplit

import httpx

from . import safety

TUNNEL = re.compile(r"(^|\.)devtunnels\.ms$")
TUNNEL_PAGE = re.compile(r"(?i)dev ?tunnels?|tunnel.{0,40}(warning|sign.?in|access)|continue to .{0,40}tunnel")
GONE = re.compile(r"(?i)tunnel.{0,60}(not found|expired|deleted|does not exist)|(not found|expired).{0,40}tunnel")
SIGN_IN_HOSTS = ("login.microsoftonline.com", "github.com/login", "login.live.com", "accounts.google.com")


def is_tunnel(host):
    return bool(TUNNEL.search((host or "").lower()))


def classify(host, status, headers, text, origin):
    """(state, message) for one response. States: reachable, sign_in, tunnel_sign_in, tunnel_warning, tunnel_gone,
    backend_down, redirect_elsewhere, not_found, refused."""
    tunnel = is_tunnel(host)
    where = headers.get("location", "")
    if 300 <= status < 400 and where:
        target = urlsplit(where)
        if target.netloc and f"{target.scheme}://{target.netloc}".lower() != origin.lower():
            if tunnel and any(h in where for h in SIGN_IN_HOSTS):
                return "tunnel_sign_in", ("The Dev Tunnel asks for a sign-in. Set the tunnel's access to allow anonymous "
                                          "access for this test. The sign-in page is never bypassed, and a "
                                          "person-assisted sign-in is not available yet.")
            return "redirect_elsewhere", f"The application redirects to another site ({target.netloc}), which is not allowed."
    if tunnel and status in (401, 403, 200) and TUNNEL_PAGE.search(text[:6000] if text else ""):
        if re.search(r"(?i)sign.?in|log.?in|authenticate", text[:6000]):
            return "tunnel_sign_in", "The Dev Tunnel requires sign-in before it forwards anything. It is not bypassed, and a person-assisted sign-in is not available yet."
        return "tunnel_warning", ("The Dev Tunnel is showing its warning page. Ask the owner to open the tunnel to "
                                  "this test so it forwards without the warning page. It is not bypassed, and a "
                                  "person-assisted sign-in is not available yet.")
    if tunnel and status in (404, 410) and (GONE.search(text or "") or not (text or "").strip()):
        return "tunnel_gone", "The Dev Tunnel was not found. It may have expired or been stopped; ask the owner to restart it."
    if status in (401, 403):
        return "sign_in", ("The application asks for authentication. Configure sign-in for this environment, with a "
                           "credential reference, then validate again.")
    if status in (502, 503, 504):
        return "backend_down", (f"The address answers but the application behind it does not ({status}). "
                                "Check that the application and its backend are running.")
    if status == 404:
        return "not_found", "The start page was not found. Check the base address and start page."
    if status >= 500:
        return "backend_down", f"The application answered with a server error ({status})."
    if status >= 400:
        return "refused", f"The application refused the request ({status})."
    return "reachable", f"The application answered ({status})."


def check(row, policy, resolver, *, timeout=10, transport=None):
    """Read the start page of an environment. Never raises; the result says what happened."""
    base = row["base_url"]
    try:
        origin = safety.origin_of(base, policy)
        pins, _ = safety.pins_for(policy, resolver)
    except safety.Unsafe as exc:
        return {"state": "refused_by_policy", "ok": False, "message": str(exc)}
    parts = urlsplit(origin)
    host = parts.hostname
    port = parts.port or (443 if parts.scheme == "https" else 80)
    address = pins.get(host)
    target = f"{parts.scheme}://{address or host}:{port}{row.get('start_path') or '/'}"
    extensions = {"sni_hostname": host} if address and parts.scheme == "https" else {}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, transport=transport, verify=True) as client:
            answer = client.get(target, headers={"Host": parts.netloc, "Accept": "text/html",
                                                 "User-Agent": "RequirementsStudio-FunctionalTesting/1"},
                                extensions=extensions)
        text = answer.text[:8000] if "text" in answer.headers.get("content-type", "text") else ""
    except httpx.ConnectTimeout:
        return {"state": "timeout", "ok": False, "message": "The connection timed out. The address may be offline or blocked."}
    except httpx.ReadTimeout:
        return {"state": "timeout", "ok": False, "message": "The application did not answer in time."}
    except httpx.ConnectError:
        return {"state": "unreachable", "ok": False,
                "message": "Nothing is listening at that address from the testing server. If this is a Dev Tunnel or a "
                           "laptop, the testing server must be able to reach it."}
    except httpx.HTTPError as exc:
        kind = "TLS" if "ssl" in type(exc).__name__.lower() or "certificate" in str(exc).lower() else "network"
        return {"state": "network_error", "ok": False,
                "message": f"A {kind} error stopped the connection ({type(exc).__name__})."}
    state, message = classify(host, answer.status_code, dict(answer.headers), text, origin)
    return {"state": state, "ok": state == "reachable", "status": answer.status_code, "message": message,
            "tunnel": is_tunnel(host)}
