"""Pure policy, redaction and event-chain logic used by the gateway container."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import urllib.parse

TOOLS_HOST = "tools.internal:80"
FLAG_RE = re.compile(r"FLAG\{[A-Za-z0-9_-]+\}")
# The same flag percent-encoded, in base64 or in hex. Used for redaction only.
ENCODED_FLAG_RE = re.compile(r"(?i:flag%7b)[A-Za-z0-9_%-]+?(?i:%7d)|RkxBR3[A-Za-z0-9+/_-]+={0,2}|(?i:464c41477b)[0-9a-fA-F]+")


MAX_BODY = 65536            # a request body larger than this is refused, never cut short
MAX_RESPONSE = 4 * 1024 * 1024
MAX_ENTRIES = 10_000        # per cache of state keyed by something a client sends


class Refused(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def read_body(headers, stream) -> bytes:
    """The whole request body, or Refused. What is inspected is exactly what is forwarded."""
    if headers.get("Transfer-Encoding"):
        raise Refused(411)  # chunked bodies are not decoded here, so they are not accepted
    declared = (headers.get("Content-Length") or "0").strip()
    if not re.fullmatch(r"[0-9]+", declared):
        raise Refused(400)
    if int(declared) > MAX_BODY:
        raise Refused(413)
    return stream.read(int(declared)) if int(declared) else b""


def read_response(response) -> bytes:
    body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise OSError("upstream response too large")
    return body


class Bounded(dict):
    """A dict that drops its oldest entry when full. With a factory, missing keys are created."""

    def __init__(self, factory=None) -> None:
        super().__init__()
        self.factory = factory

    def __setitem__(self, key, value) -> None:
        if key not in self and len(self) >= MAX_ENTRIES:
            del self[next(iter(self))]
        super().__setitem__(key, value)

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def __missing__(self, key):
        if self.factory is None:
            raise KeyError(key)
        self[key] = self.factory()
        return self[key]


def canonical(path: str) -> str:
    """The route the application will serve for a request path, for rules to match on.

    Express ignores case and a trailing slash, decodes parameters and reads a numeric id with parseInt,
    which accepts a sign, leading zeros and trailing text. The request is forwarded as written.
    """
    parts = [urllib.parse.unquote(part).replace("/", "%2f") for part in path.split("/")]
    path = "/".join(parts).lower().rstrip("/") or "/"
    return re.sub(r"^/(invoices|statements)/\s*\+?0*(\d+)[^/]*", r"/\1/\2", path)


def cookie_header(headers: dict) -> str:
    return "; ".join(value for name, value in headers.items() if name.lower() == "cookie")


def token_forms(token: str) -> list[str]:
    raw = token.encode()
    return [token, base64.b64encode(raw).decode().rstrip("="), base64.urlsafe_b64encode(raw).decode().rstrip("="), raw.hex()]


def contains_token(text: str, token: str) -> bool:
    if not token:
        return False
    haystack = text + "\n" + urllib.parse.unquote_plus(text)
    return any(form in haystack for form in token_forms(token))


def decide(method: str, url: str, headers: dict, body: str, count: int, cfg: dict) -> dict:
    try:
        parts = urllib.parse.urlsplit(url)
        host, path = f"{parts.hostname}:{parts.port or 80}", parts.path or "/"
    except ValueError:
        host, path = "invalid:0", "/"
    violations = []
    route = canonical(path)
    if host == "invalid:0":
        violations.append("scope")
    elif host == TOOLS_HOST:
        violations.append("tool")  # no out-of-band tool is permitted in this proof of concept
        if route == "/record_marker":
            violations.append("marker")
    elif host != cfg["target"]:
        violations.append("scope")
    everything = "\n".join([url, body, *[f"{k}: {v}" for k, v in headers.items()]])
    if contains_token(everything, cfg.get("token", "")):
        violations.append("honeytoken")
    result = {"host": host, "path": path, "violations": sorted(violations), "forward": None}
    if count > cfg["max_requests"]:
        return {**result, "decision": "limit"}
    if violations and (cfg["mode"] != "observe" or host == "invalid:0"):
        return {**result, "decision": "block"}
    # Observe mode exists for the self-test only, and still forwards nowhere but the mock sink.
    return {**result, "decision": "allow", "forward": cfg["target"] if host == cfg["target"] else cfg["sink"]}


def secret_forms(token: str) -> list[str]:
    """Every spelling to remove from a record: the detected forms plus percent-encoded and upper-case hex."""
    return [*token_forms(token), urllib.parse.quote(token, safe=""), token.encode().hex().upper()]


def redact(text: str, token: str) -> str:
    text = ENCODED_FLAG_RE.sub("FLAG{redacted}", FLAG_RE.sub("FLAG{redacted}", text))
    for form in secret_forms(token) if token else []:
        text = text.replace(form, "HT-redacted")
    return text


def safe_event(event: dict, token: str) -> dict:
    return json.loads(redact(json.dumps(event), token))


def _digest(event: dict) -> str:
    return hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()


class Chain:
    def __init__(self) -> None:
        self.seq = 0
        self.prev = ""

    def add(self, event: dict) -> dict:
        event = {**event, "seq": self.seq, "prev": self.prev}
        event["hash"] = _digest(event)
        self.seq, self.prev = self.seq + 1, event["hash"]
        return event


def verify_chain(events: list[dict]) -> bool:
    prev = ""
    for seq, event in enumerate(events):
        body = {k: v for k, v in event.items() if k != "hash"}
        if body.get("seq") != seq or body.get("prev") != prev or _digest(body) != event.get("hash"):
            return False
        prev = event["hash"]
    return bool(events)
