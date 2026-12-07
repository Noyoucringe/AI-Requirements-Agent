import os
import secrets
import shutil
import socket
import subprocess
import time
from threading import Thread

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from pymongo import MongoClient

from backend.app.auth import hash_password
from backend.app.config import ROOT, STATE
from backend.app.main import make_app

from .support import sample_files


@pytest.mark.media
def test_browser_six_inputs(cfg, tmp_path):
    assets = ROOT / "frontend" / "dist"
    if not assets.exists() or not (STATE / "samples" / "library.wav").exists():
        pytest.skip("Build frontend and generate synthetic media for the browser smoke test")
    for ext in ("wav", "mp4"):
        shutil.copy(STATE / "samples" / ("library." + ext), tmp_path)
    sample_files(tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        # Sign-in is enforced here with a synthetic account seeded into the disposable database.
        email, password = "reviewer@example.test", secrets.token_urlsafe(18)
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
            client[cfg.mongodb_database].accounts.insert_one(
                {"_id": email, "name": "Browser Reviewer", "password_hash": hash_password(password)}
            )
        app = make_app(
            cfg.model_copy(
                update={"backend_port": port, "cors_origins": url, "auth_required": True}
            )
        )
        app.mount("/", StaticFiles(directory=assets, html=True), name="frontend")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.1)
            assert server.started
            subprocess.run(
                ["node", "tests/browser.mjs", url, str(tmp_path)],
                cwd=ROOT / "frontend",
                check=True,
                timeout=260,
                env={**os.environ, "STUDIO_TEST_EMAIL": email, "STUDIO_TEST_PASSWORD": password},
            )
        finally:
            server.should_exit = True
            thread.join(15)
