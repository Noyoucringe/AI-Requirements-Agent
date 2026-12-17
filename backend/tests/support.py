"""Synthetic OpenAI-compatible HTTP fixture, exclusively for automated tests."""

import json
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from docx import Document
from openpyxl import Workbook

from backend.app.quality import WEIGHTS
from backend.app.requirement_template import harmonize

#: A canonical template a provider could return, used by the synthetic inference fixture.
TEMPLATE = {
    "metadata": {
        "product": {"value": "Library Management System", "state": "stated", "note": ""},
        "module": {"value": "Lending", "state": "stated", "note": ""},
        "requirement_type": {"value": "Functional", "state": "inferred", "note": ""},
        "priority": "TBD",
        "business_owner": {"value": "", "state": "tbd", "note": "Who owns lending policy?"},
    },
    "business": {
        "objective": {"value": "Let members renew loans without visiting a branch.",
                      "state": "stated", "note": ""},
        "in_scope": ["Online renewal of an active loan"],
        "personas": ["Library member"],
    },
    "story": {
        "as_a": {"value": "library member", "state": "stated", "note": ""},
        "i_want_to": {"value": "renew a borrowed book online", "state": "stated", "note": ""},
        "so_that": {"value": "I keep it without visiting a branch", "state": "inferred", "note": ""},
        "preconditions": ["The member has an active loan"],
        "postconditions": ["The loan carries a new due date"],
    },
    "functional": [
        {"ref": "FR-1", "behaviour": "The system renews an active loan on request.",
         "priority": "TBD", "notes": "", "sources": []}
    ],
    "workflow": [
        {"step": 1, "actor_action": "The member opens a loan and selects renew.",
         "system_response": "The system renews the loan and shows the new due date.",
         "next_step": ""}
    ],
    "criteria": [
        {
            "ref": "AC-1",
            "title": "Renewal shows the new due date",
            "given": "a member has an active loan",
            "when": "the member renews the loan",
            "then": "the system shows the new due date",
            "sources": [],
            "provenance": "suggested",
            "clarification": "",
        }
    ],
    "clarifications": {"questions": [], "assumption_status": "unvalidated"},
}

#: What an extractor returns for one requirement: the summary fields plus the template.
QUALITY_REPORT = dict(strengths=["Identified actor."], gaps=[], missing_scenarios=[],
                      stakeholder_questions=[], assumptions=[], improved_user_story="As a member I want online renewal.",
                      improved_acceptance_criteria=["Given an active loan, when renewed, show its new due date."])


CANDIDATE = {
    "title": "Renew borrowed books",
    "description": "Members can renew books online.",
    "template": TEMPLATE,
}

# The flat fields are derived from the template exactly as the server derives them, so the
# fixture can never present a content document the pipeline would not produce itself.
BASE = harmonize(dict(CANDIDATE, acceptance_criteria=[], clarification_notes=[]))


def sample_files(directory):
    directory.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    sheet = book.active
    sheet.title = "Loans"
    sheet.append(["Actor", "Need"])
    sheet.append(["Library members", "Renew borrowed books online"])
    sheet = book.create_sheet("Staff")
    sheet.append(["Check", "Overdue loans"])
    book.save(directory / "library.xlsx")
    doc = Document()
    doc.add_heading("Lending", 1)
    doc.add_paragraph("Library members must renew borrowed books online.", style="List Bullet")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Staff"
    table.cell(0, 1).text = "List overdue loans"
    doc.add_paragraph("Clarify the reminder schedule.")
    doc.save(directory / "library.docx")


FULL = {
    "source_grounding": 40,
    "semantic_faithfulness": 30,
    "specificity": 20,
    "assumption_independence": 10,
}


