"""A small Jira Cloud/Server REST client for publishing approved defects. It never contacts an address that has not
been configured, never logs a credential, and finds an issue it already made before making another.

Only the Jira REST API v2 paths used here are touched: search by label, create issue, read issue.
"""

import httpx

from .external import safety


class JiraError(Exception):
    """A failure that is safe to show: it never contains a credential or a response body."""


class Jira:
    def __init__(self, base_url, project_key, credentials, *, allow_loopback=False, timeout=15, transport=None):
        policy = safety.Policy(allow_private=False, allow_loopback=allow_loopback, studio_ports=())
        try:
            self.base = safety.origin_of(base_url, policy)
        except safety.Unsafe as exc:
            raise JiraError(f"The Jira address is not allowed: {exc}") from None
        if not project_key or not project_key.replace("_", "").isalnum():
            raise JiraError("The Jira project key is not valid.")
        self.project, self.auth = project_key, credentials
        self.http = httpx.Client(base_url=self.base, timeout=timeout, transport=transport, follow_redirects=False,
                                 auth=httpx.BasicAuth(*credentials), headers={"Accept": "application/json"})

    def close(self):
        self.http.close()

    def request(self, method, path, **kw):
        try:
            answer = self.http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise JiraError(f"Jira could not be reached ({type(exc).__name__}).") from None
        if answer.status_code in (401, 403):
            raise JiraError("Jira refused the configured account.")
        if answer.status_code == 429:
            raise JiraError("Jira is limiting requests. Try again later.")
        if answer.status_code >= 500:
            raise JiraError(f"Jira answered with an error ({answer.status_code}).")
        if answer.status_code >= 400:
            raise JiraError(f"Jira did not accept the request ({answer.status_code}).")
        try:
            return answer.json()
        except ValueError:
            raise JiraError("Jira answered with something that is not JSON.") from None

    def find(self, label):
        """The issue already carrying this label, or None."""
        found = self.request("GET", "/rest/api/2/search", params={
            "jql": f'project = "{self.project}" AND labels = "{label}"', "fields": "summary", "maxResults": 1})
        issues = found.get("issues") or []
        return {"key": issues[0]["key"], "url": f"{self.base}/browse/{issues[0]['key']}"} if issues else None

    def publish(self, issue, label):
        """(key, url, created): an existing issue for this label, or a new one."""
        if existing := self.find(label):
            return existing["key"], existing["url"], False
        made = self.request("POST", "/rest/api/2/issue", json={"fields": {
            "project": {"key": self.project}, "issuetype": {"name": "Bug"}, "summary": issue["summary"],
            "description": issue["description"], "labels": issue["labels"]}})
        key = made.get("key")
        if not key:
            raise JiraError("Jira did not return an issue key.")
        return key, f"{self.base}/browse/{key}", True
