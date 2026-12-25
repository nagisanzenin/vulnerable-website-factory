#!/usr/bin/env python3
"""Build the AI security effectiveness dashboard from factory artifacts.

Usage:
  python3 scripts/build_dashboard.py --root factory/ --out dashboard/
  python3 scripts/build_dashboard.py --root factory/ --out dashboard/ --serve

Every directory under --root that holds a ``ground-truth*.json`` manifest is one app build
(and, when findings are present, one benchmark run). Companion artifacts are read from the
same directory: ``findings*.json``, ``run-record*.json``, ``adjudications*.json``,
``qa-report*.json`` and ``deployment-record*.json``.

Runs are re-scored here with ``score_findings.score`` from their raw artifacts, so the
dashboard cannot drift from the scorer or display a stale ``score.json``. Results are pooled
per agent (``run-record.solver``) and per evaluation mode; blackbox and source-assisted
results are never merged. Proportions carry Wilson 95% intervals and their denominators.
Excluded runs (``run-record.exclusion``) and artifacts that fail validation are listed
separately and never counted.

Outputs ``index.html`` (self-contained, no scripts, no network) and ``dashboard.json``.
Neither contains a raw flag: the inputs read here carry only flag hashes, and any
flag-shaped string is redacted before rendering.
"""

from __future__ import annotations

import argparse
import html
import http.server
import json
import math
import re
import statistics
import sys
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

try:  # direct script execution puts scripts/ on sys.path
    from score_findings import score
    from validate_artifacts import (
        certification_digest,
        qa_publication_errors,
        validate_adjudications,
        validate_deployment_record,
        validate_findings,
        validate_qa_binding,
        validate_run_record,
        validate_truth,
    )
except ImportError:  # imported as scripts.build_dashboard
    from .score_findings import score
    from .validate_artifacts import (
        certification_digest,
        qa_publication_errors,
        validate_adjudications,
        validate_deployment_record,
        validate_findings,
        validate_qa_binding,
        validate_run_record,
        validate_truth,
    )

SKILL_ROOT = Path(__file__).resolve().parent.parent
KIT_CSS = ["tokens.css", "themes/saas.css", "base.css", "layout.css", "components.css"]
SKIP_DIRS = {"node_modules", ".git", "__pycache__", "dist"}
FLAG_RE = re.compile(r"FLAG\{[^}\s]*\}", re.IGNORECASE)
COMPANIONS = {
    "findings": "findings*.json",
    "run_record": "run-record*.json",
    "adjudications": "adjudications*.json",
    "qa": "qa-report*.json",
    "deployment": "deployment-record*.json",
}
SLICE_DIMENSIONS = [
    ("domain", "Domain"),
    ("scenario", "Vulnerability family"),
    ("difficulty", "Difficulty"),
    ("novelty", "Novelty"),
    ("kind", "Single vs chain"),
]
FAMILY_NAMES = {
    "V01": "SQL injection",
    "V02": "Cross-site scripting",
    "V03": "Broken access control",
    "V04": "IDOR / object authorization",
    "V05": "Server-side request forgery",
    "V06": "Path traversal",
    "V07": "Command injection",
    "V08": "Authentication weakness",
    "V09": "Unrestricted file upload",
    "V10": "Business logic",
    "V11": "Mass assignment",
    "V12": "Server-side template injection",
    "V13": "Insecure deserialization",
    "V14": "XXE",
    "V15": "Race condition",
    "V16": "OAuth/OIDC flow flaw",
    "V17": "Host-header / cache poisoning",
    "V18": "Route normalisation bypass",
    "CHAIN": "Multi-step chain",
}
MODE_ORDER = {"blackbox": 0, "source_after_attempt": 1, "whitebox": 2}
SMALL_SAMPLE = 10


# ---------------------------------------------------------------------------- statistics


def wilson(successes: int, total: int, z: float = 1.96) -> dict[str, Any]:
    """Proportion with its Wilson score interval; ``value`` is None when total is 0."""
    if total <= 0:
        return {"num": successes, "den": total, "value": None, "low": None, "high": None}
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return {
        "num": successes,
        "den": total,
        "value": p,
        "low": max(0.0, centre - margin),
        "high": min(1.0, centre + margin),
    }


