"""Where a scenario may run.

A request names a registered environment; it never describes one. There is deliberately no shared,
staging or production entry, so no instruction, model answer or request can aim a run at live data.
"""

import ctypes
import os
import sys
from dataclasses import dataclass

from .environment import EnvironmentFailed, require_loopback

ISOLATED = "isolated"


@dataclass(frozen=True)
class Environment:
    environment_id: str
    title: str
    description: str


ENVIRONMENTS = {
    ISOLATED: Environment(
        ISOLATED,
        "Isolated test copy on this server",
        "A throwaway copy of the application with its own database and synthetic people, on a loopback "
        "address, removed after the run. No project record or live data is read or changed.",
    ),
}


def unavailable(environment_id, mongodb_uri):
    """Why nothing can run there on this server, or an empty string."""
    if environment_id not in ENVIRONMENTS:
        return "That test environment is not registered."
    try:
        require_loopback(mongodb_uri)
    except EnvironmentFailed as exc:
        return str(exc)
    return ""


# How a run can be watched. The first is the default.
MODES = {
    "live": ("Live preview", "The browser runs in the background and this page shows what it is doing."),
    "visible": ("Visible browser window", "A real browser window opens on the machine running this application."),
    "headless": ("Background", "No preview. The fastest."),
}


def no_desktop():
    """Why no browser window can be shown on this machine, or an empty string."""
    if sys.platform == "win32":
        session = ctypes.c_uint(0)
        found = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
        if found and session.value:
            return ""
    elif sys.platform == "darwin" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return ""
    return "The application is not running in an interactive desktop session, so no window can be shown."


def modes():
    return [
        {"mode": mode, "title": title, "description": text,
         "unavailable": no_desktop() if mode == "visible" else ""}
        for mode, (title, text) in MODES.items()
    ]


def describe(mongodb_uri):
    return [
        {
            "environment_id": item.environment_id,
            "title": item.title,
            "description": item.description,
            "unavailable": unavailable(item.environment_id, mongodb_uri),
        }
        for item in ENVIRONMENTS.values()
    ]
