import os
import re
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.config import Settings

from .support import endpoint


@pytest.fixture
def provider_server():
    with endpoint() as server:
        yield server


@pytest.fixture
def cfg(provider_server):
    name = "requirements_studio_test_" + uuid4().hex
    config = Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_server[0],
        # Workflow tests exercise the API directly; test_auth.py covers enforcement.
        auth_required=False,
    )
    try:
        yield config
    finally:
        assert (
            name.startswith("requirements_studio_test_")
            and len(name.removeprefix("requirements_studio_test_")) == 32
        )
        with MongoClient(config.mongodb_uri.get_secret_value()) as client:
            client.drop_database(name)


@pytest.fixture(scope="session", autouse=True)
def host_tools():
    if os.name == "nt":
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            path = winreg.QueryValueEx(key, "Path")[0]
        os.environ["PATH"] += os.pathsep + os.path.expandvars(path)


SCOPED = re.compile(r"^/api/(requirements|analyses)(?:/([^/]+))?")


def _owner(app, path, params):
    """Project of the record a legacy single-project test addresses."""
    store = getattr(app.state, "store", None)
    match = SCOPED.match(path)
    if store is None or not match:
        return None
    kind, ident = match.groups()
    with MongoClient(store.cfg.mongodb_uri.get_secret_value()) as client:
        db = client[store.cfg.mongodb_database]
        row = None
        if ident and kind == "requirements":
            row = db.requirements.find_one({"requirement_id": ident})
        elif ident:
            row = db.analysis_sessions.find_one({"session_id": ident})
        elif params.get("session_id"):
            row = db.analysis_sessions.find_one({"session_id": params["session_id"]})
        if not row or not row.get("project_id"):
            row = db.projects.find_one(sort=[("created_at", 1)])
        return (row or {}).get("project_id")


@pytest.fixture(autouse=True)
def implicit_project(request, monkeypatch):
    """Tests written before project scoping address one project; supply its id when omitted.

    Project isolation tests opt out with @pytest.mark.explicit_scope and always pass it.
    """
    if request.node.get_closest_marker("explicit_scope"):
        return
    original = TestClient.request

    def scoped(self, method, url, *args, **kwargs):
        parsed = urlsplit(str(url))
        params = dict(kwargs.get("params") or {})
        query = dict(parse_qsl(parsed.query))
        if SCOPED.match(parsed.path) and "project_id" not in params and "project_id" not in query:
            if not (method.upper() == "POST" and parsed.path == "/api/analyses"):
                project = _owner(self.app, parsed.path, {**query, **params})
                if project and kwargs.get("params"):
                    kwargs["params"] = {**params, "project_id": project}
                elif project:
                    joiner = "&" if parsed.query else "?"
                    url = str(url) + joiner + urlencode({"project_id": project})
        return original(self, method, url, *args, **kwargs)

    monkeypatch.setattr(TestClient, "request", scoped)