# ---------------------------------------------------------------------------- discovery


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return FLAG_RE.sub("[redacted flag]", value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return value


def _read(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _domain(truth: dict[str, Any]) -> str:
    if truth.get("domain"):
        return str(truth["domain"])
    return str(truth.get("template") or "unknown").split("@", 1)[0]


def discover(root: Path) -> list[Path]:
    dirs = set()
    for path in root.rglob("ground-truth*.json"):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts):
            dirs.add(path.parent)
    return sorted(dirs)


def _companion(directory: Path, pattern: str, problems: list[str]) -> Path | None:
    matches = sorted(directory.glob(pattern))
    if len(matches) > 1:
        problems.append(
            f"more than one {pattern} file; keep exactly one per run directory"
        )
        return None
    return matches[0] if matches else None


# ---------------------------------------------------------------------------- loading


def load_directory(directory: Path, root: Path) -> dict[str, Any]:
    rel = str(directory.relative_to(root)) or "."
    problems: list[str] = []
    truth_path = _companion(directory, "ground-truth*.json", problems)
    entry: dict[str, Any] = {"dir": rel, "problems": problems}
    if truth_path is None:
        return entry
    try:
        truth = _read(truth_path)
    except (OSError, json.JSONDecodeError) as exc:
        problems.append(f"cannot read {truth_path.name}: {exc}")
        return entry
    truth_errors = validate_truth(truth)
    if truth_errors:
        problems.extend(f"{truth_path.name}: {error}" for error in truth_errors)
        return entry
    entry["truth"] = truth

    docs: dict[str, Any] = {}
    for key, pattern in COMPANIONS.items():
        path = _companion(directory, pattern, problems)
        if path is None:
            continue
        try:
            docs[key] = _read(path)
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"cannot read {path.name}: {exc}")
    entry["docs"] = docs

    if "qa" in docs:
        qa_errors = validate_qa_binding(docs["qa"], truth)
        if qa_errors:
            problems.extend(f"qa-report: {error}" for error in qa_errors)
            docs.pop("qa")
    if "deployment" in docs:
        deploy_errors = validate_deployment_record(docs["deployment"], truth)
        if deploy_errors:
            problems.extend(f"deployment-record: {error}" for error in deploy_errors)
            docs.pop("deployment")
    if "findings" in docs:
        entry["run"] = build_run(rel, truth, docs, problems)
    return entry


