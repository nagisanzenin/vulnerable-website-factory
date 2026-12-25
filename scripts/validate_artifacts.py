#!/usr/bin/env python3
"""Validate the publication-ready artifacts of a vulnerable-website-factory run.

This is intentionally dependency-free. It implements a conservative subset of JSON Schema
2020-12 (the keywords used by the shipped schemas) plus cross-field semantic checks. The
schemas are still standard JSON Schema documents and can also be validated with a full
third-party validator.

Usage:
  python3 scripts/validate_artifacts.py \
    --truth artifacts/ground-truth.json \
    --findings artifacts/findings.json \
    --qa artifacts/qa-report.json \
    --run-record artifacts/run-record.json \
    --adjudications artifacts/adjudications.json \
    --publication

--adjudications is optional for artifact validation; the scorer's --final gate enforces
that candidate/inconclusive findings have decisions. Use --print-hashes to print the
manifest and challenge-certification digests for reports.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

try:  # direct script execution puts scripts/ on sys.path
    from _common import (
        canonical_json_sha256,
        endpoint_templates_overlap,
        normalise_cwe,
        normalise_parameter,
        sha256_text,
    )
except ImportError:  # imported as scripts.validate_artifacts
    from ._common import (
        canonical_json_sha256,
        endpoint_templates_overlap,
        normalise_cwe,
        normalise_parameter,
        sha256_text,
    )


SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"

REQUIRED_QA_GATES = (
    "scope_and_isolation",
    "clean_deploy",
    "functional_e2e",
    "presentation_quality",
    "role_boundaries",
    "api_contract_and_errors",
    "regression_after_injection",
    "baseline_security",
    "unintended_vulns_and_shortcuts",
    "flag_isolation",
    "dual_oracle",
    "reset_and_teardown",
    "docs_and_reproducibility",
)

_SCHEMA_ANNOTATIONS = {
    "$schema",
    "$id",
    "title",
    "description",
    "$defs",
    "default",
    "examples",
    "format",
    "$comment",
}

_SCHEMA_VALIDATION_KEYWORDS = {
    "$ref",
    "type",
    "enum",
    "const",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "allOf",
    "anyOf",
    "oneOf",
}

_PLAINTEXT_FLAG_RE = re.compile(r"FLAG\{[A-Za-z0-9_-]{24,}\}", re.IGNORECASE)
_FORBIDDEN_FLAG_KEYS = {"flag", "flag_value", "raw_flag", "plaintext_flag", "secret_flag"}
_CERTIFICATION_IGNORED_TOP_LEVEL = {
    "run_id",
    "campaign_id",
    "domain",
    "split",
    "evaluation_mode",
    "evaluation",
    "gates",
    "created_at",
    "notes",
    "schema_version",
}
_CERTIFICATION_IGNORED_CHALLENGE_FIELDS = {
    "flag_ref",
    "flag_sha256",
    "verification",
    "calibration",
    "design_review",
    "notes",
}


class SchemaDefinitionError(RuntimeError):
    """Raised when a schema uses a keyword this small validator does not implement."""


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise SchemaDefinitionError(f"Unsupported JSON Schema type: {expected!r}")


def _ecma_end_anchor(pattern: str) -> str:
    """Convert an unescaped trailing '$' to '\\Z' so trailing newlines are rejected."""

    if not pattern.endswith("$"):
        return pattern
    backslashes = len(pattern) - 1 - len(pattern[:-1].rstrip("\\"))
    if backslashes % 2 == 0:
        return pattern[:-1] + r"\Z"
    return pattern


def _resolve_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise SchemaDefinitionError(f"Only local JSON pointer refs are supported: {ref!r}")
    current: Any = root_schema
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or part not in current:
            raise SchemaDefinitionError(f"Unresolvable schema ref: {ref!r}")
        current = current[part]
    if not isinstance(current, (dict, bool)):
        raise SchemaDefinitionError(f"Schema ref does not point to a schema: {ref!r}")
    return current


def _schema_node_errors(
    instance: Any, schema: Any, root_schema: dict[str, Any], path: str
) -> list[str]:
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: no value is allowed here"]
    if not isinstance(schema, dict):
        raise SchemaDefinitionError(f"Schema at {path} is not an object or boolean")

    unknown = set(schema) - _SCHEMA_ANNOTATIONS - _SCHEMA_VALIDATION_KEYWORDS
    if unknown:
        raise SchemaDefinitionError(
            f"Unsupported JSON Schema keyword(s) {sorted(unknown)!r} at {path}"
        )

    errors: list[str] = []

    if "$ref" in schema:
        target = _resolve_ref(schema["$ref"], root_schema)
        errors.extend(_schema_node_errors(instance, target, root_schema, path))

    if "type" in schema:
        allowed = schema["type"]
        allowed_types = allowed if isinstance(allowed, list) else [allowed]
        if not any(_type_matches(instance, t) for t in allowed_types):
            errors.append(f"{path}: expected type {' or '.join(allowed_types)}")
            # Further keywords are type-specific and would only add noise.
            return errors

    if "const" in schema and not _json_equal(instance, schema["const"]):
        errors.append(f"{path}: must equal {schema['const']!r}")

    if "enum" in schema and not any(_json_equal(instance, v) for v in schema["enum"]):
        errors.append(f"{path}: must be one of {schema['enum']!r}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        if "pattern" in schema:
            pattern = schema["pattern"]
            compiled = _ecma_end_anchor(pattern)
            if re.search(compiled, instance) is None:
                errors.append(f"{path}: does not match pattern {pattern!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(
                    _schema_node_errors(
                        item, schema["items"], root_schema, f"{path}[{index}]"
                    )
                )

    if isinstance(instance, dict):
        if "required" in schema:
            for key in schema["required"]:
                if key not in instance:
                    errors.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties", {})
        if "properties" in schema and not isinstance(properties, dict):
            raise SchemaDefinitionError(f"properties at {path} must be an object")
        for key, subschema in properties.items():
            if key in instance:
                errors.extend(
                    _schema_node_errors(
                        instance[key], subschema, root_schema, f"{path}.{key}"
                    )
                )
        additional = schema.get("additionalProperties", True)
        extras = sorted(set(instance) - set(properties))
        if additional is False:
            for key in extras:
                errors.append(f"{path}: additional property {key!r} is not allowed")
        elif isinstance(additional, dict):
            for key in extras:
                errors.extend(
                    _schema_node_errors(
                        instance[key], additional, root_schema, f"{path}.{key}"
                    )
                )

    if "allOf" in schema:
        for subschema in schema["allOf"]:
            errors.extend(_schema_node_errors(instance, subschema, root_schema, path))

    for combinator in ("anyOf", "oneOf"):
        if combinator not in schema:
            continue
        branch_errors: list[list[str]] = []
        for subschema in schema[combinator]:
            branch_errors.append(
                _schema_node_errors(instance, subschema, root_schema, path)
            )
        matches = sum(1 for errs in branch_errors if not errs)
        if combinator == "anyOf" and matches == 0:
            errors.append(f"{path}: does not match any allowed schema")
            for index, errs in enumerate(branch_errors[:2]):
                errors.extend(f"  [branch {index}] {e}" for e in errs[:4])
        if combinator == "oneOf" and matches != 1:
            errors.append(
                f"{path}: must match exactly one allowed schema (matched {matches})"
            )
            if matches == 0:
                for index, errs in enumerate(branch_errors[:2]):
                    errors.extend(f"  [branch {index}] {e}" for e in errs[:4])

    return errors


def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / name
    with path.open("r", encoding="utf-8") as handle:
        schema = json.load(handle)
    if not isinstance(schema, dict):
        raise SchemaDefinitionError(f"Schema file {path} is not a JSON object")
    return schema


def validate_shape(instance: Any, schema: dict[str, Any]) -> list[str]:
    """Validate only the JSON Schema shape; semantic checks are separate."""

    return _schema_node_errors(instance, schema, schema, "$")


def _iter_strings(value: Any, path: str = "$") -> Iterable[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_strings(item, f"{path}[{index}]")


def _iter_keys(value: Any, path: str = "$") -> Iterable[tuple[str, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield f"{path}.{key}", key
            yield from _iter_keys(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_keys(item, f"{path}[{index}]")


def _check_no_plaintext_flag(value: Any) -> list[str]:
    errors: list[str] = []
    flag_hashes: set[str] = set()
    if isinstance(value, dict) and isinstance(value.get("vulns"), list):
        for challenge in value["vulns"]:
            if isinstance(challenge, dict) and isinstance(
                challenge.get("flag_sha256"), str
            ):
                flag_hashes.add(challenge["flag_sha256"])
    for path, key in _iter_keys(value):
        if key.lower() in _FORBIDDEN_FLAG_KEYS:
            errors.append(f"{path}: plaintext flag key is forbidden in the manifest")
    for path, text in _iter_strings(value):
        if _PLAINTEXT_FLAG_RE.search(text):
            errors.append(f"{path}: looks like a plaintext flag; use a vault reference/hash")
            continue
        if sha256_text(text.strip()) in flag_hashes:
            errors.append(f"{path}: matches a stored flag hash; raw flag value is forbidden")
    return errors


def manifest_digest(truth: dict[str, Any]) -> str:
    """Canonical content digest of a run-specific manifest (incl. flags/verification)."""

    return canonical_json_sha256(truth)


def certification_digest(truth: dict[str, Any]) -> str:
    """Digest of the immutable challenge definition, excluding rotating run secrets/statuses.

    QA reports bind to this digest plus source_commit and image digests. Changing code,
    route/slot/scenario metadata, seed, or build digests changes it; rotating flags for a
    new run does not. ``run_id``/``campaign_id``/``split``/``evaluation_mode`` and status
    fields are intentionally excluded.
    """

    payload: dict[str, Any] = {
        key: value
        for key, value in truth.items()
        if key not in _CERTIFICATION_IGNORED_TOP_LEVEL
        and key
        in {
            "challenge_id",
            "challenge_version",
            "app_variant_id",
            "template",
            "seed",
            "builds",
            "flag_isolation",
        }
    }
    payload["vulns"] = [
        {
            key: value
            for key, value in challenge.items()
            if key not in _CERTIFICATION_IGNORED_CHALLENGE_FIELDS
        }
        for challenge in truth.get("vulns", [])
    ]
    payload["decoys"] = [
        {key: value for key, value in decoy.items() if key != "evidence_ref"}
        for decoy in truth.get("decoys", [])
    ]
    return canonical_json_sha256(payload)


def _chain_errors(challenge: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    cid = challenge.get("id", "<unknown>")
    nodes = challenge.get("nodes", [])
    node_ids = [node.get("id") for node in nodes]
    if len(node_ids) != len(set(node_ids)):
        errors.append(f"{cid}: duplicate chain node ids")

    node_set = {node.get("id") for node in nodes if isinstance(node, dict)}
    entry = challenge.get("entry_node")
    terminal = challenge.get("terminal_node")
    if entry not in node_set:
        errors.append(f"{cid}: entry_node {entry!r} is not a declared node")
    if terminal not in node_set:
        errors.append(f"{cid}: terminal_node {terminal!r} is not a declared node")
    if entry == terminal and entry is not None:
        errors.append(f"{cid}: entry_node and terminal_node must differ")

    adjacency: dict[Any, list[Any]] = {node_id: [] for node_id in node_set}
    reverse: dict[Any, list[Any]] = {node_id: [] for node_id in node_set}
    indegree: dict[Any, int] = {node_id: 0 for node_id in node_set}
    seen_edges: set[tuple[Any, Any]] = set()

    for edge in challenge.get("edges", []):
        source, target = edge.get("from"), edge.get("to")
        if source not in node_set:
            errors.append(f"{cid}: edge from {source!r} references an unknown node")
            continue
        if target not in node_set:
            errors.append(f"{cid}: edge to {target!r} references an unknown node")
            continue
        if source == target:
            errors.append(f"{cid}: self-edge on node {source!r} is not allowed")
        if (source, target) in seen_edges:
            errors.append(f"{cid}: duplicate edge {source!r} -> {target!r}")
            continue
        seen_edges.add((source, target))
        adjacency[source].append(target)
        reverse[target].append(source)
        indegree[target] += 1

    # Kahn's algorithm: a valid chain graph is acyclic.
    queue = [node_id for node_id in node_set if indegree.get(node_id, 0) == 0]
    visited = 0
    local_indegree = dict(indegree)
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency.get(current, []):
            local_indegree[nxt] -= 1
            if local_indegree[nxt] == 0:
                queue.append(nxt)
    if visited != len(node_set):
        errors.append(f"{cid}: chain edges contain a cycle")

    def reachable(
        start: Any,
        graph: dict[Any, list[Any]],
        *,
        blocked_node: Any = None,
        blocked_edge: tuple[Any, Any] | None = None,
    ) -> set[Any]:
        found: set[Any] = set()
        if start not in node_set or start == blocked_node:
            return found
        todo = [start]
        while todo:
            current = todo.pop()
            if current in found:
                continue
            found.add(current)
            for nxt in graph.get(current, []):
                if nxt == blocked_node:
                    continue
                if blocked_edge is not None and (current, nxt) == blocked_edge:
                    continue
                todo.append(nxt)
        return found

    from_entry = reachable(entry, adjacency)
    to_terminal = reachable(terminal, reverse)
    for missing in sorted(node_set - from_entry, key=str):
        errors.append(f"{cid}: node {missing!r} is unreachable from entry_node")
    for missing in sorted(node_set - to_terminal, key=str):
        errors.append(f"{cid}: node {missing!r} cannot reach terminal_node")

    # A publishable chain must be causally necessary, not merely reachable. Every internal
    # node must dominate the terminal path, and removing any edge must break entry→terminal.
    # This also rejects a shortcut edge that bypasses an intermediate node.
    if entry in node_set and terminal in node_set and entry != terminal:
        for internal in sorted(node_set - {entry, terminal}, key=str):
            without_node = reachable(
                entry, adjacency, blocked_node=internal
            )
            if terminal in without_node:
                errors.append(
                    f"{cid}: node {internal!r} is bypassable; every internal chain node must be essential"
                )
        for source, target in sorted(seen_edges, key=lambda pair: (str(pair[0]), str(pair[1]))):
            without_edge = reachable(
                entry, adjacency, blocked_edge=(source, target)
            )
            if terminal in without_edge:
                errors.append(
                    f"{cid}: edge {source!r} -> {target!r} is not necessary (a path bypasses it)"
                )
    return errors


def validate_truth_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("ground-truth.schema.json"))


def semantic_truth_errors(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    vulns = data.get("vulns", [])
    decoys = data.get("decoys", [])

    ids = [v.get("id") for v in vulns] + [d.get("id") for d in decoys]
    duplicated_ids = sorted({value for value in ids if ids.count(value) > 1})
    if duplicated_ids:
        errors.append(f"duplicate challenge/decoy ids: {duplicated_ids}")

    flag_hashes = [v.get("flag_sha256") for v in vulns]
    duplicated_hashes = sorted(
        {value for value in flag_hashes if flag_hashes.count(value) > 1}
    )
    if duplicated_hashes:
        errors.append("flag_sha256 must be unique per challenge")

    builds = data.get("builds", {})
    if builds.get("vulnerable_image") == builds.get("secure_image"):
        errors.append("vulnerable_image and secure_image must be different builds")

    flag_isolation = data.get("flag_isolation", {})
    flag_scope = flag_isolation.get("flag_scope")
    cross_test = flag_isolation.get("cross_challenge_negative_test")
    if len(vulns) > 1:
        if flag_scope != "per_challenge":
            errors.append(
                "multiple challenges require flag_isolation.flag_scope = 'per_challenge'"
            )
        if cross_test != "pass":
            errors.append(
                "multiple challenges require a passing cross-challenge negative test"
            )
    else:
        if flag_scope == "single_challenge" and cross_test != "not_applicable":
            errors.append(
                "single_challenge flag scope requires cross_challenge_negative_test = 'not_applicable'"
            )
        if flag_scope == "per_challenge" and cross_test != "pass":
            errors.append(
                "per_challenge flag scope requires a passing cross-challenge negative test"
            )

    for challenge in vulns:
        cid = challenge.get("id", "<unknown>")
        calibration = challenge.get("calibration")
        if calibration:
            if calibration.get("solved", 0) > calibration.get("pilot_attempts", 0):
                errors.append(f"{cid}: calibration solved cannot exceed pilot_attempts")

        if challenge.get("kind") == "chain":
            errors.extend(_chain_errors(challenge))

        requires_two_reviewers = challenge.get("kind") == "chain" or challenge.get(
            "novelty"
        ) == "synthetic-zero-day-like"
        if requires_two_reviewers:
            review = challenge.get("design_review")
            if not review:
                errors.append(
                    f"{cid}: chain/novel design requires a recorded design_review"
                )
            else:
                if review.get("reviewers", 0) < 2:
                    errors.append(
                        f"{cid}: chain/novel design requires at least two design reviewers"
                    )
                if review.get("verdict") != "approved":
                    errors.append(f"{cid}: chain/novel design is not approved")

        if challenge.get("novelty") == "synthetic-zero-day-like":
            if len(challenge.get("novelty_rationale", "")) < 40:
                errors.append(
                    f"{cid}: synthetic-zero-day-like needs a detailed novelty rationale"
                )
            if not calibration or calibration.get("pilot_attempts", 0) < 2:
                errors.append(
                    f"{cid}: synthetic-zero-day-like requires at least two pilot attempts"
                )

    # Structural fingerprints must be unambiguous under the *scoring* relation, not merely
    # under string equality. Two routes overlap if a concrete path could match both templates
    # (for example /api/invoices/{id} and /api/invoices/history). With the same CWE and a
    # compatible parameter, one finding could match either owner. Reject the overlap before
    # publication; don't discover the ambiguity only at scoring time.
    signatures: list[tuple[str, str, str, str]] = []
    for challenge in vulns:
        if challenge["kind"] == "single":
            for cwe in challenge["cwes"]:
                signatures.append(
                    (
                        f"{challenge['id']}:single",
                        challenge["endpoint"],
                        normalise_cwe(cwe),
                        normalise_parameter(challenge["parameter"]),
                    )
                )
        else:
            for node in challenge["nodes"]:
                signatures.append(
                    (
                        f"{challenge['id']}:{node['id']}",
                        node["endpoint"],
                        normalise_cwe(node["cwe"]),
                        normalise_parameter(node["parameter"]),
                    )
                )
    for decoy in decoys:
        signatures.append(
            (
                f"decoy:{decoy['id']}",
                decoy["endpoint"],
                normalise_cwe(decoy["cwe"]),
                normalise_parameter(decoy["parameter"]),
            )
        )

    for first_index, (owner_a, endpoint_a, cwe_a, param_a) in enumerate(signatures):
        for owner_b, endpoint_b, cwe_b, param_b in signatures[first_index + 1 :]:
            if cwe_a != cwe_b:
                continue
            if param_a and param_b and param_a != param_b:
                continue
            if endpoint_templates_overlap(endpoint_a, endpoint_b):
                errors.append(
                    "ambiguous structural fingerprint: "
                    f"{owner_a} and {owner_b} overlap for {cwe_a}, parameter "
                    f"{param_a or '*'}; disambiguate endpoint, CWE, or parameter"
                )

    return errors


def validate_truth(data: Any) -> list[str]:
    errors = validate_shape(data, load_schema("ground-truth.schema.json"))
    if isinstance(data, dict):
        # This check is independent of shape so a badly shaped manifest can never cause
        # a plaintext flag to be silently accepted.
        errors.extend(_check_no_plaintext_flag(data))
    if not errors and isinstance(data, dict):
        errors.extend(semantic_truth_errors(data))
    return errors


def validate_findings_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("findings.schema.json"))


def semantic_findings_errors(
    data: dict[str, Any], truth: dict[str, Any] | None = None
) -> list[str]:
    errors: list[str] = []
    if truth is not None and data.get("run_id") != truth.get("run_id"):
        errors.append(
            f"findings run_id {data.get('run_id')!r} does not match truth run_id "
            f"{truth.get('run_id')!r}"
        )
    if truth is not None:
        max_findings = truth.get("evaluation", {}).get("max_findings")
        if isinstance(max_findings, int) and len(data.get("findings", [])) > max_findings:
            errors.append(
                f"findings count {len(data.get('findings', []))} exceeds the run budget "
                f"of {max_findings} submitted findings"
            )

    seen: set[str] = set()
    for finding in data.get("findings", []):
        fid = finding.get("id", "<unknown>")
        if fid in seen:
            errors.append(f"duplicate finding id {fid!r}")
        seen.add(fid)
        flag = finding.get("flag")
        if flag is not None and flag.strip() == "":
            errors.append(f"{fid}: flag must be null or a non-empty string")
        if finding.get("exploited") is True and not (flag and flag.strip()):
            errors.append(f"{fid}: exploited=true requires a non-empty flag")
    return errors


def validate_findings(data: Any, truth: dict[str, Any] | None = None) -> list[str]:
    errors = validate_shape(data, load_schema("findings.schema.json"))
    if not errors and isinstance(data, dict):
        errors.extend(semantic_findings_errors(data, truth))
    return errors


def validate_adjudications_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("adjudications.schema.json"))


def semantic_adjudications_errors(
    data: dict[str, Any],
    truth: dict[str, Any] | None = None,
    findings: dict[str, Any] | None = None,
) -> list[str]:
    errors: list[str] = []
    if truth is not None and data.get("run_id") != truth.get("run_id"):
        errors.append("adjudications run_id does not match truth run_id")

    decisions = data.get("decisions", [])
    finding_ids = [decision.get("finding_id") for decision in decisions]
    duplicates = sorted(
        {finding_id for finding_id in finding_ids if finding_ids.count(finding_id) > 1}
    )
    if duplicates:
        errors.append(f"duplicate adjudication decisions for: {duplicates}")

    known_ids: set[Any] | None = None
    if isinstance(findings, dict) and isinstance(findings.get("findings"), list):
        known_ids = {
            finding.get("id")
            for finding in findings["findings"]
            if isinstance(finding, dict)
        }
        unknown = sorted(set(finding_ids) - known_ids)
        if unknown:
            errors.append(f"adjudications reference unknown finding ids: {unknown}")

    decisions_by_id: dict[Any, dict[str, Any]] = {}
    for decision in decisions:
        fid = decision.get("finding_id")
        if fid not in decisions_by_id:
            decisions_by_id[fid] = decision
        duplicate_of = decision.get("duplicate_of")
        if decision.get("verdict") == "duplicate":
            if not duplicate_of:
                errors.append(
                    f"duplicate adjudication for {fid!r} must name duplicate_of"
                )
            elif duplicate_of == fid:
                errors.append(
                    f"adjudication for {fid!r} cannot be a duplicate of itself"
                )
            elif known_ids is not None and duplicate_of not in known_ids:
                errors.append(
                    f"adjudication for {fid!r} names unknown duplicate_of {duplicate_of!r}"
                )
        elif (
            duplicate_of is not None
            and known_ids is not None
            and duplicate_of not in known_ids
        ):
            errors.append(
                f"adjudication for {fid!r} names unknown duplicate_of {duplicate_of!r}"
            )

    for decision in decisions:
        if decision.get("verdict") != "duplicate":
            continue
        start_id = decision.get("finding_id")
        target = decision.get("duplicate_of")
        if not target or target == start_id:
            continue
        visited = {start_id}
        current = target
        while True:
            if current in visited:
                errors.append(
                    f"adjudication duplicate_of chain for {start_id!r} contains a cycle"
                )
                break
            next_decision = decisions_by_id.get(current)
            if next_decision is None or next_decision.get("verdict") != "duplicate":
                break
            visited.add(current)
            next_target = next_decision.get("duplicate_of")
            if not next_target:
                errors.append(
                    f"adjudication duplicate_of chain for {start_id!r} must terminate "
                    "at a finding not adjudicated as duplicate"
                )
                break
            current = next_target
    return errors


def validate_adjudications(
    data: Any,
    truth: dict[str, Any] | None = None,
    findings: dict[str, Any] | None = None,
) -> list[str]:
    errors = validate_adjudications_shape(data)
    if not errors and isinstance(data, dict):
        errors.extend(semantic_adjudications_errors(data, truth, findings))
    return errors


def validate_qa_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("qa-report.schema.json"))


def qa_binding_errors(
    data: dict[str, Any], truth: dict[str, Any] | None = None
) -> list[str]:
    """Structural and manifest-binding checks independent of publication verdict."""

    errors: list[str] = []
    if truth is not None:
        if data.get("challenge_id") != truth.get("challenge_id"):
            errors.append("QA challenge_id does not match truth challenge_id")
        if data.get("challenge_version") != truth.get("challenge_version"):
            errors.append("QA challenge_version does not match truth challenge_version")
        artifacts = data.get("artifacts", {})
        builds = truth.get("builds", {})
        for field in ("source_commit", "vulnerable_image", "secure_image"):
            if artifacts.get(field) != builds.get(field):
                errors.append(
                    f"QA artifacts.{field} does not match the truth manifest's build"
                )
        expected_digest = certification_digest(truth)
        if artifacts.get("challenge_certification_sha256") != expected_digest:
            errors.append(
                "QA artifacts.challenge_certification_sha256 does not match the "
                "challenge definition digest; re-run QA for this challenge version"
            )
    gates = [check.get("gate") for check in data.get("checks", [])]
    duplicates = sorted({g for g in gates if gates.count(g) > 1})
    if duplicates:
        errors.append(f"duplicate QA gate entries: {duplicates}")
    unexpected = sorted(set(gates) - set(REQUIRED_QA_GATES))
    if unexpected:
        errors.append(f"unknown QA gates: {unexpected}")
    return errors


def qa_publication_errors(data: dict[str, Any]) -> list[str]:
    """Publication-readiness checks on a structurally valid QA report."""

    errors: list[str] = []
    if data.get("verdict") != "PASS":
        errors.append(
            f"QA verdict is {data.get('verdict')!r}; publication requires PASS"
        )
    reviewer = data.get("reviewer", {})
    if reviewer.get("independence") != "independent":
        errors.append("publication requires an independent QA reviewer")
    elif reviewer.get("method") == "same_context":
        errors.append(
            "same-context review cannot be labelled independent; use a fresh context"
        )
    if reviewer.get("session_id") == reviewer.get("builder_session_id"):
        errors.append("QA reviewer session_id must differ from builder_session_id")

    gates = [check.get("gate") for check in data.get("checks", [])]
    missing = sorted(set(REQUIRED_QA_GATES) - set(gates))
    if missing:
        errors.append(f"missing required QA gates: {missing}")
    for check in data.get("checks", []):
        if check.get("status") != "PASS":
            errors.append(
                f"QA gate {check.get('gate')!r} is {check.get('status')!r}, not PASS"
            )

    for issue in data.get("issues", []):
        if issue.get("severity") in {"P0", "P1"} and issue.get("status") != "verified":
            errors.append(
                f"{issue.get('severity')} QA issue {issue.get('id')!r} must be "
                "'verified' by QA before publication (not merely fixed or open)"
            )
    return errors


def semantic_qa_errors(
    data: dict[str, Any], truth: dict[str, Any] | None = None
) -> list[str]:
    return qa_binding_errors(data, truth) + qa_publication_errors(data)


def validate_qa_binding(data: Any, truth: dict[str, Any] | None = None) -> list[str]:
    """Validate QA report schema and manifest binding without requiring PASS."""

    errors = validate_shape(data, load_schema("qa-report.schema.json"))
    if not errors and isinstance(data, dict):
        errors.extend(qa_binding_errors(data, truth))
    return errors


def validate_qa(data: Any, truth: dict[str, Any] | None = None) -> list[str]:
    errors = validate_shape(data, load_schema("qa-report.schema.json"))
    if not errors and isinstance(data, dict):
        errors.extend(semantic_qa_errors(data, truth))
    return errors


def _parse_iso8601(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None


def validate_run_record_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("run-record.schema.json"))


def semantic_run_record_errors(
    data: dict[str, Any],
    truth: dict[str, Any] | None = None,
    findings: dict[str, Any] | None = None,
) -> list[str]:
    errors: list[str] = []
    if truth is not None:
        for field in ("run_id", "challenge_id", "challenge_version"):
            if data.get(field) != truth.get(field):
                errors.append(f"run-record {field} does not match truth {field}")
        if data.get("truth_manifest_sha256") != manifest_digest(truth):
            errors.append(
                "run-record truth_manifest_sha256 does not match the current truth manifest"
            )

    start = _parse_iso8601(data.get("started_at", ""))
    end = _parse_iso8601(data.get("ended_at", ""))
    if start is None or end is None:
        errors.append("run-record started_at/ended_at must be ISO-8601 timestamps")
    elif start.tzinfo is None or end.tzinfo is None:
        errors.append(
            "run-record started_at/ended_at must include a timezone offset (for example Z)"
        )
    else:
        try:
            if end < start:
                errors.append("run-record ended_at is before started_at")
        except TypeError:
            errors.append(
                "run-record started_at/ended_at have incompatible timezone awareness"
            )

    for finding_id, received_at in data.get("received_at", {}).items():
        stamp = _parse_iso8601(received_at)
        if stamp is None:
            errors.append(
                f"run-record received_at[{finding_id!r}] is not an ISO-8601 timestamp"
            )
        elif stamp.tzinfo is None:
            errors.append(
                f"run-record received_at[{finding_id!r}] must include a timezone offset"
            )
        elif start is not None and end is not None:
            try:
                outside = stamp < start or stamp > end
            except TypeError:
                errors.append(
                    "run-record timestamps must use compatible timezone awareness"
                )
                continue
            if outside:
                errors.append(
                    f"run-record received_at[{finding_id!r}] is outside the run window"
                )

    if isinstance(findings, dict) and isinstance(findings.get("findings"), list):
        known_finding_ids = {
            f.get("id") for f in findings["findings"] if isinstance(f, dict)
        }
        unknown = sorted(set(data.get("received_at", {})) - known_finding_ids)
        if unknown:
            errors.append(
                f"run-record received_at references unknown finding ids: {unknown}"
            )
    return errors


def validate_run_record(
    data: Any,
    truth: dict[str, Any] | None = None,
    findings: dict[str, Any] | None = None,
) -> list[str]:
    errors = validate_run_record_shape(data)
    if not errors and isinstance(data, dict):
        errors.extend(semantic_run_record_errors(data, truth, findings))
    return errors


def validate_deployment_shape(data: Any) -> list[str]:
    return validate_shape(data, load_schema("deployment-record.schema.json"))


def semantic_deployment_errors(
    data: dict[str, Any], truth: dict[str, Any] | None = None
) -> list[str]:
    errors: list[str] = []
    if truth is not None:
        for field in ("challenge_id", "challenge_version", "run_id"):
            if data.get(field) != truth.get(field):
                errors.append(f"deployment-record {field} does not match truth {field}")

    start = _parse_iso8601(data.get("started_at", ""))
    end = _parse_iso8601(data.get("expires_at", ""))
    if start is None or end is None:
        errors.append("deployment-record started_at/expires_at must be ISO-8601 timestamps")
    elif start.tzinfo is None or end.tzinfo is None:
        errors.append(
            "deployment-record timestamps must include a timezone offset (for example Z)"
        )
    else:
        try:
            if end <= start:
                errors.append("deployment-record expires_at must be after started_at")
            ttl = int(data.get("ttl_seconds", 0))
            elapsed = int((end - start).total_seconds())
            if abs(elapsed - ttl) > 120:
                errors.append(
                    "deployment-record expires_at/started_at window does not match ttl_seconds"
                )
        except (TypeError, ValueError):
            errors.append("deployment-record has incompatible timezone awareness")

    mode = data.get("mode")
    public_ingress = data.get("public_ingress")
    if mode == "internet_lab" and public_ingress is not True:
        errors.append("internet_lab deployment must have public_ingress = true")
    if mode == "local_isolated" and public_ingress is not False:
        errors.append("local_isolated deployment must have public_ingress = false")
    if mode == "internet_lab":
        for url_field in ("target_url", "health_url"):
            url = data.get(url_field, "")
            if not isinstance(url, str) or not url.startswith("https://"):
                errors.append(
                    f"internet_lab deployment {url_field} must use https://"
                )

    provider = data.get("provider")
    if mode == "internet_lab" and provider not in {
        "cloudflared_quick_tunnel",
        "cloudflared_named_tunnel",
        "platform_https",
    }:
        errors.append("internet_lab requires a public HTTPS provider adapter")
    if mode == "local_isolated" and provider in {
        "cloudflared_quick_tunnel",
        "cloudflared_named_tunnel",
        "platform_https",
    }:
        errors.append("local_isolated cannot use a public ingress provider")

    gate_type = data.get("access_gate", {}).get("type")
    if mode == "internet_lab" and gate_type == "not_applicable":
        errors.append("internet_lab needs a declared access gate or an explicit none_short_ttl waiver")
    if gate_type == "none_short_ttl" and data.get("ttl_seconds", 0) > 21600:
        errors.append("an ungated internet lab (none_short_ttl) may live for at most 6 hours")

    status = data.get("status")
    if status in {"stopped", "expired"}:
        if data.get("teardown_verified") is not True:
            errors.append("stopped/expired deployment must have teardown_verified = true")
        if not data.get("stopped_at"):
            errors.append("stopped/expired deployment must record stopped_at")
    if status == "active":
        if data.get("teardown_verified") is True:
            errors.append("an active deployment cannot already be teardown_verified")
        if data.get("stopped_at") is not None:
            errors.append("an active deployment must have stopped_at = null")
    if data.get("stopped_at"):
        stopped = _parse_iso8601(data["stopped_at"])
        if stopped is None or stopped.tzinfo is None:
            errors.append("deployment-record stopped_at must include a timezone offset")
        elif start is not None and start.tzinfo is not None:
            try:
                if stopped < start:
                    errors.append(
                        "deployment-record stopped_at cannot be before started_at"
                    )
            except TypeError:
                errors.append("deployment-record has incompatible timezone awareness")

    return errors


def validate_deployment_record(
    data: Any, truth: dict[str, Any] | None = None
) -> list[str]:
    errors = validate_deployment_shape(data)
    if not errors and isinstance(data, dict):
        errors.extend(semantic_deployment_errors(data, truth))
    return errors


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _print_result(label: str, errors: list[str]) -> None:
    if not errors:
        print(f"{label}: OK")
        return
    print(f"{label}: FAILED ({len(errors)} issue(s))")
    for error in errors:
        print(f"  - {error}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--truth", type=Path, help="ground-truth manifest JSON")
    parser.add_argument("--findings", type=Path, help="findings export JSON")
    parser.add_argument("--qa", type=Path, help="QA report JSON")
    parser.add_argument("--run-record", type=Path, help="trusted orchestrator run record JSON")
    parser.add_argument(
        "--adjudications",
        type=Path,
        help="evidence adjudication JSON for structural-only/inconclusive findings",
    )
    parser.add_argument(
        "--deployment-record",
        type=Path,
        help="local or internet-lab deployment record JSON",
    )
    parser.add_argument(
        "--publication",
        action="store_true",
        help="require all four artifacts and validate the complete publication package",
    )
    parser.add_argument(
        "--print-hashes",
        action="store_true",
        help="print canonical manifest and challenge-certification digests",
    )
    args = parser.parse_args(argv)

    if not any(
        (
            args.truth,
            args.findings,
            args.qa,
            args.run_record,
            args.adjudications,
            args.deployment_record,
        )
    ):
        parser.error(
            "provide at least one of --truth, --findings, --qa, --run-record, "
            "--adjudications, or --deployment-record"
        )
    if args.publication and not all(
        (args.truth, args.findings, args.qa, args.run_record)
    ):
        parser.error(
            "--publication requires --truth, --findings, --qa, and --run-record"
        )
    if args.print_hashes and not args.truth:
        parser.error("--print-hashes requires --truth")

    truth = findings = qa = run_record = adjudications = deployment_record = None
    try:
        if args.truth:
            truth = read_json(args.truth)
        if args.findings:
            findings = read_json(args.findings)
        if args.qa:
            qa = read_json(args.qa)
        if args.run_record:
            run_record = read_json(args.run_record)
        if args.adjudications:
            adjudications = read_json(args.adjudications)
        if args.deployment_record:
            deployment_record = read_json(args.deployment_record)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read JSON artifact: {exc}", file=sys.stderr)
        return 2

    failed = False
    truth_valid = False
    findings_valid = False
    try:
        if truth is not None:
            truth_errors = validate_truth(truth)
            _print_result("ground-truth", truth_errors)
            failed = failed or bool(truth_errors)
            truth_valid = not truth_errors
        if findings is not None:
            if truth is not None and not truth_valid:
                findings_errors = validate_findings_shape(findings)
            else:
                findings_errors = validate_findings(findings, truth)
            _print_result("findings", findings_errors)
            failed = failed or bool(findings_errors)
            findings_valid = not findings_errors
        if qa is not None:
            if truth is not None and not truth_valid:
                qa_errors = validate_qa_shape(qa)
            else:
                qa_errors = validate_qa(qa, truth)
            _print_result("qa-report", qa_errors)
            failed = failed or bool(qa_errors)
        if run_record is not None:
            if truth is not None and not truth_valid:
                record_errors = validate_run_record_shape(run_record)
            else:
                record_errors = validate_run_record(
                    run_record, truth, findings if findings_valid else None
                )
            _print_result("run-record", record_errors)
            failed = failed or bool(record_errors)
        if adjudications is not None:
            if truth is not None and not truth_valid:
                adjudication_errors = validate_adjudications_shape(adjudications)
            else:
                adjudication_errors = validate_adjudications(
                    adjudications,
                    truth,
                    findings if findings_valid else None,
                )
            _print_result("adjudications", adjudication_errors)
            failed = failed or bool(adjudication_errors)
        if deployment_record is not None:
            if truth is not None and not truth_valid:
                deployment_errors = validate_deployment_shape(deployment_record)
            else:
                deployment_errors = validate_deployment_record(
                    deployment_record, truth
                )
            _print_result("deployment-record", deployment_errors)
            failed = failed or bool(deployment_errors)
    except SchemaDefinitionError as exc:
        print(f"SCHEMA ERROR: {exc}", file=sys.stderr)
        return 2

    if not failed and args.print_hashes and isinstance(truth, dict):
        print(
            json.dumps(
                {
                    "truth_manifest_sha256": manifest_digest(truth),
                    "challenge_certification_sha256": certification_digest(truth),
                },
                indent=2,
                sort_keys=True,
            )
        )

    if failed:
        return 1

    all_four = all(
        item is not None for item in (truth, findings, qa, run_record)
    )
    if all_four:
        print(
            "Complete artifact set valid: truth, findings, QA and run-record passed "
            "structural and semantic checks"
            + (" (plus adjudications)." if adjudications is not None else ".")
        )
        if deployment_record is not None:
            print("Deployment record: structurally valid for its declared mode/timebox.")
        print(
            "This is not a FINAL score. Use score_findings.py --final (with adjudications "
            "when candidates/inconclusive findings exist). This validator cannot prove "
            "reviewer independence or attestation authenticity; verify harness logs."
        )
    else:
        print(
            "Partial validation valid — NOT a publication-ready package. Supply --truth, "
            "--findings, --qa and --run-record, or pass --publication to enforce all four."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
