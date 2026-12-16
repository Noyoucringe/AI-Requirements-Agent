"""Keep credentials out of everything a run leaves behind.

A run's password is random and its database is thrown away, but evidence is read and passed around,
so it carries no password, session cookie or CSRF token. A Playwright trace records all three (typed
values, request headers, bodies and page snapshots), so it is rewritten before it is stored, and one
that cannot be rewritten is discarded rather than kept as it was.
"""

import json
import re
import zipfile

MASK = "[redacted]"
SECRET_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "proxy-authorization", "x-csrf-token"})
SECRET_KEYS = re.compile(
    r"(?i)^(password|passwd|secret|token|id_token|access_token|refresh_token|csrf|csrf_token"
    r"|authorization|cookie|set-cookie|x-csrf-token)$"
)
SHORTEST = 8  # a learned value shorter than this could be an ordinary word
PATTERNS = (
    (re.compile(r"(mongodb(?:\+srv)?://)[^/@\s]+@"), r"\1" + MASK + "@"),
    (re.compile(r"(qcoe_session=)(?!\[)[^;\s\"'\\,]+"), r"\1" + MASK),
    (re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}"), r"\1" + MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), MASK),  # a signed token
    (re.compile(r"\b(?:sk|gsk)[-_][A-Za-z0-9_-]{16,}"), MASK),  # a model provider's key
)


class Redactor:
    def __init__(self, *secrets):
        self.secrets = set()
        for value in secrets:
            self.learn(value)

    def learn(self, value):
        if isinstance(value, str) and len(value) >= SHORTEST and value != MASK:
            self.secrets.add(value)

    def text(self, value):
        for secret in sorted(self.secrets, key=len, reverse=True):
            value = value.replace(secret, MASK)
        for pattern, replacement in PATTERNS:
            value = pattern.sub(replacement, value)
        return value

    def data(self, value):
        """A copy of a JSON-like value with secrets removed from it."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, (list, tuple)):
            return [self.data(item) for item in value]
        if not isinstance(value, dict):
            return value
        header = str(value.get("name", "")).lower() in SECRET_HEADERS
        clean = {}
        for key, item in value.items():
            if isinstance(item, str) and item and (SECRET_KEYS.match(str(key)) or (header and key == "value")):
                clean[key] = MASK
            elif key == "cookies" and isinstance(item, list):
                clean[key] = [
                    dict(self.data(row), value=MASK) if isinstance(row, dict) and "value" in row else self.data(row)
                    for row in item
                ]
            else:
                clean[key] = self.data(item)
        return clean

    def file(self, path):
        if path.is_file():
            path.write_text(self.text(path.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")

    # Traces.

    def _learn_named(self, name, value):
        if name in ("cookie", "set-cookie"):
            for line in value.split("\n"):
                pairs = line.split(";") if name == "cookie" else line.split(";")[:1]
                for pair in pairs:
                    self.learn(pair.partition("=")[2].strip().strip('"'))
            return
        self.learn(value)
        if value.lower().startswith("bearer "):
            self.learn(value[7:])

    def _learn_from(self, record):
        if isinstance(record, list):
            for item in record:
                self._learn_from(item)
            return
        if not isinstance(record, dict):
            return
        name, value = str(record.get("name", "")).lower(), record.get("value")
        if name in SECRET_HEADERS and isinstance(value, str):
            self._learn_named(name, value)
        if isinstance(record.get("cookies"), list):
            for row in record["cookies"]:
                if isinstance(row, dict):
                    self.learn(row.get("value"))
        for key, item in record.items():
            if isinstance(item, str) and SECRET_KEYS.match(str(key)):
                self._learn_named(str(key).lower(), item)
            else:
                self._learn_from(item)

    @staticmethod
    def _parse(name, data):
        """(kind, records) for an archive entry that holds JSON, else (None, None)."""
        try:
            if name.endswith((".trace", ".network")):
                return "lines", [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
            return "document", json.loads(data.decode("utf-8"))
        except ValueError:
            return None, None

    def _clean(self, data, kind, records):
        if kind == "lines":
            return "\n".join(json.dumps(self.data(row), ensure_ascii=False) for row in records).encode("utf-8")
        if kind == "document":
            return json.dumps(self.data(records), ensure_ascii=False).encode("utf-8")
        try:
            return self.text(data.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:  # a picture or a font
            for secret in self.secrets:
                data = data.replace(secret.encode("utf-8"), MASK.encode())
            return data

    def trace(self, source, destination):
        """Write ``source`` again at ``destination`` without credentials."""
        with zipfile.ZipFile(source) as archive:
            entries = [(name, archive.read(name)) for name in archive.namelist()]
        parsed = []
        for name, data in entries:
            kind, records = self._parse(name, data)
            if name.endswith((".trace", ".network")) and kind is None:
                raise ValueError(f"Unreadable trace entry {name}.")  # it cannot be checked, so it is not kept
            parsed.append((name, data, kind, records))
        for _, _, kind, records in parsed:  # every secret is learned before any is replaced
            if kind:
                self._learn_from(records)
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data, kind, records in parsed:
                archive.writestr(name, self._clean(data, kind, records))
