"""Where a run against an authorized test application may go, and what it may use.

A testing environment is a place an administrator named and authorized: its web origin, the other origins it
may load, the changes it may make and the account it signs in with. This module decides, before a browser starts
and again for every destination it meets, whether an address belongs to that authorization.

Nothing here trusts a name. A host is resolved, every address it resolves to is classified, and the browser is
given those addresses to use, so a host that later resolves elsewhere (rebinding) is not followed. Credentials
are named, never stored: a reference such as ``FOURGOLF_STAGING`` is read from the server's environment or its
private ``.env`` and goes to the browser process only.
"""

import ipaddress
import os
import re
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ...app.config import ROOT

# Production is not an environment type. A staging, test or sandbox copy is the only thing that is authorized.
TYPES = ("local", "development", "test", "staging", "sandbox")
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
ENVIRONMENT_LABELS = frozenset({
    "staging", "stage", "stg", "test", "testing", "qa", "uat", "dev", "development", "sandbox", "demo", "preview",
    "local", "int", "integration", "pre", "preprod",
})
PRODUCTION_LABELS = frozenset({"prod", "production", "live"})
HOST = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
REFERENCE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,39}$")
PREFIX = "FUNCTIONAL_TESTS_CRED_"
SUFFIXES = (".internal", ".local", ".localdomain", ".lan", ".intranet", ".corp", ".home")
WRITES = ("POST", "PUT", "PATCH", "DELETE")
PATH = re.compile(r"^[A-Za-z0-9_./~%{}\[\]()*+?\\^$|:-]{1,200}$")


class Unsafe(ValueError):
    """The address, setting or credential is not one a run may use. The message is safe to show."""


@dataclass(frozen=True)
class Policy:
    """What one authorized environment allows. Built from its stored configuration and the server's own ports."""

    origins: frozenset = field(default_factory=frozenset)
    allow_private: bool = False
    allow_loopback: bool = False
    studio_ports: frozenset = field(default_factory=frozenset)  # this application's own services

    def allows(self, url):
        try:
            return origin_of(url, self) in self.origins
        except Unsafe:
            return False


def classify(address):
    """public, loopback, private, link_local (cloud metadata lives here) or reserved."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link_local"
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return "reserved"
    shared = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT: not the public internet
    return "private" if ip.is_private or (ip.version == 4 and ip in shared) else "public"


def is_loopback_host(host):
    return host.lower().strip("[]") in LOOPBACK


def suspected_production(host):
    """A host that carries no mark of being a test copy, or carries a mark of being the real one."""
    if is_loopback_host(host):
        return False
    labels = {label for label in re.split(r"[.-]", host.lower()) if label}
    if labels & PRODUCTION_LABELS:
        return True
    return not labels & ENVIRONMENT_LABELS


def origin_of(url, policy):
    """The normalized origin (scheme, host and port) of a URL, or Unsafe.

    https is required, except for a loopback address of a local environment. Credentials in the URL, a fragment,
    a literal address (other than loopback) and names of internal-only zones are refused.
    """
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise Unsafe("The address is not valid.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise Unsafe("The address is not valid.") from None
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        raise Unsafe("Use an https address.")
    if parts.username is not None or parts.password is not None:
        raise Unsafe("An address never carries credentials.")
    if parts.fragment or "\\" in url or "%2e%2e" in url.lower() or "%00" in url:
        raise Unsafe("The address is not valid.")
    if is_loopback_host(host):
        if not policy.allow_loopback:
            raise Unsafe("A loopback address is allowed only for a local environment.")
        if (port or 0) in policy.studio_ports:
            raise Unsafe("That port belongs to this application, not to a test application.")
    else:
        if scheme != "https":
            raise Unsafe("Use an https address.")
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        else:
            raise Unsafe("Use a host name, not an address.")
        try:
            host = host if host.isascii() else host.encode("idna").decode("ascii")
        except UnicodeError:
            raise Unsafe("The host name is not valid.") from None
        if not HOST.match(host):
            raise Unsafe("The host name is not valid.")
        if host.endswith(SUFFIXES) and not policy.allow_private:
            raise Unsafe("An internal-only name is allowed only for an environment marked as private.")
    default = 443 if scheme == "https" else 80
    port = port or default
    if not 1 <= port <= 65535:
        raise Unsafe("The port is not valid.")
    shown = f"[{host.strip('[]')}]" if ":" in host else host
    return f"{scheme}://{shown}" + ("" if port == default else f":{port}")


def resolve(host, port, resolver=socket.getaddrinfo):
    """Every address a host name resolves to."""
    host = host.strip("[]")
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        found = {row[4][0] for row in resolver(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise Unsafe(f"{host} does not resolve.") from None
    if not found:
        raise Unsafe(f"{host} does not resolve.")
    return sorted(found)


def validate_addresses(host, addresses, policy):
    """Every address must be one the environment may reach. A mix of public and internal answers is refused."""
    for address in addresses:
        kind = classify(address)
        if kind == "public":
            continue
        if kind == "loopback" and policy.allow_loopback and is_loopback_host(host):
            continue
        if kind == "private" and policy.allow_private:
            continue
        raise Unsafe(f"{host} resolves to a {kind.replace('_', '-')} address, which a run may not use.")
    return list(addresses)


def pins_for(policy, resolver=socket.getaddrinfo):
    """({host: one address to use}, [every allowed address]) for the environment's origins. Raises Unsafe."""
    pins, allowed = {}, set()
    for origin in sorted(policy.origins):
        parts = urlsplit(origin)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
        found = validate_addresses(host, resolve(host, port, resolver), policy)
        allowed.update(found)
        if not is_loopback_host(host):
            pins[host] = found[0]
    return pins, sorted(allowed)


def production_guard(host, confirmed):
    """A host with no sign of being a test copy needs the administrator to say it is one."""
    if suspected_production(host) and not confirmed:
        raise Unsafe(f"{host} does not look like a test environment. Confirm that it is not production, or use a "
                     "staging, test or sandbox address.")


def path_rule(rule):
    """A permitted change: a method and a path expression that matches whole paths."""
    method, path = str(rule.get("method", "")).upper(), str(rule.get("path", ""))
    if method not in WRITES or not PATH.match(path) or not path.startswith("/"):
        raise Unsafe("A permitted change needs a method (POST, PUT, PATCH or DELETE) and a path starting with /.")
    try:
        re.compile(path)
    except re.error:
        raise Unsafe("A permitted change path is not a valid expression.") from None
    if path in ("/.*", "/.+", ".*", "/(.*)") or len(path) < 2:
        raise Unsafe("A permitted change must name the part of the application it covers, not all of it.")
    return {"method": method, "path": path}


def read_env_file(path):
    """The credential variables of a private ``.env`` file. Nothing else in it is read."""
    found = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return found
    for line in text.splitlines():
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith(PREFIX):
            found[key] = value.strip().strip("\"'")
    return found


def credentials(reference, environ=None, env_file=None):
    """(user, secret) held under a reference, read only from the server. Nothing says which part is missing."""
    if not reference or not REFERENCE.match(reference):
        raise Unsafe("The credential reference is not valid.")
    environ = os.environ if environ is None else environ
    held = {**read_env_file(env_file if env_file is not None else ROOT / ".env"),
            **{k: v for k, v in environ.items() if k.startswith(PREFIX)}}
    name = PREFIX + reference.upper()
    user, secret = held.get(name + "_USER", ""), held.get(name + "_SECRET", "")
    if not user or not secret:
        raise Unsafe("The credential reference has no account configured on the server.")
    return user, secret
