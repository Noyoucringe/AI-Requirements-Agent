"""The single web entry for a forwarded demonstration.

It serves the production build of the React client and proxies ``/api`` to the private backend,
so the browser talks to one origin and the backend never has to be reachable from anywhere but
this machine. It listens on loopback only. Forward this port and nothing else.

What it refuses, deliberately:
  * any Host other than loopback and, in demonstration mode, the one configured public host;
  * any Origin other than the same two;
  * any path that leaves the build folder, any hidden file, and everything outside it;
  * any upstream other than the one fixed backend address.
"""

from __future__ import annotations

import logging
import re
from http.cookiejar import CookiePolicy
from pathlib import Path
from urllib.parse import quote, unquote

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .app.config import ROOT, Settings, settings

log = logging.getLogger("requirements_studio.gateway")

HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "proxy-connection",
}
# Never forwarded from the browser: the gateway states these itself.
DROP_REQUEST = HOP | {"host", "forwarded", "x-real-ip", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-port"}
SAFE_PATH = re.compile(r"^[A-Za-z0-9._~!$&'()*+,;=:@%/\-]*$")
SECURITY = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


class NoCookies(CookiePolicy):
    """The proxy holds no cookies of its own.

    httpx keeps a cookie jar by default. Behind a gateway that would store one visitor's session
    cookie and send it with every later request, signing strangers in as that visitor. Cookies
    travel only in the browser's own headers, in both directions."""

    netscape = True
    rfc2965 = hide_cookie2 = False

    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False

    def domain_return_ok(self, domain, request):
        return False

    def path_return_ok(self, path, request):
        return False


def hostname(value: str) -> str:
    """The host without its port, lower case. IPv6 literals keep their brackets."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.split(":")[0]


def make_gateway(cfg: Settings | None = None, dist: Path | None = None, upstream: str | None = None, client: httpx.AsyncClient | None = None):
    cfg = cfg or settings()
    dist = (dist or ROOT / "frontend" / "dist").resolve()
    upstream = (upstream or f"http://127.0.0.1:{cfg.backend_port}").rstrip("/")
    # The proxy may only ever talk to this machine.
    if hostname(upstream.split("//", 1)[-1]) not in {"127.0.0.1", "localhost", "[::1]"}:
        raise ValueError("The gateway proxies only to a loopback backend.")
    public = cfg.demo_host
    hosts = {"localhost", "127.0.0.1", "[::1]"} | ({public} if public else set())
    origins = {f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in {cfg.gateway_port, 5173}}
    if cfg.demo_origin:
        origins.add(cfg.demo_origin)
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=1800, write=1800, pool=5), follow_redirects=False)
    # Applies to an injected client as well, so no caller can reintroduce a shared jar.
    http.cookies.jar.set_policy(NoCookies())
    http.cookies.clear()

    def refuse(code: int, message: str):
        return JSONResponse({"detail": message}, status_code=code, headers=SECURITY)

    def check(request: Request):
        if hostname(request.headers.get("host", "")) not in hosts:
            return refuse(421, "This host is not served here.")
        origin = request.headers.get("origin")
        if origin is not None and origin.lower() not in origins:
            return refuse(403, "This origin is not allowed.")
        return None

    async def proxy(request: Request):
        bad = check(request)
        if bad:
            return bad
        tail = request.path_params.get("tail", "")
        # Path traversal and encoded separators never reach the backend.
        decoded = unquote(tail)
        if ".." in decoded.split("/") or "\\" in decoded or "\x00" in decoded or not SAFE_PATH.match(tail):
            return refuse(400, "That path is not valid.")
        url = f"{upstream}/api/{quote(decoded, safe='/:@!$&()*+,;=-._~')}"
        if request.url.query:
            url += "?" + request.url.query
        headers = [(k, v) for k, v in request.headers.items() if k.lower() not in DROP_REQUEST]
        headers.append(("host", upstream.split("//", 1)[-1]))
        if public and hostname(request.headers.get("host", "")) == public:
            headers += [("x-forwarded-proto", "https"), ("x-forwarded-host", public)]
        body = request.stream() if request.method not in {"GET", "HEAD", "OPTIONS"} else None
        try:
            outgoing = http.build_request(request.method, url, headers=headers, content=body)
            reply = await http.send(outgoing, stream=True)
        except httpx.HTTPError as error:
            log.warning("backend unreachable: %s", type(error).__name__)
            return refuse(502, "The service is not reachable.")
        # The gateway's own server adds Date and Server; the backend's copies are dropped.
        out = [(k, v) for k, v in reply.headers.multi_items() if k.lower() not in HOP | {"date", "server"}]
        response = StreamingResponse(reply.aiter_raw(), status_code=reply.status_code, background=None)
        response.raw_headers = [(k.lower().encode("latin1"), v.encode("latin1")) for k, v in out]
        for k, v in SECURITY.items():
            if k.lower().encode() not in dict(response.raw_headers):
                response.headers[k] = v

        async def close():
            await reply.aclose()

        response.background = BackgroundTask(close)
        return response

    def resolve(tail: str) -> Path | None:
        """A real file inside the build folder, or nothing."""
        decoded = unquote(tail)
        if "\x00" in decoded or "\\" in decoded or any(part.startswith(".") for part in decoded.split("/") if part):
            return None
        candidate = (dist / decoded).resolve()
        if candidate != dist and not candidate.is_relative_to(dist):
            return None
        return candidate if candidate.is_file() else None

    async def site(request: Request):
        bad = check(request)
        if bad:
            return bad
        tail = request.path_params.get("tail", "")
        if request.method not in {"GET", "HEAD"}:
            return refuse(405, "Method not allowed.")
        found = resolve(tail) if tail else None
        if found is None:
            # A file-like address that does not exist is a 404; an application route gets the page.
            if "." in tail.rsplit("/", 1)[-1] or tail.startswith(("assets/", "api/")):
                return refuse(404, "Not found.")
            found = dist / "index.html"
            if not found.is_file():
                return refuse(503, "The web client is not built. Run the demonstration start script.")
        cache = "no-cache" if found.name == "index.html" else "public, max-age=3600"
        return FileResponse(found, headers={**SECURITY, "Cache-Control": cache})

    async def health(request: Request):
        bad = check(request)
        if bad:
            return bad
        try:
            answer = await http.get(f"{upstream}/api/health", timeout=3)
            backend = answer.status_code == 200
        except httpx.HTTPError:
            backend = False
        return JSONResponse({"gateway": "ok", "backend": "ok" if backend else "unreachable", "client": (dist / "index.html").is_file()}, headers=SECURITY)

    methods = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]
    app = Starlette(
        routes=[
            Route("/gateway/health", health),
            Route("/api/{tail:path}", proxy, methods=methods),
            Route("/{tail:path}", site, methods=methods),
        ],
    )
    app.state.client = http
    return app


def main():
    cfg = settings()
    if cfg.demo_mode_enabled:
        log.warning("Demonstration mode: serving the forwarded host %s", cfg.demo_host)
    uvicorn.run(make_gateway(cfg), host="127.0.0.1", port=cfg.gateway_port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
