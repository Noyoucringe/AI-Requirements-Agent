import os
from uuid import uuid4

import pytest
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
