"""The throwaway application a scenario runs against, and the rules that keep it throwaway.

The target runs in its own process with a sanitized environment (no provider keys, no Firebase
credentials, no .env), on a loopback port, against a database whose name only this module mints.
Teardown refuses to drop anything else.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4

from pymongo import MongoClient

from ..app.config import ROOT, STATE, Settings

TARGET_PATTERN = re.compile(r"^requirements_studio_ft_[0-9a-f]{32}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
START_TIMEOUT_SECONDS = 90
SECRET_NAMES = re.compile(r"(API_KEY|SECRET|TOKEN|PASSWORD|CREDENTIALS)", re.I)


class EnvironmentFailed(Exception):
    """The isolated application could not be provided; the scenario was not exercised."""


def target_name():
    return "requirements_studio_ft_" + uuid4().hex


def require_loopback(uri):
    """Tests create and drop databases, so the server must be on this machine."""
    parts = urlsplit(uri)
    hosts = [urlsplit("//" + h).hostname for h in parts.netloc.rsplit("@", 1)[-1].split(",")]
    if parts.scheme != "mongodb" or not hosts or any(h not in LOOPBACK_HOSTS for h in hosts):
        raise EnvironmentFailed("Functional tests run only against a MongoDB server on this machine.")


def child_environment(extra):
    """This process's environment without anything that could configure or authenticate the target."""
    settings_names = {name.upper() for name in Settings.model_fields}
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in settings_names and not SECRET_NAMES.search(key)
    }
    env.update(extra)
    return env


def drop_target(uri, name):
    """Remove one test database and its working files. Anything else is refused."""
    if not TARGET_PATTERN.fullmatch(name or ""):
        raise EnvironmentFailed("Refusing to drop a database that is not a functional test database.")
    require_loopback(uri)
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        client.drop_database(name)
    shutil.rmtree(STATE / "uploads" / name, ignore_errors=True)
    (STATE / (name + ".lock")).unlink(missing_ok=True)


def kill_tree(process):
    """Stop a child and everything it started (browsers, workers)."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()


def spawn(command, env, stderr):
    """A child in its own process group, so it can be stopped with everything under it."""
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(
        command, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
        text=True, encoding="utf-8", errors="replace", **options,
    )


def lines_of(stream):
    """Read a pipe on a thread so every wait on it can have a deadline."""
    queue = Queue()

    def pump():
        for line in stream:
            queue.put(line.rstrip("\n"))
        queue.put(None)

    Thread(target=pump, daemon=True).start()
    return queue


class Target:
    """``with Target(...) as target`` gives a running application; leaving removes it."""

    def __init__(self, mongodb_uri, database, password, log_path: Path, scenario_id, options=None, cancel=None):
        require_loopback(mongodb_uri)
        if not TARGET_PATTERN.fullmatch(database):
            raise EnvironmentFailed("Invalid test database name.")
        self.uri, self.database, self.password = mongodb_uri, database, password
        self.log_path, self.options, self.cancel = log_path, options or {}, cancel
        self.scenario_id = scenario_id
        self.process = self.log = self._client = None
        self.info, self.final = {}, {}

    def client_database(self):
        """The test database, for checking outcomes. Closed again with the environment."""
        if self._client is None:
            self._client = MongoClient(self.uri, tz_aware=True, serverSelectionTimeoutMS=5000)
        return self._client[self.database]

    def __enter__(self):
        if not (ROOT / "frontend" / "dist" / "index.html").is_file():
            raise EnvironmentFailed("The web client is not built. Run `npm run build` in frontend/.")
        self.log = open(self.log_path, "w", encoding="utf-8")
        env = child_environment(
            {
                "FT_MONGODB_URI": self.uri,
                "FT_DATABASE": self.database,
                "FT_PASSWORD": self.password,
                "FT_SCENARIO": self.scenario_id,
                "FT_OPTIONS": json.dumps(self.options),
                "PYTHONUNBUFFERED": "1",
            }
        )
        try:
            self.process = spawn([sys.executable, "-m", "backend.functional_testing.target"], env, self.log)
            self.output = lines_of(self.process.stdout)
            self.info = self._message("READY", START_TIMEOUT_SECONDS, self.cancel)
        except BaseException:
            self.close()
            raise
        return self

    def _message(self, prefix, timeout, cancel=None):
        """The child's next ``prefix`` report. Raises InterruptedError when ``cancel`` is set meanwhile."""
        deadline = time.monotonic() + timeout
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EnvironmentFailed("The test application did not start in time.")
            try:
                line = self.output.get(timeout=min(remaining, 0.5))
            except Empty:
                continue
            if line is None:
                raise EnvironmentFailed(f"The test application stopped during start-up; see {self.log_path.name}.")
            if line.startswith(prefix + " "):
                return json.loads(line[len(prefix) + 1 :])

    def stop(self):
        """Ask the application to stop and collect what it reports; the database is still there."""
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.close()
                self.final = self._message("DONE", 30)
                self.process.wait(30)
            except (OSError, EnvironmentFailed, subprocess.TimeoutExpired):
                pass
            kill_tree(self.process)
        return self.final

    def close(self):
        try:
            if self.process:
                self.stop()
        finally:
            for handle in (self._client, self.log):
                if handle:
                    handle.close()
            drop_target(self.uri, self.database)

    def __exit__(self, *exc):
        self.close()
