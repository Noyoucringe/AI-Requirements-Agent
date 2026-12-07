"""Synthetic OpenAI-compatible HTTP fixture, exclusively for automated tests."""

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from docx import Document
from openpyxl import Workbook

BASE = {
    "title": "Renew borrowed books",
    "category": "Functional",
    "description": "Members can renew books online.",
    "acceptance_criteria": [{"description": "Show the new due date.", "origin": "suggested"}],
    "clarification_notes": [],
}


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


@contextmanager
def endpoint():
    state = {"bad": 0, "requests": 0, "code": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            state["requests"] += 1
            messages = body["messages"]
            prompt = messages[0]["content"]
            data = json.loads(messages[1]["content"])
            if prompt.startswith("Extract atomic"):
                evidence = [
                    {"segment_id": s["segment_id"], "quote": s["text"]}
                    for s in data
                    if "renew" in s["text"].lower()
                ][:30]
                result = {
                    "session_title": "Library Management System",
                    "summary": "Members requested online library renewals.",
                    "requirements": [dict(BASE, evidence=evidence)],
                }
            elif prompt.startswith("Propose a revision"):
                result = dict(
                    BASE,
                    title="Online loan renewal",
                    description="Allow a library member to renew an active loan online.",
                )
            elif prompt.startswith("Identify duplicate"):
                result = {"groups": [], "clarification_notes": {}}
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
            self.send_response(state["code"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def context_for(client):
    projects = client.get("/api/catalog/projects").json()
    if projects:
        project = projects[0]["project_id"]
    else:
        project = client.post("/api/catalog/projects", json={"name": "Test Project"}).json()["project_id"]
    context = {"project_id": project}
    for kind, key in [("features", "feature_id"), ("releases", "release_id")]:
        rows = client.get("/api/catalog/" + kind, params={"project_id": project}).json()
        context[key] = (
            rows[0]
            if rows
            else client.post("/api/catalog/" + kind, json={"name": kind, "project_id": project}).json()
        )[key]
    return context