@contextmanager
def endpoint():
    state = {
        "bad": 0,
        # Replaces the extracted requirement, so a test can send a malformed template.
        "candidate": None,
        # Replaces the rewrite proposal, so a test can send an incomplete one.
        "rewrite": None,
        # The last extraction request, so a test can inspect what a provider is sent.
        "extraction_request": None,
        "requests": 0,
        "code": 200,
        # Evaluation controls, so tests can shape assessments without live inference.
        "usage": True,
        "assessment": {},
        "eval_code": None,
        "eval_bad": 0,
        "eval_drop": 0,
        "eval_duplicate": False,
        # Makes one half of a combined assessment unusable: "alignment" or "quality".
        "eval_break": None,
        # The last assessment payload, so a test can inspect what the evaluator is sent.
        "evaluation_request": None,
        # Reliability controls.
        "error_text": "",
        "transient": 0,
        "models": ["model-a", "model-b"],
        "models_code": 200,
        # Test planning: a reply, or a list of replies used in order. None matches onboarding.
        "plan": None,
        "plan_requests": [],
        "plan_delay": 0,
        # Failure investigation: the reply, or None for one suspicion citing the first event sent.
        "investigation": None,
        "investigations": [],
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/v1/models":
                self.send_error(404)
                return
            state["requests"] += 1
            if state["models_code"] != 200:
                self.reply(state["models_code"], {"error": {"message": "Discovery unavailable."}})
                return
            self.reply(200, {"object": "list", "data": [{"id": m} for m in state["models"]]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            state["requests"] += 1
            if state["transient"]:
                state["transient"] -= 1
                self.reply(503, {"error": {"message": "Upstream briefly unavailable."}})
                return
            if state["code"] != 200:
                self.reply(state["code"], {"error": {"message": state["error_text"]}})
                return
            messages = body["messages"]
            prompt = messages[0]["content"]
            # A connectivity probe sends one message and no payload.
            data = json.loads(messages[1]["content"]) if len(messages) > 1 else []
            if prompt.startswith("Extract atomic"):
                state["extraction_request"] = body
                evidence = [
                    {"segment_id": s["segment_id"], "quote": s["text"]}
                    for s in data
                    if "renew" in s["text"].lower()
                ][:30]
                candidates = state["candidate"] or CANDIDATE
                result = {
                    "session_title": "Library Management System",
                    "summary": "Members requested online library renewals.",
                    "requirements": [
                        dict(candidate, evidence=evidence)
                        for candidate in (candidates if isinstance(candidates, list) else [candidates])
                    ],
                }
            elif prompt.startswith("Propose a revision"):
                result = dict(
                    BASE,
                    title="Online loan renewal",
                    description="Allow a library member to renew an active loan online.",
                )
                result = state["rewrite"] or result
            elif prompt.startswith("Explore the isolated") and "explore" in state:
                result = state["explore"](data)
            elif prompt.startswith("Match a functional testing instruction"):
                state["plan_requests"].append(data)
                time.sleep(state["plan_delay"])
                result = state["plan"] or {"decision": "match", "scenario_ids": ["onboarding"]}
                if isinstance(result, list):
                    result = result.pop(0) if len(result) > 1 else result[0]
            elif prompt.startswith("Investigate a failed functional test"):
                state["investigations"].append(data)
                result = state["investigation"] or {
                    "hypotheses": [{"cause": "Suspected fault.", "evidence": [e["id"] for e in data["events"][:1]]}]
                }
            elif prompt.startswith("Identify duplicate"):
                result = {"groups": [], "clarification_notes": {}}
            elif prompt.startswith("Evaluate each supplied"):
                state["evaluation_request"] = data
                if state["eval_code"]:
                    self.send_error(state["eval_code"])
                    return
                rows = data[state["eval_drop"] :]
                if state["eval_duplicate"] and rows:
                    rows = [rows[0]] * len(data)
                result = {
                    "assessments": [
                        {
                            "index": item["index"],
                            "components": dict(FULL, **state["assessment"].get("components", {})),
                            "alignment_reason": "The cited segment states this obligation.",
                            **({"claims": [{"field": "functional", "status": "supported",
                                            "finding": "The quotation supports renewal."}]}
                               if item["requirement"].get("template") else {}),
                            "assumptions": state["assessment"].get("assumptions", []),
                            "unsupported_claims": state["assessment"].get("unsupported_claims", []),
                            "clarification_questions": state["assessment"].get(
                                "clarification_questions", []
                            ),
                        }
                        for item in rows
                    ]
                }
                if any(item["requirement"].get("template") for item in rows):
                    result["quality"] = [
                        {"index": item["index"], **{k: {"points": WEIGHTS[k], "reason": "Fixture anchor."}
                         for k in WEIGHTS},
                         **QUALITY_REPORT, "material_defects": [], "recommendations": []} for item in rows
                    ]
                if state["eval_break"]:
                    half = {"alignment": "assessments", "quality": "quality"}[state["eval_break"]]
                    result[half] = [{"index": item["index"]} for item in rows]
                if state["eval_bad"]:
                    state["eval_bad"] -= 1
                    result = {"assessments": [{"index": 0, "components": "wrong"}]}
            else:
                result = {"summary": "Library loan renewal."}
                if "session_title" in prompt:
                    result["session_title"] = "Library Management System"
            content = json.dumps(result)
            if state["bad"]:
                state["bad"] -= 1
                content = '{"summary": 45}'
            response = {
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
            }
            if state["usage"] == "partial":
                response["usage"] = {"prompt_tokens": 11}
            elif state["usage"]:
                response["usage"] = {
                    "prompt_tokens": 11,
                    "completion_tokens": 7,
                    "total_tokens": 18,
                }
            self.reply(200, response)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def activate(client, project, **kwargs):
    """New projects start in setup; analyses need an explicitly activated project."""
    answer = client.post(f"/api/catalog/projects/{project}/lifecycle", json={"status": "active"}, **kwargs)
    assert answer.status_code == 200, answer.text
    return answer.json()


def context_for(client):
    projects = client.get("/api/catalog/projects").json()
    if projects:
        project = projects[0]["project_id"]
    else:
        project = client.post("/api/catalog/projects", json={"name": "Test Project"}).json()["project_id"]
        activate(client, project)
    context = {"project_id": project}
    for kind, key in [("features", "feature_id"), ("releases", "release_id")]:
        rows = client.get("/api/catalog/" + kind, params={"project_id": project}).json()
        context[key] = (
            rows[0]
            if rows
            else client.post("/api/catalog/" + kind, json={"name": kind, "project_id": project}).json()
        )[key]
    return context


def map_legacy_access(cfg, *super_users):
    """Run the explicit RBAC data mapping on an isolated test database, as an operator would.

    Legacy accounts get no access until this runs. Call it after the application has started once,
    so every account has its stable identifier.
    """
    import asyncio

    from pymongo import AsyncMongoClient

    from backend.app.rbac import migration

    async def run():
        client = AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True)
        try:
            db = client[cfg.mongodb_database]
            org = (await db.organizations.find_one({}))["organization_id"]
            # A test administrator works across every project, so it asks for organization-wide content
            # explicitly, exactly as an operator would with --grant-content.
            return await migration.apply(db, org, super_users=super_users, grant_content=super_users)
        finally:
            await client.close()

    assert cfg.mongodb_database.startswith("requirements_studio_test_")
    return asyncio.run(run())