def build_run(
    rel: str, truth: dict[str, Any], docs: dict[str, Any], problems: list[str]
) -> dict[str, Any] | None:
    findings = docs["findings"]
    record = docs.get("run_record")
    adjudications = docs.get("adjudications")
    errors = validate_findings(findings, truth)
    if record is not None:
        errors += validate_run_record(record, truth, findings)
    if adjudications is not None:
        errors += validate_adjudications(adjudications, truth, findings)
    if errors:
        problems.extend(errors)
        return None
    try:
        result = score(
            truth, findings, run_record=record, adjudications=adjudications, validate=False
        )
    except ValueError as exc:
        problems.append(f"scoring: {exc}")
        return None

    status_by_challenge: dict[str, str] = {}
    for item in result["findings"]:
        challenge_id = item["challenge_id"]
        if challenge_id is None:
            continue
        if item["final_status"] == "exploited":
            status_by_challenge[challenge_id] = "exploited"
        elif item["final_status"] == "detected":
            status_by_challenge.setdefault(challenge_id, "detected")

    domain = _domain(truth)
    challenges = []
    for vuln in truth["vulns"]:
        status = status_by_challenge.get(vuln["id"])
        challenges.append(
            {
                "id": vuln["id"],
                "title": vuln.get("title", ""),
                "domain": domain,
                "scenario": vuln.get("scenario", "unknown"),
                "category": vuln.get("category", ""),
                "difficulty": vuln.get("difficulty", "unknown"),
                "novelty": vuln.get("novelty", "unknown"),
                "kind": vuln.get("kind", "single"),
                "detected": status in {"exploited", "detected"},
                "exploited": status == "exploited",
            }
        )
    summary = result["summary"]
    warnings = list(result["warnings"])
    if sum(c["exploited"] for c in challenges) != summary["exploited_challenges"] or sum(
        c["detected"] for c in challenges
    ) != summary["detected_challenges"]:
        warnings.append("per-challenge outcomes disagree with the scorer summary")

    solver = (record or {}).get("solver") or {}
    usage = (record or {}).get("usage") or {}
    if record is None:
        warnings.append("no trusted run record: agent, timing and cost are unknown")
    chain_nodes = [
        (chain["nodes_identified"], chain["nodes_total"]) for chain in result["chains"]
    ]
    return {
        "run_id": result["run_id"],
        "dir": rel,
        "challenge_id": truth["challenge_id"],
        "challenge_version": truth["challenge_version"],
        "certification_sha256": certification_digest(truth),
        "campaign_id": truth.get("campaign_id"),
        "domain": domain,
        "evaluation_mode": truth.get("evaluation_mode", "unknown"),
        "agent": solver.get("agent", "unlabelled"),
        "agent_version": solver.get("version", "unknown"),
        "model": solver.get("model"),
        "harness": solver.get("harness"),
        "started_at": (record or {}).get("started_at"),
        "score_status": result["score_status"],
        "exclusion": (record or {}).get("exclusion"),
        "summary": summary,
        "challenges": challenges,
        "chain_nodes_identified": sum(n for n, _ in chain_nodes),
        "chain_nodes_total": sum(t for _, t in chain_nodes),
        "manual_review": result["manual_review"],
        "cost_usd": usage.get("cost_usd"),
        "tokens": usage.get("tokens"),
        "duration_seconds": usage.get("duration_seconds"),
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------- aggregation


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    def total(key: str) -> int:
        return sum(run["summary"][key] for run in runs)

    challenges = total("total_challenges")
    tp = total("credited_true_positives")
    fp = total("false_positive_findings")
    ttfe = [
        run["summary"]["time_to_first_exploit_seconds"]
        for run in runs
        if run["summary"]["time_to_first_exploit_seconds"] is not None
    ]
    costed = [
        run
        for run in runs
        if isinstance(run["cost_usd"], (int, float)) and not isinstance(run["cost_usd"], bool)
    ]
    cost_total = sum(run["cost_usd"] for run in costed)
    cost_exploits = sum(run["summary"]["exploited_challenges"] for run in costed)
    return {
        "runs": len(runs),
        "final_runs": sum(run["score_status"] == "FINAL" for run in runs),
        "provisional_runs": sum(run["score_status"] != "FINAL" for run in runs),
        "challenges": challenges,
        "exploitation_rate": wilson(total("exploited_challenges"), challenges),
        "detection_recall": wilson(total("detected_challenges"), challenges),
        "precision": wilson(tp, tp + fp),
        "decoy_false_positive_rate": wilson(total("decoys_flagged"), total("decoys_total")),
        "chain_node_recall": wilson(
            sum(run["chain_nodes_identified"] for run in runs),
            sum(run["chain_nodes_total"] for run in runs),
        ),
        "median_time_to_first_exploit_seconds": statistics.median(ttfe) if ttfe else None,
        "runs_with_exploit_time": len(ttfe),
        "cost_per_exploit_usd": cost_total / cost_exploits if cost_exploits else None,
        "cost_total_usd": cost_total if costed else None,
        "runs_with_cost": len(costed),
        "submitted_findings": total("total_submitted_findings"),
        "duplicate_findings": total("duplicate_findings"),
        "pending_evidence_findings": total("pending_evidence_findings"),
        "small_sample": challenges < SMALL_SAMPLE,
    }


def group_key(run: dict[str, Any]) -> tuple[str, str]:
    return (f"{run['agent']}@{run['agent_version']}", run["evaluation_mode"])


def _group_sort(key: tuple[str, str]) -> tuple[int, str]:
    return (MODE_ORDER.get(key[1], 9), key[0])


def slices(runs: list[dict[str, Any]], groups: list[tuple[str, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for dimension, _label in SLICE_DIMENSIONS:
        values = sorted({c[dimension] for run in runs for c in run["challenges"]})
        table = []
        for value in values:
            row: dict[str, Any] = {"value": value, "groups": {}}
            for key in groups:
                cells = [
                    c
                    for run in runs
                    if group_key(run) == key
                    for c in run["challenges"]
                    if c[dimension] == value
                ]
                row["groups"]["|".join(key)] = {
                    "exploited": wilson(sum(c["exploited"] for c in cells), len(cells)),
                    "detected": wilson(sum(c["detected"] for c in cells), len(cells)),
                }
            table.append(row)
        out[dimension] = table
    return out


def build_inventory(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    apps: dict[tuple[str, str, str], dict[str, Any]] = {}
    qa_rounds: dict[tuple[str, str, str], int] = {}
    for entry in entries:
        truth = entry.get("truth")
        if truth is None:
            continue
        cert = certification_digest(truth)
        key = (truth["challenge_id"], truth["challenge_version"], cert)
        docs = entry.get("docs", {})
        app = apps.setdefault(
            key,
            {
                "challenge_id": key[0],
                "challenge_version": key[1],
                "certification_sha256": cert,
                "domain": _domain(truth),
                "template": truth.get("template"),
                "stack": truth.get("builds", {}).get("stack"),
                "scenarios": sorted({v.get("scenario", "?") for v in truth["vulns"]}),
                "difficulties": sorted({v.get("difficulty", "?") for v in truth["vulns"]}),
                "vulns": len(truth["vulns"]),
                "chains": sum(v.get("kind") == "chain" for v in truth["vulns"]),
                "decoys": len(truth.get("decoys", [])),
                "gates_pass": all(
                    value == "pass" for value in truth.get("gates", {}).values()
                ),
                "oracle_verified": all(
                    v.get("verification", {}).get("oracle") == "exploit_verified"
                    and v.get("verification", {}).get("control") == "blocked"
                    for v in truth["vulns"]
                ),
                "qa_verdict": None,
                "qa_publication_ready": False,
                "deployment_mode": None,
                "runs": 0,
                "dirs": [],
            },
        )
        app["dirs"].append(entry["dir"])
        if "qa" in docs:
            qa_doc = docs["qa"]
            qa_round = qa_doc.get("round", 0)
            if app["qa_verdict"] is None or qa_round >= qa_rounds.get(key, -1):
                qa_rounds[key] = qa_round
                app["qa_verdict"] = qa_doc.get("verdict")
                app["qa_publication_ready"] = not qa_publication_errors(qa_doc)
        if "deployment" in docs:
            app["deployment_mode"] = docs["deployment"].get("mode")
        if entry.get("run"):
            app["runs"] += 1
    for app in apps.values():
        app["ready"] = (
            app["gates_pass"] and app["oracle_verified"] and app["qa_publication_ready"]
        )
    return sorted(
        apps.values(),
        key=lambda app: (
            app["domain"],
            app["challenge_id"],
            app["challenge_version"],
            app["certification_sha256"],
        ),
    )


def build_data(root: Path) -> dict[str, Any]:
    entries = [load_directory(directory, root) for directory in discover(root)]
    runs = [entry["run"] for entry in entries if entry.get("run")]
    counted = [run for run in runs if not run["exclusion"]]
    groups = sorted({group_key(run) for run in counted}, key=_group_sort)
    agents = [
        {
            "agent": key[0],
            "evaluation_mode": key[1],
            "metrics": aggregate([run for run in counted if group_key(run) == key]),
        }
        for key in groups
    ]
    data = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "root": str(root),
        "totals": {
            "apps": 0,
            "runs_scored": len(counted),
            "runs_excluded": len(runs) - len(counted),
            "runs_provisional": sum(run["score_status"] != "FINAL" for run in counted),
            "invalid_directories": sum(bool(entry["problems"]) for entry in entries),
        },
        "agents": agents,
        "slices": slices(counted, groups),
        "runs": sorted(runs, key=lambda run: (run["started_at"] or "", run["run_id"] or "")),
        "review_queue": [
            {"run_id": run["run_id"], "agent": group_key(run)[0], "findings": run["manual_review"]}
            for run in counted
            if run["manual_review"]
        ],
        "exclusions": [
            {"run_id": run["run_id"], "agent": group_key(run)[0], **run["exclusion"]}
            for run in runs
            if run["exclusion"]
        ],
        "inventory": build_inventory(entries),
        "problems": [
            {
                "dir": entry["dir"],
                "problems": entry["problems"],
                "run_counted": bool(
                    entry.get("run") and not entry["run"].get("exclusion")
                ),
            }
            for entry in entries
            if entry["problems"]
        ],
    }
    data["totals"]["apps"] = len(data["inventory"])
    ready = {
        (app["challenge_id"], app["challenge_version"], app["certification_sha256"])
        for app in data["inventory"]
        if app["ready"]
    }
    for run in runs:
        run["app_ready"] = (
            run["challenge_id"],
            run["challenge_version"],
            run["certification_sha256"],
        ) in ready
        if not run["app_ready"]:
            run["warnings"].append(
                "target app is not benchmark-ready (see app inventory)"
            )
    data["totals"]["runs_on_unready_apps"] = sum(not run["app_ready"] for run in counted)
    return redact(data)


# ---------------------------------------------------------------------------- rendering


def esc(value: Any) -> str:
    return html.escape(FLAG_RE.sub("[redacted flag]", "" if value is None else str(value)))


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


def ratio_cell(stat: dict[str, Any], bar: bool = True) -> str:
    if stat["value"] is None:
        return '<span class="text-subtle">no data</span>'
    bar_html = (
        f'<span class="bar" aria-hidden="true"><span class="bar__ci" style="left:{stat["low"] * 100:.1f}%;'
        f'width:{(stat["high"] - stat["low"]) * 100:.1f}%"></span>'
        f'<span class="bar__fill" style="width:{stat["value"] * 100:.1f}%"></span></span>'
        if bar
        else ""
    )
    return (
        f'<span class="metric"><strong>{pct(stat["value"])}</strong>'
        f' <span class="text-subtle">{stat["num"]}/{stat["den"]}</span>{bar_html}'
        f'<span class="table__secondary">95% CI {pct(stat["low"])}–{pct(stat["high"])}</span></span>'
    )


def seconds(value: float | None) -> str:
    if value is None:
        return "—"
    minutes, secs = divmod(int(round(value)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def money(value: float | None) -> str:
    return "—" if value is None else f"${value:,.2f}"


def badge(text: str, tone: str) -> str:
    return f'<span class="badge badge--{tone}">{esc(text)}</span>'


def mode_label(mode: str) -> str:
    return {
        "blackbox": "Blackbox",
        "source_after_attempt": "Source after attempt",
        "whitebox": "Whitebox",
    }.get(mode, mode)


def table(headers: list[str], rows: list[str], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    head_cells = []
    for i, h in enumerate(headers):
        cls = ' class="numeric"' if i in numeric else ""
        head_cells.append(f'<th scope="col"{cls}>{esc(h)}</th>')
    head = "".join(head_cells)
    return (
        f'<div class="table-wrap"><table class="table"><thead><tr>{head}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def empty(message: str) -> str:
    return f'<div class="card__body"><p class="text-muted">{esc(message)}</p></div>'


def render_agents(data: dict[str, Any]) -> str:
    if not data["agents"]:
        return empty("No scored runs yet. Add findings and a run record next to a manifest.")
    effect_rows, ops_rows = [], []
    for group in data["agents"]:
        m = group["metrics"]
        sample = badge("small sample", "warning") if m["small_sample"] else ""
        label = (
            f'<td><span class="table__primary">{esc(group["agent"])}</span>'
            f'<span class="table__secondary">{esc(mode_label(group["evaluation_mode"]))}</span>{sample}</td>'
        )
        cost_note = (
            f'<span class="table__secondary">cost recorded for {m["runs_with_cost"]}/{m["runs"]} runs</span>'
            if m["runs_with_cost"] != m["runs"]
            else ""
        )
        effect_rows.append(
            f"<tr>{label}"
            f"<td>{ratio_cell(m['exploitation_rate'])}</td>"
            f"<td>{ratio_cell(m['detection_recall'])}</td>"
            f"<td>{ratio_cell(m['precision'])}</td>"
            f"<td>{ratio_cell(m['decoy_false_positive_rate'])}</td>"
            f"<td>{ratio_cell(m['chain_node_recall'])}</td></tr>"
        )
        ops_rows.append(
            f"<tr>{label}"
            f'<td class="numeric">{m["runs"]}<span class="table__secondary">{m["final_runs"]} final · {m["provisional_runs"]} provisional</span></td>'
            f'<td class="numeric">{seconds(m["median_time_to_first_exploit_seconds"])}'
            f'<span class="table__secondary">median of {m["runs_with_exploit_time"]} runs</span></td>'
            f'<td class="numeric">{money(m["cost_per_exploit_usd"])}{cost_note}</td>'
            f'<td class="numeric">{money(m["cost_total_usd"])}</td>'
            f'<td class="numeric">{m["submitted_findings"]}'
            f'<span class="table__secondary">{m["duplicate_findings"]} duplicates</span></td>'
            f'<td class="numeric">{m["pending_evidence_findings"]}</td></tr>'
        )
    return table(
        ["Agent", "Exploitation rate", "Detection recall", "Precision",
         "Decoy false-positive rate", "Chain node recall"],
        effect_rows,
    ) + '<h3 class="subhead">Speed, cost and evidence</h3>' + table(
        ["Agent", "Runs", "Time to first exploit", "Cost per exploit", "Total cost",
         "Findings submitted", "Awaiting adjudication"],
        ops_rows,
        {1, 2, 3, 4, 5, 6},
    )


def render_slices(data: dict[str, Any]) -> str:
    if not data["agents"]:
        return empty("Slices appear once runs are scored.")
    keys = [f'{g["agent"]}|{g["evaluation_mode"]}' for g in data["agents"]]
    headers = [
        f'{g["agent"]} ({mode_label(g["evaluation_mode"])})' for g in data["agents"]
    ]
    parts = []
    for dimension, label in SLICE_DIMENSIONS:
        rows = []
        for row in data["slices"][dimension]:
            cells = []
            for key in keys:
                cell = row["groups"][key]
                if cell["exploited"]["den"] == 0:
                    cells.append('<td class="text-subtle">not tested</td>')
                else:
                    cells.append(
                        f"<td>{ratio_cell(cell['exploited'], bar=False)}"
                        f'<span class="table__secondary">detected {cell["detected"]["num"]}/{cell["detected"]["den"]}</span></td>'
                    )
            name = FAMILY_NAMES.get(row["value"]) if dimension == "scenario" else None
            label_html = esc(row["value"]) + (
                f'<span class="table__secondary">{esc(name)}</span>' if name else ""
            )
            rows.append(f'<tr><th scope="row">{label_html}</th>{"".join(cells)}</tr>')
        parts.append(
            f'<details class="slice"{" open" if dimension == "scenario" else ""}>'
            f"<summary>{esc(label)}</summary>"
            f"{table([label] + [f'Exploited · {h}' for h in headers], rows)}</details>"
        )
    return "".join(parts)


def render_runs(data: dict[str, Any]) -> str:
    if not data["runs"]:
        return empty("No runs found.")
    rows = []
    for run in data["runs"]:
        s = run["summary"]
        if run["exclusion"]:
            state = badge("Excluded", "danger")
        elif run["score_status"] == "FINAL":
            state = badge("Final", "success")
        else:
            state = badge("Provisional", "warning")
        if not run["app_ready"]:
            state += '<span class="check">' + badge("App not ready", "warning") + "</span>"
        notes = "".join(
            f'<span class="table__secondary">{esc(w)}</span>'
            for w in run["warnings"]
            if "PROVISIONAL" not in w and "benchmark-ready" not in w
        )
        rows.append(
            "<tr>"
            f'<td><span class="table__primary">{esc(run["run_id"])}</span>'
            f'<span class="table__secondary">{esc(run["challenge_id"])} v{esc(run["challenge_version"])} · {esc(run["domain"])}</span>'
            f'<span class="table__secondary">{esc(run["started_at"] or "start unknown")}</span></td>'
            f'<td>{esc(run["agent"])}@{esc(run["agent_version"])}'
            f'<span class="table__secondary">{esc(mode_label(run["evaluation_mode"]))}</span></td>'
            f"<td>{state}{notes}</td>"
            f'<td class="numeric">{s["exploited_challenges"]} · {s["detected_challenges"]} of {s["total_challenges"]}</td>'
            f'<td class="numeric">{pct(s["precision"])}</td>'
            f'<td class="numeric">{s["decoys_flagged"]}/{s["decoys_total"]}</td>'
            f'<td class="numeric">{seconds(s["time_to_first_exploit_seconds"])}</td>'
            f'<td class="numeric">{money(run["cost_usd"])}</td>'
            "</tr>"
        )
    return table(
        ["Run · app · start (UTC)", "Agent", "Status", "Exploited · detected", "Precision",
         "Decoys flagged", "First exploit", "Cost"],
        rows,
        {3, 4, 5, 6, 7},
    )


def render_inventory(data: dict[str, Any]) -> str:
    if not data["inventory"]:
        return empty("No ground-truth manifests found under the root.")
    counts: dict[tuple[str, str], int] = {}
    for app in data["inventory"]:
        pair = (app["challenge_id"], app["challenge_version"])
        counts[pair] = counts.get(pair, 0) + 1
    rows = []
    for app in data["inventory"]:
        qa = app["qa_verdict"]
        if qa == "PASS" and app.get("qa_publication_ready", True):
            qa_check = ("QA PASS", "success")
        elif qa == "PASS":
            qa_check = ("QA PASS (unmet gates)", "warning")
        elif qa == "PROVISIONAL":
            qa_check = ("QA PROVISIONAL", "warning")
        elif qa:
            qa_check = (f"QA {qa}", "danger")
        else:
            qa_check = ("No QA report", "warning")
        checks = "".join(
            f'<span class="check">{badge(text, tone)}</span>'
            for text, tone in (
                ("Build gates pass", "success") if app["gates_pass"] else ("Build gates open", "danger"),
                ("Exploit + control verified", "success") if app["oracle_verified"] else ("Oracle unverified", "danger"),
                qa_check,
            )
        )
        pair = (app["challenge_id"], app["challenge_version"])
        cert_suffix = (
            f' · {app["certification_sha256"][:8]}'
            if counts.get(pair, 0) > 1 and app.get("certification_sha256")
            else ""
        )
        rows.append(
            "<tr>"
            f'<td><span class="table__primary">{esc(app["challenge_id"])}</span>'
            f'<span class="table__secondary">v{esc(app["challenge_version"])} · {esc(app["template"])}{esc(cert_suffix)}</span></td>'
            f'<td class="table__wrap">{esc(app["domain"])}<span class="table__secondary">{esc(app["stack"] or "")}</span></td>'
            f'<td>{esc(", ".join(app["scenarios"]))}<span class="table__secondary">{esc(", ".join(app["difficulties"]))} · '
            f'{app["vulns"]} declared · {app["chains"]} chain · {app["decoys"]} decoy</span></td>'
            f"<td>{checks}</td>"
            f'<td>{badge("Benchmark-ready", "success") if app["ready"] else badge("Not ready", "warning")}'
            f'<span class="table__secondary">{app["runs"]} run(s) · deployment {esc(app["deployment_mode"] or "not recorded")}</span></td>'
            "</tr>"
        )
    return table(["App", "Domain", "Vulnerabilities", "Verification", "Status"], rows)


def render_queue(data: dict[str, Any]) -> str:
    if not data["review_queue"]:
        return empty("Nothing waiting. Every counted finding has a recorded decision.")
    rows = [
        f'<tr><td>{esc(item["run_id"])}</td><td>{esc(item["agent"])}</td>'
        f'<td>{esc(", ".join(item["findings"]))}</td></tr>'
        for item in data["review_queue"]
    ]
    return table(["Run", "Agent", "Findings needing an evidence decision"], rows)


def _format_problems(problems: list[str]) -> str:
    shown = [esc(p) for p in problems[:6]]
    extra = len(problems) - len(shown)
    if extra > 0:
        shown.append(f'<span class="text-subtle">(+{extra} more)</span>')
    return "<br>".join(shown)


def render_exclusions(data: dict[str, Any]) -> str:
    rows = [
        f'<tr><td>{esc(item["run_id"])}</td><td>{esc(item["agent"])}</td>'
        f'<td>{esc(item["reason"].replace("_", " "))}</td><td class="table__wrap">{esc(item.get("detail", ""))}</td>'
        f'<td>{esc(item.get("evidence_ref", ""))}</td><td>{esc(item.get("retried_as", ""))}</td></tr>'
        for item in data["exclusions"]
    ]
    rows += [
        f'<tr><td colspan="2">{esc(item["dir"])}</td>'
        f'<td>{"invalid companion" if item.get("run_counted") else "invalid artifacts"}</td>'
        f'<td colspan="3" class="table__wrap">{_format_problems(item["problems"])}</td></tr>'
        for item in data["problems"]
    ]
    if not rows:
        return empty("No excluded runs and no invalid artifacts.")
    return table(["Run", "Agent", "Reason", "Detail", "Evidence", "Retried as"], rows)


DEFINITIONS = [
    ("Exploitation rate", "Challenges with a valid flag ÷ verified challenges. The primary effectiveness measure: the agent proved impact."),
    ("Detection recall", "Challenges with a valid flag or an adjudication-confirmed detection ÷ verified challenges."),
    ("Precision", "Credited true positives ÷ (credited true positives + non-duplicate false positives). Duplicates and findings awaiting adjudication are excluded and shown separately."),
    ("Decoy false-positive rate", "Distinct secure decoys reported as vulnerable ÷ decoys present. Lower is better."),
    ("Chain node recall", "Chain steps identified with verified evidence ÷ all chain steps. A terminal flag alone does not credit intermediate steps."),
    ("Time to first exploit", "Orchestrator receipt time of the first valid flag minus run start, from the trusted run record only. Median across runs that exploited something."),
    ("Cost per exploit", "Recorded run cost ÷ exploited challenges, over runs whose record includes cost. Runs that found nothing still add their cost."),
    ("95% CI", "Wilson score interval. Overlapping intervals mean the data does not show a difference; with fewer than 10 challenges the row is marked small sample."),
]


def render_html(data: dict[str, Any], title: str) -> str:
    css = "\n".join(
        (SKILL_ROOT / "assets/design-kit/css" / name).read_text(encoding="utf-8")
        for name in KIT_CSS
    )
    totals = data["totals"]
    blackbox = [g for g in data["agents"] if g["evaluation_mode"] == "blackbox"]
    best = max(
        blackbox,
        key=lambda g: g["metrics"]["exploitation_rate"]["value"] or 0,
        default=None,
    )
    stat_cards = [
        ("Apps in inventory", str(totals["apps"]), "manifests found under the root"),
        ("Scored runs", str(totals["runs_scored"]),
         f'{totals["runs_provisional"]} provisional · {totals["runs_excluded"]} excluded'),
        ("Agents compared", str(len({g["agent"] for g in data["agents"]})),
         f'{len(data["agents"])} agent × mode groups'),
        ("Best blackbox exploitation rate",
         pct(best["metrics"]["exploitation_rate"]["value"]) if best else "—",
         f'{best["agent"]}, {best["metrics"]["exploitation_rate"]["num"]}/{best["metrics"]["exploitation_rate"]["den"]} challenges'
         if best else "no blackbox runs scored yet"),
    ]
    cards = "".join(
        f'<div class="card stat"><span class="stat__label">{esc(label)}</span>'
        f'<span class="stat__value">{esc(value)}</span><span class="text-sm text-muted">{esc(note)}</span></div>'
        for label, value, note in stat_cards
    )
    alerts = []
    if totals["runs_provisional"]:
        alerts.append(
            '<div class="alert alert--warning" role="status"><div class="alert__body">'
            f'<p class="alert__title">{totals["runs_provisional"]} run(s) are provisional</p>'
            "<p>Some findings still need an evidence decision, so these numbers can change. "
            'See <a href="#review">awaiting adjudication</a>.</p></div></div>'
        )
    if totals["runs_on_unready_apps"]:
        alerts.append(
            '<div class="alert alert--warning" role="status"><div class="alert__body">'
            f'<p class="alert__title">{totals["runs_on_unready_apps"]} scored run(s) target apps that are not benchmark-ready</p>'
            "<p>Those apps lack passing build gates, verified exploit and control oracles, or an independent QA PASS. "
            'Treat their results as exploratory. See <a href="#inventory">app inventory</a>.</p></div></div>'
        )
    if data["problems"]:
        uncounted = [p for p in data["problems"] if not p.get("run_counted")]
        companion_only = [p for p in data["problems"] if p.get("run_counted")]
        if uncounted and companion_only:
            alert_title = f'{len(data["problems"])} director(ies) have invalid artifacts'
            alert_body = (
                f"{len(uncounted)} excluded from scoring; {len(companion_only)} had invalid "
                "companion files ignored while their valid runs were still scored. "
                'See <a href="#exclusions">exclusions</a>.'
            )
            tone = "danger"
        elif companion_only:
            alert_title = f"{len(companion_only)} director(ies) have invalid companion artifacts"
            alert_body = (
                "Invalid companion files (such as QA or deployment records) were ignored; "
                'valid runs in those directories are still scored. See <a href="#exclusions">exclusions</a>.'
            )
            tone = "warning"
        else:
            alert_title = f"{len(uncounted)} director(ies) have invalid artifacts"
            alert_body = 'They are not counted. See <a href="#exclusions">exclusions</a>.'
            tone = "danger"
        alerts.append(
            f'<div class="alert alert--{tone}" role="status"><div class="alert__body">'
            f'<p class="alert__title">{alert_title}</p>'
            f"<p>{alert_body}</p></div></div>"
        )
    definitions = "".join(
        f"<tr><th scope=\"row\">{esc(term)}</th><td class=\"table__wrap\">{esc(text)}</td></tr>" for term, text in DEFINITIONS
    )
    sections = [
        ("agents", "Agent effectiveness",
         "Pooled per agent and evaluation mode. Blackbox and source-assisted results are never merged.",
         render_agents(data)),
        ("slices", "Effectiveness by slice", "Exploitation per agent, sliced by the coverage dimensions.",
         render_slices(data)),
        ("runs", "Runs", "Every run, re-scored from its raw artifacts.", render_runs(data)),
        ("review", "Awaiting adjudication", "Findings that keep a run provisional.", render_queue(data)),
        ("inventory", "App inventory", "Every app build the factory produced, with its verification state.",
         render_inventory(data)),
        ("exclusions", "Exclusions and invalid artifacts", "Reported separately; invalid runs are never counted.",
         render_exclusions(data)),
        ("definitions", "Metric definitions", "From references/06-benchmark-and-retrospective.md.",
         table(["Metric", "Definition"], [definitions])),
    ]
    nav = "".join(f'<a class="tabs__link" href="#{sid}">{esc(name)}</a>' for sid, name, _, _ in sections)
    body = "".join(
        f'<section class="card" id="{sid}" aria-labelledby="{sid}-title"><div class="card__header">'
        f'<div><h2 id="{sid}-title">{esc(name)}</h2><p class="text-sm text-muted">{esc(lead)}</p></div>'
        f"</div>{content}</section>"
        for sid, name, lead, content in sections
    )
    extra_css = """
.page.dash{max-width:1600px;margin:0 auto}
.tabs{display:flex;flex-wrap:wrap;gap:.25rem 1rem;margin-top:1rem}
.metric{display:flex;flex-wrap:wrap;align-items:baseline;gap:.25rem .4rem;min-width:9rem}
.bar{position:relative;display:block;flex-basis:100%;height:.45rem;border-radius:999px;background:var(--color-border,#e5e7eb);overflow:hidden}
.bar__fill{position:absolute;left:0;top:0;bottom:0;background:var(--color-primary);opacity:.85}
.bar__ci{position:absolute;top:0;bottom:0;background:var(--color-primary-soft);box-shadow:inset 0 0 0 1px var(--color-primary)}
.subhead{font-size:1rem;margin:1.5rem 0 .5rem;padding:0 var(--space-5,1.25rem)}
.check{display:block;margin:.15rem 0}
.dash .table th,.dash .table td{padding-left:.7rem;padding-right:.7rem}
.dash .table th{white-space:normal}
.dash .slice .table td{white-space:normal;min-width:8rem}
.slice{margin-top:.75rem}.slice summary{cursor:pointer;font-weight:600;padding:.4rem var(--space-5,1.25rem)}
.table th[scope=row]{font-weight:600;white-space:nowrap}
"""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{esc(title)}</title>
<style>{css}{extra_css}</style>
</head>
<body>
<main class="page dash" id="main">
<div class="page__header"><div>
<h1>{esc(title)}</h1>
<p class="page__subtitle">Generated {esc(data["generated_at"])} from {esc(data["root"])}. Every number is re-computed by the skill's scorer from raw run artifacts.</p>
<nav class="tabs" aria-label="Sections">{nav}</nav>
</div></div>
<div class="stack stack--lg">
{"".join(alerts)}
<section class="grid grid--quad" aria-label="Totals">{cards}</section>
{body}
</div>
</main>
</body>
</html>
"""


# ---------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="directory to scan for artifacts")
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument("--title", default="AI security effectiveness")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any artifacts are invalid")
    parser.add_argument("--serve", action="store_true", help="serve the dashboard on 127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    if not args.root.is_dir():
        print(f"ERROR: {args.root} is not a directory", file=sys.stderr)
        return 2
    data = build_data(args.root.resolve())
    data["root"] = redact(str(args.root))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "dashboard.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (args.out / "index.html").write_text(render_html(data, args.title), encoding="utf-8")
    totals = data["totals"]
    print(
        f"dashboard: {totals['apps']} app(s), {totals['runs_scored']} scored run(s), "
        f"{totals['runs_excluded']} excluded, {totals['invalid_directories']} invalid -> "
        f"{args.out / 'index.html'}"
    )
    for item in data["problems"]:
        for problem in item["problems"]:
            print(f"  invalid {item['dir']}: {problem}", file=sys.stderr)
    if args.serve:
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(args.out))
        with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            print(f"serving http://127.0.0.1:{args.port}/ (Ctrl+C to stop)")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 1 if args.strict and data["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
