"""Workflows with a verification gate and an authenticated approval gate.

mock:     plan, generate, verify, register, [approval], evaluate, collect, archive   (all local, harmless)
existing: verify on a runner,               [approval], evaluate, collect, archive   (evaluation is a mock)
quality:  quality gate on a runner, stop    (says nothing about vulnerabilities and never leads to an experiment)
generate: generate on a runner (mock only), register a candidate, stop
compose:  a real application: compose, build and quality gate on a runner in one job, then registered as a
          candidate or quarantined. It is not a vulnerability verification and never leads to an experiment.

There is no deploy stage: nothing here can publish an application.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import audit, auth, blueprint, build, generate, jobs, ops, registry, research_state, scheduler

STAGES = {"mock": ("plan", "generate", "verify", "register", "evaluate", "collect", "archive"),
          "existing": ("verify", "evaluate", "collect", "archive"),
          "generate": ("generate", "register"), "build": ("generate", "register", "verify"),
          "quality": ("quality",), "compose": ("compose",)}
REMOTE = {("existing", "verify"): "verify", ("generate", "generate"): "generate_mock",
          ("build", "generate"): "build", ("build", "verify"): "verify",
          ("quality", "quality"): "quality", ("compose", "compose"): "compose"}
APPROVAL_BEFORE = "evaluate"
VERIFY_TIMEOUT_S = 900
COMPOSE_TIMEOUT_S = 1200  # composing, building and the browser gate


class Refused(Exception):
    pass


def get(store, app_id: str) -> dict | None:
    return store.one("SELECT * FROM workflows WHERE app_id=?", app_id)


def _config(flow: dict) -> dict:
    return {"kind": "mock", **json.loads(flow["config"])}


def _app(store, app_id: str) -> dict | None:
    return store.one("SELECT * FROM apps WHERE app_id=?", app_id)


def _queue(store, app_id: str, stage: str) -> None:
    flow = get(store, app_id)
    config = _config(flow)
    key = f"wf:{app_id}:{int(flow['created'] * 1000)}:{stage}"
    attempts = scheduler.settings(store)["max_attempts"]
    remote = REMOTE.get((config["kind"], stage))
    if remote in ("verify", "quality"):
        app = _app(store, app_id)
        payload = {"app_id": app_id, "runner": app["location"], "artifact": app["artifact_name"],
                   "sha256": registry.reported(store, app["location"], app["artifact_name"])}
        job = jobs.submit(store, remote, key, payload, target=app["location"], timeout_s=VERIFY_TIMEOUT_S,
                          max_attempts=attempts)
    elif remote == "compose":
        payload = {"app_id": app_id, "artifact": app_id, "runner": config["runner"], "blueprint": config["blueprint"]}
        job = jobs.submit(store, remote, key, payload, target=config["runner"], timeout_s=COMPOSE_TIMEOUT_S,
                          max_attempts=attempts)
    elif remote == "build":
        payload = {"app_id": app_id, "runner": config["runner"], "spec": config["spec"]}
        job = jobs.submit(store, remote, key, payload, target=config["runner"], timeout_s=300, max_attempts=attempts)
    elif remote:
        budget = config["spec"]["budget"]
        payload = {"app_id": app_id, "runner": config["runner"], "spec": config["spec"]}
        job = jobs.submit(store, remote, key, payload, target=config["runner"], timeout_s=budget["timeout_s"],
                          memory_mb=budget["memory_mb"], max_attempts=attempts)
    else:
        job = jobs.submit(store, "stage", key, {"app_id": app_id, "stage": stage}, timeout_s=300,
                          max_attempts=attempts)
    store.run("UPDATE workflows SET state='running', stage=?, job_id=?, updated=? WHERE app_id=?",
              stage, job, time.time(), app_id)


def start(store, app_id: str, config: dict | None = None, actor: str = "system") -> None:
    config = {"kind": "mock", **(config or {})}
    old = get(store, app_id)
    # a finished quality check may be repeated: a changed artifact needs a new one
    again = old and old["state"] == "archived" and config["kind"] == _config(old)["kind"] == "quality"
    if not registry.APP_ID.match(app_id) or config["kind"] not in STAGES or (
            old and old["state"] not in ("failed", "cancelled") and not again):
        raise Refused(f"{app_id} is invalid or already has a workflow")
    app = _app(store, app_id)
    if config["kind"] in ("existing", "quality"):
        if not app or app["state"] == "archived" or not app["location"]:
            raise Refused(f"{app_id} must be registered, open and located on a runner")
        if not registry.reported(store, app["location"], app["artifact_name"]):
            raise Refused(f"runner {app['location']} has not recently reported that artifact")
    elif app and not (old and config["kind"] == "mock") and not (
            old and config["kind"] == _config(old)["kind"] == "compose"):
        raise Refused(f"{app_id} is already used")
    if config["kind"] == "compose":
        config["runner"] = config.get("runner") or scheduler.settings(store)["runner"]
        config["blueprint"] = config.get("blueprint") or blueprint.next_unused(scheduler.used(store))
        if not store.one("SELECT 1 FROM runners WHERE name=?", config["runner"]):
            raise Refused("unknown runner")
        if not config["blueprint"]:
            raise Refused("every supported application configuration has been used")
    if config["kind"] in ("generate", "build"):
        try:
            if config["kind"] == "build":
                build.entry(config["spec"])
            else:
                config["spec"] = generate.validate(config["spec"])
        except (KeyError, ValueError, build.Refused) as exc:
            raise Refused(f"generation refused: {exc}") from None
        if not store.one("SELECT 1 FROM runners WHERE name=?", config.get("runner", "")):
            raise Refused("unknown runner")
    store.run("DELETE FROM workflows WHERE app_id=?", app_id)
    store.run("INSERT INTO workflows VALUES(?,?,?,?,?,?,?,?)", app_id, "running", STAGES[config["kind"]][0], None,
              json.dumps(config), None, time.time(), time.time())
    if config["kind"] == "compose":  # the identity and its fingerprint are taken from the start
        if app:
            store.run("UPDATE apps SET state='generating', note='' WHERE app_id=?", app_id)
        else:
            registry._insert(store, app_id, "generating", None, {
                "workflow": "compose", "blueprint": config["blueprint"],
                "fingerprint": blueprint.fingerprint(config["blueprint"])})
    audit.log(store, actor, "workflow-started", app_id, {"kind": config["kind"]})
    _queue(store, app_id, STAGES[config["kind"]][0])


def retry(store, app_id: str, actor: str) -> None:
    flow = get(store, app_id)
    if not flow or flow["state"] not in ("failed", "cancelled"):
        raise Refused("only a failed or cancelled workflow can be retried")
    start(store, app_id, _config(flow), actor)


def approve(store, app_id: str, person: auth.Principal) -> None:
    """Needs a signed-in account whose role, as stored now, may approve. A typed name is not enough."""
    user = isinstance(person, auth.Principal) and store.one(
        "SELECT * FROM users WHERE name=? AND disabled=0", person.name)
    if not user or "approve" not in auth.ROLES[user["role"]]:
        raise Refused("approval needs an account with the approver or admin role")
    flow, app = get(store, app_id), _app(store, app_id)
    if not flow or flow["state"] != "awaiting_approval":
        raise Refused("that workflow is not waiting for approval")
    if not app or not registry.intact(store, app):
        raise Refused(f"{app_id} is no longer the artifact that was verified")
    store.run("INSERT INTO approvals VALUES(?,?,?,?,?,?)", app_id, person.name, user["role"], app["artifact_sha256"],
              person.session_id, time.time())
    store.run("UPDATE workflows SET approved_by=? WHERE app_id=?", person.name, app_id)
    audit.log(store, person.name, "approve", app_id, {"artifact_sha256": app["artifact_sha256"]})
    _queue(store, app_id, APPROVAL_BEFORE)


def emergency_stop(store, actor: str) -> int:
    """Pause, then cancel everything queued or running. Runners hear within a second and remove their containers."""
    scheduler.configure(store, paused=True)
    active = jobs.listing(store, "pending", "running")
    for job in active:
        jobs.cancel(store, job["id"])
    reconcile(store)
    audit.log(store, actor, "emergency-stop", "", {"jobs": [j["id"] for j in active]})
    ops.notify(store, "error", f"emergency stop by {actor}: {len(active)} jobs cancelled, scheduling paused")
    return len(active)


def reconcile(store) -> None:
    """Move every workflow whose current job has ended. Safe to repeat, so a crash loses nothing."""
    research_state.settle(store)
    for flow in store.all("SELECT * FROM workflows WHERE state='running'"):
        app_id, stage, stages = flow["app_id"], flow["stage"], STAGES[_config(flow)["kind"]]
        job = flow["job_id"] and jobs.get(store, flow["job_id"])
        if not job:
            _queue(store, app_id, stage)
            continue
        if job["state"] in ("pending", "running"):
            continue
        if job["state"] != "succeeded":
            if stage == "compose":  # a gate verdict has already set the reason; this covers errors and cancels
                store.run("UPDATE apps SET state='quarantined', note=? WHERE app_id=? AND state='generating'",
                          (job["error"] or job["state"])[:500], app_id)
            store.run("UPDATE workflows SET state=?, updated=? WHERE app_id=?", job["state"], time.time(), app_id)
        elif stage == stages[-1]:
            store.run("UPDATE workflows SET state='archived', updated=? WHERE app_id=?", time.time(), app_id)
        else:
            following = stages[stages.index(stage) + 1]
            if following == APPROVAL_BEFORE:
                store.run("UPDATE workflows SET state='awaiting_approval', updated=? WHERE app_id=?",
                          time.time(), app_id)
                ops.notify(store, "action", f"{app_id} is waiting for approval")
            else:
                _queue(store, app_id, following)


def _write(path: Path, body: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    return path


def run_stage(store, app_id: str, stage: str) -> None:
    """A local stage, run in its own process. Raising or exiting nonzero fails the job."""
    flow = get(store, app_id)
    config, started = _config(flow), time.monotonic()
    app_dir, private = store.artifacts / app_id, store.evidence / app_id
    failed = config.get("mock_fail") == stage
    if stage == "plan":
        _write(store.artifacts / f"{app_id}.plan.json", {"app_id": app_id, "kind": "mock"})
    elif stage == "generate":
        _write(app_dir / "app.json", {"app_id": app_id, "content": "harmless mock"})
    elif stage == "verify":
        digest = registry.tree_hash(app_dir)
        _write(private / "verification.json", {"passed": not failed, "artifact_sha256": digest, "mock": True})
    elif stage == "register" and config["kind"] == "generate":
        report = json.loads(jobs.get(store, _job_of(store, app_id, flow, "generate"))["report"])
        if not _app(store, app_id):
            registry._insert(store, app_id, "candidate", None, {"workflow": "generate", "mock": True,
                                                              "spec": config["spec"]})
        registry.locate(store, app_id, config["runner"], app_id)
        store.run("UPDATE apps SET artifact_sha256=? WHERE app_id=?", report["artifact_sha256"], app_id)
    elif stage == "register" and config["kind"] == "build":
        report = json.loads(jobs.get(store, _job_of(store, app_id, flow, "generate"))["report"])
        if not _app(store, app_id):
            registry._insert(store, app_id, "candidate", None, {"workflow": "build", "lineage": report["lineage"]})
        registry.locate(store, app_id, config["runner"], app_id)
        store.run("UPDATE apps SET artifact_sha256=? WHERE app_id=?", report["artifact_sha256"], app_id)
    elif stage == "register":
        checked = json.loads((private / "verification.json").read_text(encoding="utf-8"))
        if not checked["passed"] or checked["artifact_sha256"] != registry.tree_hash(app_dir):
            raise Refused("not verified, or changed since verification")
        if not _app(store, app_id):  # a retry finds it already there
            registry.register(store, app_id, app_dir, {"workflow": "mock", "mock": True})
        registry.record_verification(store, app_id, True, {"mock": True}, 0.0, checked["artifact_sha256"])
    elif stage == "evaluate":
        app = _app(store, app_id)
        approval = app and store.one("SELECT * FROM approvals WHERE app_id=? AND artifact_sha256=? ORDER BY at DESC",
                                     app_id, app["artifact_sha256"])
        if not approval or not registry.intact(store, app):
            raise Refused("evaluation needs a recorded approval of this exact verified artifact")
        _write(private / "evaluation.json", {"mock": True, "approved_by": approval["user"]})
    elif stage == "collect":
        store.run("INSERT OR REPLACE INTO results VALUES(?,?,?,?,?)", f"{app_id}:mock", app_id, None,
                  str(private / "evaluation.json"), time.time())
        store.campaign(f"{app_id}:mock", planned=1, succeeded=1, failed=0)
    elif stage == "archive":
        _write(private / "summary.json", {"app_id": app_id, "state": "archived", "evaluation": "mock"})
    store.run("INSERT INTO timings VALUES(?,?,?,?)", app_id, stage, round(time.monotonic() - started, 3), time.time())
    if failed:
        raise SystemExit(f"mock failure in {stage}")


def _job_of(store, app_id: str, flow: dict, stage: str) -> int:
    return store.one("SELECT id FROM jobs WHERE key=? AND state='succeeded'",
                     f"wf:{app_id}:{int(flow['created'] * 1000)}:{stage}")["id"]
