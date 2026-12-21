"""A stand-in for the Jira REST API (search by label, create issue). Nothing real is contacted; it records what it
was sent so a test can say exactly what a tracker would have received."""

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class MockJira:
    def __init__(self, user="bot@example.test", secret="tracker-token", project="QA"):
        self.user, self.secret, self.project = user, secret, project
        self.issues, self.calls, self.fail_next = [], [], 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def authorized(self):
                header = self.headers.get("Authorization", "")
                want = base64.b64encode(f"{owner.user}:{owner.secret}".encode()).decode()
                return header == "Basic " + want

            def handle_any(self, method):
                owner.calls.append((method, self.path))
                if not self.authorized():
                    return self.send(401, {"errorMessages": ["no"]})
                if owner.fail_next:
                    owner.fail_next -= 1
                    return self.send(503, {"errorMessages": ["busy"]})
                url = urlparse(self.path)
                if method == "GET" and url.path == "/rest/api/2/search":
                    jql = parse_qs(url.query).get("jql", [""])[0]
                    found = re.search(r'labels = "([^"]+)"', jql)
                    hits = [i for i in owner.issues if found and found.group(1) in i["fields"]["labels"]]
                    return self.send(200, {"issues": [{"key": i["key"]} for i in hits[:1]]})
                if method == "POST" and url.path == "/rest/api/2/issue":
                    length = int(self.headers.get("Content-Length", 0))
                    fields = json.loads(self.rfile.read(length))["fields"]
                    if fields["project"]["key"] != owner.project:
                        return self.send(400, {"errors": {"project": "unknown"}})
                    key = f"{owner.project}-{len(owner.issues) + 1}"
                    owner.issues.append({"key": key, "fields": fields})
                    return self.send(201, {"key": key})
                return self.send(404, {})

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
