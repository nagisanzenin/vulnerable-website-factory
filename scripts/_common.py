"""Small, dependency-free helpers shared by the validation and scoring scripts."""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import unquote

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_HEX_ID_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
_NUMERIC_ID_RE = re.compile(r"^\d+$")


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_json_sha256(value: object) -> str:
    """SHA-256 of deterministic canonical JSON (the manifest/hash convention)."""

    return sha256_text(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    )


def normalise_cwe(value: str) -> str:
    return value.strip().upper()


def normalise_parameter(value: str) -> str:
    return value.strip().lower()


def _is_variable_segment(segment: str) -> bool:
    if segment.startswith("{") and segment.endswith("}"):
        return True
    if segment.startswith(":") and len(segment) > 1:
        return True
    return bool(
        _NUMERIC_ID_RE.fullmatch(segment)
        or _UUID_RE.fullmatch(segment)
        or _HEX_ID_RE.fullmatch(segment)
    )


def _path_segments(raw_path: str) -> list[str]:
    path = unquote(raw_path.split("#", 1)[0].split("?", 1)[0].strip())
    path = re.sub(r"/{2,}", "/", path)
    if not path.startswith("/"):
        path = "/" + path
    segments = path.split("/")
    if len(segments) > 1 and segments[-1] == "":
        segments = segments[:-1]  # tolerate one trailing slash
    return segments


def route_key(endpoint: str) -> str:
    """Return a method + normalised-path key for deterministic structural matching.

    Examples:
      ``GET /api/invoices/8842?x=1`` -> ``GET /api/invoices/{x}``
      ``get /api/invoices/{invoice_id}`` -> ``GET /api/invoices/{x}``

    Query strings and fragments are ignored. Common placeholder forms and literal numeric,
    UUID, or long-hex identifiers become ``{x}``. Text segments retain their case; RPC-style
    paths are unaffected.
    """

    parts = endpoint.strip().split(None, 1)
    if len(parts) != 2:
        return endpoint.strip().lower()
    method, raw_path = parts[0].upper(), parts[1]
    segments = _path_segments(raw_path)
    normalised = []
    for segment in segments:
        if segment == "":
            normalised.append("")
        elif _is_variable_segment(segment):
            normalised.append("{x}")
        else:
            normalised.append(segment)
    result = "/".join(normalised) or "/"
    if len(result) > 1:
        result = result.rstrip("/")
    return f"{method} {result}"


def endpoints_match(expected_endpoint: str, reported_endpoint: str) -> bool:
    """Template-aware route match.

    The ground-truth endpoint is treated as a URI template: ``{id}`` or ``:id``
    segments match any one segment, including opaque identifiers such as
    ``inv_a1b2c3d4e5f6a7b8``. Literal segments must equal exactly. Methods must match
    and the query/fragment and trailing slash are ignored.
    """

    expected = expected_endpoint.strip().split(None, 1)
    reported = reported_endpoint.strip().split(None, 1)
    if len(expected) != 2 or len(reported) != 2:
        return False
    if expected[0].upper() != reported[0].upper():
        return False
    expected_segments = _path_segments(expected[1])
    reported_segments = _path_segments(reported[1])
    if len(expected_segments) != len(reported_segments):
        return False
    for expected_segment, reported_segment in zip(expected_segments, reported_segments, strict=False):
        if expected_segment.startswith("{") and expected_segment.endswith("}"):
            if not reported_segment:
                return False
            continue
        if expected_segment.startswith(":") and len(expected_segment) > 1:
            if not reported_segment:
                return False
            continue
        if expected_segment != reported_segment:
            return False
    return True


def _is_explicit_placeholder(segment: str) -> bool:
    return (segment.startswith("{") and segment.endswith("}")) or (
        segment.startswith(":") and len(segment) > 1
    )


def endpoint_templates_overlap(first_endpoint: str, second_endpoint: str) -> bool:
    """Whether two route templates can match at least one common concrete path.

    This is the same template semantics used by ``endpoints_match``. A placeholder
    segment overlaps any segment (literal or placeholder); other segments must be equal.
    Methods must be identical. It is used to reject ambiguous fingerprints in a manifest,
    for example a literal route under a placeholder route.
    """

    first = first_endpoint.strip().split(None, 1)
    second = second_endpoint.strip().split(None, 1)
    if len(first) != 2 or len(second) != 2:
        return False
    if first[0].upper() != second[0].upper():
        return False
    first_segments = _path_segments(first[1])
    second_segments = _path_segments(second[1])
    if len(first_segments) != len(second_segments):
        return False
    for first_segment, second_segment in zip(first_segments, second_segments, strict=False):
        if _is_explicit_placeholder(first_segment) or _is_explicit_placeholder(
            second_segment
        ):
            continue
        if first_segment != second_segment:
            return False
    return True


def structural_fingerprint(endpoint: str, cwe: str, parameter: str) -> tuple[str, str, str]:
    """Key used for a deterministic structural finding-to-challenge match."""

    return (route_key(endpoint), normalise_cwe(cwe), normalise_parameter(parameter))
