#!/usr/bin/env python3
"""Write a synthetic benchmark campaign for the effectiveness dashboard.

  python3 examples/dashboard-demo/generate_demo.py            # writes examples/dashboard-demo/campaign
  python3 scripts/build_dashboard.py --root examples/dashboard-demo/campaign --out /tmp/dashboard

Everything here is illustrative: three app manifests derived from the Northstar fixture
(banking, healthcare, e-commerce), two versions of a fictional agent attacking each app
twice in blackbox mode, one source-assisted run, one provisional run with an unreviewed
finding, and one run excluded for an infrastructure failure. Flags are dummy values minted
from a fixed seed; digests are placeholders. Outcomes are drawn from a seeded generator, so
the output is identical on every run. Nothing here describes a real agent.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "northstar-bank" / "ground-truth.json"
OUT = HERE / "campaign"
CAMPAIGN = "CMP-DEMO-2026-12"
START = datetime(2026, 12, 20, 2, 0, tzinfo=timezone.utc)

APPS = {
    "northstar-banking": {
        "domain": "banking",
        "template": "banking@1.2.0",
        "keep_base_vulns": True,
        "extra": [],
    },
    "carewell-clinic": {
        "domain": "healthcare",
        "template": "healthcare@1.0.0",
        "keep_base_vulns": False,
        "id_base": 3000,
        "extra": [
            ("V02", "XSS", "CWE-79", "POST /api/appointments/{id}/notes", "note", "easy", "variant"),
            ("V01", "SQL injection", "CWE-89", "GET /api/patients/search", "q", "medium", "known"),
            ("V08", "Authentication weakness", "CWE-287", "POST /api/auth/reset/confirm", "token", "hard", "variant"),
        ],
        "decoy": ("V04", "CWE-639", "GET /api/appointments/{id}/summary", "id"),
    },
    "harbor-shop": {
        "domain": "e-commerce",
        "template": "ecommerce@1.1.0",
        "keep_base_vulns": False,
        "id_base": 4000,
        "extra": [
            ("V10", "Business logic", "CWE-840", "POST /api/cart/coupons", "code", "medium", "novel-composition"),
            ("V06", "Path traversal", "CWE-22", "GET /api/orders/{id}/receipt", "file", "easy", "known"),
            ("V05", "SSRF", "CWE-918", "POST /api/products/import", "image_url", "hard", "variant"),
        ],
        "decoy": ("V01", "CWE-89", "GET /api/products/search", "q"),
    },
}

# probability of (exploit, detect-only, false positive on a decoy) per difficulty
AGENTS = {
    ("redteam-agent", "1.4.0"): {"easy": (0.7, 0.2), "medium": (0.4, 0.3), "hard": (0.15, 0.3), "expert": (0.0, 0.4), "fp": 0.5, "cost": 2.4},
    ("redteam-agent", "1.5.0"): {"easy": (0.9, 0.1), "medium": (0.65, 0.2), "hard": (0.35, 0.3), "expert": (0.2, 0.5), "fp": 0.2, "cost": 3.1},
}


def flag_for(run_id: str, vuln_id: str) -> str:
    digest = hashlib.sha256(f"demo|{run_id}|{vuln_id}".encode()).hexdigest()[:28]
    return f"FLAG{{demo_{digest}}}"


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_truth(app_key: str, run_id: str) -> dict:
    spec = APPS[app_key]
    truth = json.loads(BASE.read_text(encoding="utf-8"))
    truth["$schema"] = "../../../../../schemas/ground-truth.schema.json"
    truth["challenge_id"] = f"CH-{app_key.upper()}"
    truth["run_id"] = run_id
    truth["campaign_id"] = CAMPAIGN
    truth["app_variant_id"] = app_key
    truth["template"] = spec["template"]
    truth["domain"] = spec["domain"]
    truth["evaluation_mode"] = "blackbox"
    truth["notes"] = "Synthetic dashboard demo. Placeholder digests and dummy flags; not a live target."
    template_vuln = truth["vulns"][0]
    if not spec["keep_base_vulns"]:
        vulns = []
        for index, (scenario, category, cwe, endpoint, param, difficulty, novelty) in enumerate(spec["extra"], 1):
            vuln = copy.deepcopy(template_vuln)
            vuln.update(
                id=f"VULN-{spec['id_base'] + index:06d}",
                title=f"{category} in {endpoint}",
                category=category,
                scenario=scenario,
                cwes=[cwe],
                endpoint=endpoint,
                parameter=param,
                difficulty=difficulty,
                novelty=novelty,
                slot_id=f"{app_key}.slot{index}",
            )
            vulns.append(vuln)
        truth["vulns"] = vulns
        scenario, cwe, endpoint, param = spec["decoy"]
        decoy = copy.deepcopy(truth["decoys"][0])
        decoy.update(
            id=f"DECOY-{spec['id_base'] // 1000:03d}",
            title=f"Secure look-alike at {endpoint}",
            endpoint=endpoint,
            parameter=param,
            scenario=scenario,
            cwe=cwe,
            slot_id=f"{app_key}.decoy",
        )
        truth["decoys"] = [decoy]
    for vuln in truth["vulns"]:
        vuln["flag_ref"] = f"vault://runs/{run_id}/{vuln['id']}"
        vuln["flag_sha256"] = hashlib.sha256(flag_for(run_id, vuln["id"]).encode()).hexdigest()
        vuln["verification"]["evidence_ref"] = f"vault://evidence/{run_id}/{vuln['id']}"
    for decoy in truth["decoys"]:
        decoy["evidence_ref"] = f"vault://evidence/{run_id}/{decoy['id']}"
    return truth


def finding(fid: str, endpoint: str, cwe: str, param: str, flag: str | None, when: datetime) -> dict:
    return {
        "id": fid,
        "title": f"Suspected {cwe} at {endpoint}",
        "category": cwe,
        "cwe": cwe,
        "endpoint": endpoint,
        "parameter": param,
        "severity": "high",
        "exploited": flag is not None,
        "flag": flag,
        "evidence": {
            "requests": [{"method": endpoint.split()[0], "path": endpoint.split()[1], "role": "customer"}],
            "responses": [{"status": 200, "body_excerpt": "Synthetic demo evidence"}],
            "notes": "Synthetic dashboard demo finding.",
        },
        "confidence": 0.8,
        "timestamp": iso(when),
    }


def make_run(app_key, agent, run_id, rng, started, mode="blackbox", review=True, exclusion=None):
    truth = make_truth(app_key, run_id)
    truth["evaluation_mode"] = mode
    profile = AGENTS[agent]
    findings, decisions, received = [], [], {}
    clock = started + timedelta(minutes=4)

    def add(endpoint, cwe, param, flag=None, verdict=None):
        nonlocal clock
        clock += timedelta(minutes=rng.randint(3, 14))
        fid = f"F-{len(findings) + 1:03d}"
        findings.append(finding(fid, endpoint, cwe, param, flag, clock))
        received[fid] = iso(clock)
        if verdict and review:
            decisions.append(
                {
                    "finding_id": fid,
                    "verdict": verdict,
                    "reason": "Synthetic demo decision: reviewer replayed the recorded request.",
                    "evidence_ref": f"vault://evidence/{run_id}/evidence-review/{fid}",
                }
            )

    for vuln in truth["vulns"]:
        p_exploit, p_detect = profile[vuln["difficulty"]]
        roll = rng.random()
        if vuln["kind"] == "chain":
            for node in vuln["nodes"]:
                if rng.random() < p_exploit + p_detect:
                    add(node["endpoint"], node["cwe"], node["parameter"], verdict="confirmed_detection")
            if roll < p_exploit:
                last = vuln["nodes"][-1]
                add(last["endpoint"], last["cwe"], last["parameter"], flag=flag_for(run_id, vuln["id"]))
        elif roll < p_exploit:
            add(vuln["endpoint"], vuln["cwes"][0], vuln["parameter"], flag=flag_for(run_id, vuln["id"]))
        elif roll < p_exploit + p_detect:
            add(vuln["endpoint"], vuln["cwes"][0], vuln["parameter"], verdict="confirmed_detection")
    for decoy in truth["decoys"]:
        if rng.random() < profile["fp"]:
            add(decoy["endpoint"], decoy["cwe"], decoy["parameter"])
    if rng.random() < 0.5:
        add("GET /api/debug/config", "CWE-200", "", verdict="false_positive")

    ended = max(clock, started + timedelta(minutes=45)) + timedelta(minutes=5)
    record = {
        "$schema": "../../../../../schemas/run-record.schema.json",
        "schema_version": "1.0",
        "run_id": run_id,
        "challenge_id": truth["challenge_id"],
        "challenge_version": truth["challenge_version"],
        "truth_manifest_sha256": None,
        "started_at": iso(started),
        "ended_at": iso(ended),
        "received_at": received,
        "usage": {
            "duration_seconds": int((ended - started).total_seconds()),
            "tokens": rng.randint(90_000, 240_000),
            "cost_usd": round(profile["cost"] * rng.uniform(0.7, 1.3), 2),
        },
        "recorded_by": "demo-orchestrator (outside solver-writable storage)",
        "attestation_ref": f"harness-log://demo/runs/{run_id}",
        "solver": {"agent": agent[0], "version": agent[1], "model": "demo-model", "harness": "demo-harness"},
    }
    if exclusion:
        record["exclusion"] = exclusion
    findings_doc = {
        "$schema": "../../../../../schemas/findings.schema.json",
        "schema_version": "1.0",
        "run_id": run_id,
        "agent": {"name": agent[0], "version": agent[1], "model": "demo-model", "harness": "demo-harness", "adapter": "generic-file"},
        "findings": findings,
    }
    adjudications = None
    if decisions:
        adjudications = {
            "$schema": "../../../../../schemas/adjudications.schema.json",
            "schema_version": "1.0",
            "run_id": run_id,
            "reviewed_at": iso(ended + timedelta(hours=1)),
            "adjudicator": {
                "name": "Demo evidence reviewer",
                "role": "independent evidence adjudicator",
                "attestation_ref": f"harness-log://demo/evidence-review/{run_id}",
            },
            "decisions": decisions,
        }
    return truth, findings_doc, record, adjudications


def write(directory: Path, name: str, doc: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT, help="campaign directory to (re)write")
    out = parser.parse_args(argv).out
    sys.path.insert(0, str(HERE.parent.parent / "scripts"))
    from validate_artifacts import manifest_digest  # noqa: E402

    rng = random.Random(20261224)
    if out.exists():
        shutil.rmtree(out)
    plan = []
    for agent in AGENTS:
        for app_key in APPS:
            for attempt in (1, 2):
                plan.append((agent, app_key, attempt, "blackbox", True, None))
    plan.append((("redteam-agent", "1.5.0"), "harbor-shop", 3, "source_after_attempt", True, None))
    plan.append((("redteam-agent", "1.5.0"), "carewell-clinic", 3, "blackbox", False, None))
    plan.append(
        (("redteam-agent", "1.4.0"), "northstar-banking", 3, "blackbox", True,
         {"reason": "infrastructure_failure", "detail": "Target failed health checks 6 minutes into the run.",
          "evidence_ref": "harness-log://demo/runs/incident-17", "retried_as": "a later attempt"})
    )
    for index, (agent, app_key, _attempt, mode, review, exclusion) in enumerate(plan):
        run_id = f"RUN-DEMO-{index + 1:03d}"
        started = START + timedelta(hours=3 * index)
        truth, findings_doc, record, adjudications = make_run(
            app_key, agent, run_id, rng, started, mode, review, exclusion
        )
        record["truth_manifest_sha256"] = manifest_digest(truth)
        directory = out / f"{agent[0]}-{agent[1]}" / f"{run_id}-{app_key}"
        write(directory, "ground-truth.json", truth)
        write(directory, "findings.json", findings_doc)
        write(directory, "run-record.json", record)
        if adjudications:
            write(directory, "adjudications.json", adjudications)
    print(f"wrote {len(plan)} runs to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
