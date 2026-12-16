"""Where a scenario may run.

A request names a registered environment; it never describes one. There is deliberately no shared,
staging or production entry, so no instruction, model answer or request can aim a run at live data.
"""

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
