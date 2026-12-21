"""Starting a testing session on an authorized environment, and keeping only safe evidence from it."""

import asyncio
import logging
import shutil

from ..redaction import Redactor
from . import safety
from .browser import ExternalBrowser
from .config import policy_of, usable

log = logging.getLogger("requirements_studio.functional_testing")
FIELDS = {"_id": 0, "requirement_id": 1, "title": 1, "version": 1, "status": 1, "template.criteria": 1,
          "template.functional": 1, "template.workflow": 1, "template.business.constraints": 1,
          "acceptance_criteria": 1}


async def load(service, session):
    """(environment, "") when the session may still use it, else (None, why not). Checked again when the
    session starts: an authorization or a permission can be withdrawn while it waits."""
    reference = session["environment"]
    row = await asyncio.to_thread(service.environments.get, reference["environment_id"], session["organization_id"])
    if row is None:
        return None, "The testing environment no longer exists."
    if not await service.authorized(session, "requirements.read"):
        return None, "Access to the project's requirements was withdrawn."
    if reason := usable(row):
        return None, reason
    if row["authorization"]["fingerprint"] != reference["fingerprint"]:
        return None, "The environment's settings changed after this session was requested."
    return row, ""


async def attach(service, row, run, folder, cancel, deadline):
    """The browser for one environment. Raises safety.Unsafe, with a message safe to show, when its names no
    longer resolve to addresses a run may use or its credential is not configured on the server."""
    cfg, policy = service.cfg, policy_of(row, service.cfg)
    pins, addresses = await asyncio.to_thread(safety.pins_for, policy)
    credentials = None
    if row["auth"]["method"] != "none":
        credentials = await asyncio.to_thread(safety.credentials, row["auth"]["credential_ref"])
    redactor = Redactor(*(credentials or ()))
    requirements = await service.app_store.db.requirements.find(
        {"organization_id": row["organization_id"], "project_id": row["project_id"], "status": "approved"}, FIELDS,
    ).limit(100).to_list(100)
    if row["evidence"]["video"]:
        (folder / "video").mkdir(parents=True, exist_ok=True)
    browser = await asyncio.to_thread(
        ExternalBrowser, row, requirements, service.runs, run, folder, redactor, cancel, deadline,
        cfg.functional_tests_slow_mo_ms, policy=policy, pins=pins, addresses=addresses,
        credentials=credentials, embedder=service.embedder)
    browser.grace = 25  # a recording and a trace are written when the browser closes
    return browser, redactor


def finalize(folder, redactor, cfg):
    """Make the recordings safe to keep. A trace is rewritten without secrets or discarded; a video that cannot
    be checked is kept only if it is within the size limit. Returns (names kept, notes for the report)."""
    kept, notes = [], []
    raw = folder / "trace-raw.zip"
    if raw.is_file():
        try:
            redactor.trace(raw, folder / "trace.zip")
            kept.append("trace.zip")
        except Exception as exc:
            (folder / "trace.zip").unlink(missing_ok=True)
            notes.append("The trace could not be made safe to keep and was discarded.")
            log.warning("trace discarded: %s", type(exc).__name__)
        raw.unlink(missing_ok=True)
    videos = sorted((folder / "video").glob("*.webm"), key=lambda p: p.stat().st_size, reverse=True)
    if videos:
        limit = cfg.functional_tests_video_max_mb * 1024 * 1024
        if videos[0].stat().st_size <= limit:
            shutil.move(videos[0], folder / "session-video.webm")
            kept.append("session-video.webm")
        else:
            notes.append(f"The recording was larger than {cfg.functional_tests_video_max_mb} MB and was discarded.")
    shutil.rmtree(folder / "video", ignore_errors=True)
    return kept, notes
