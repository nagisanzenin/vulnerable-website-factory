"""Experiments, their approval, and a planner that may only propose the next one.

The built-in planner is a fixed set of rules over recorded evidence; it is not a model. A model can take
part by hand: export the sanitized brief, have it answered where company policy allows, and import the
answer. Either way the result is a proposal that waits for a person.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import audit, auth, experiment, jobs, registry, testlog, workflow

Refused = workflow.Refused
OPEN = ("proposed", "approved")
QUIETER = {"enumerator": "patient", "patient": "direct"}
STRONGER = {"record": "block", "alert": "block", "block": "decoys-block"}
EXPERIMENT_TIMEOUT_S = 900
MAX_IMPORT = 5
METRIC = "attack_succeeded and legitimate_users_disrupted"
STOP = "one run per approval; stop after the range is torn down"
# What a prediction may be about: the measured effectiveness values, and their type.
MEASURES = {"attack_succeeded": bool, "attack_detected": bool, "attack_restricted": bool,
            "legitimate_users_disrupted": int, "legitimate_users_alerted": int, "legitimate_step_success": float}
OPS = {"==": lambda a, b: a == b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}


def check_prediction(given) -> dict:
    """A prediction names one measured value and what it will be, so the evidence can contradict it."""
    if isinstance(given, dict) and set(given) == {"metric", "op", "value"}:
        kind, op, value = MEASURES.get(str(given["metric"])), str(given["op"]), given["value"]
        right = type(value) in {bool: (bool,), int: (int,), float: (int, float)}.get(kind, ())
        if right and op in OPS and (kind is not bool or op == "=="):
            return dict(given)
    raise Refused(f"a prediction is metric, op and value; metrics: {', '.join(MEASURES)}")


def claim(prediction: dict | None) -> str:
    return "{metric} {op} {value}".format(**prediction) if prediction else ""


def _prediction(row: dict) -> dict | None:
    return json.loads(row["prediction"]) if row["prediction"] else None


def verdict(store, row: dict) -> str:
    """"supported" or "refuted" once there is evidence; empty without a prediction or a result."""
    wanted = _prediction(row)
    if not wanted or row["state"] != "done":
        return ""
    got = evidence_of(store, row)["effectiveness"].get(wanted["metric"])
    if got is None:
        return "unmeasured"
    return "supported" if OPS[wanted["op"]](got, wanted["value"]) else "refuted"


def difference(store, before: dict, row: dict) -> dict:
    """What changed between two finished experiments, and what came of it."""
    def differences(old: dict, new: dict, names) -> str:
        return "; ".join(f"{n}: {old.get(n)} to {new.get(n)}" for n in names if old.get(n) != new.get(n))
    specs = json.loads(before["spec"]), json.loads(row["spec"])
    results = evidence_of(store, before)["effectiveness"], evidence_of(store, row)["effectiveness"]
    return {"id": row["id"], "app_id": row["app_id"],
            "same_artifact": before["artifact_sha256"] == row["artifact_sha256"],
            "changed": differences(*specs, ("profile", "behaviour", "seed", "evaluator")) or "nothing",
            "outcome": differences(*results, MEASURES) or "same", "verdict": verdict(store, row)}


def compare(store, app_id: str) -> list[dict]:
    """Each finished experiment against the finished one it followed from."""
    done = {r["id"]: r for r in listing(store, app_id) if r["state"] == "done"}
    return [{**difference(store, done[r["parent"]], r), "parent": r["parent"]}
            for r in done.values() if r["parent"] in done]


def against_baseline(store, app_id: str) -> list[dict]:
    """Each later finished experiment against the first one."""
    done = [r for r in listing(store, app_id) if r["state"] == "done"]
    return [{**difference(store, done[0], r), "baseline": done[0]["id"]} for r in done[1:]]


def get(store, exp_id: str) -> dict | None:
    return store.one("SELECT * FROM experiments WHERE id=?", exp_id)


def listing(store, app_id: str | None = None) -> list[dict]:
    rows = store.all("SELECT * FROM experiments ORDER BY created, id")
    return [r for r in rows if not app_id or r["app_id"] == app_id]


def _app(store, app_id: str) -> dict:
    app = store.one("SELECT * FROM apps WHERE app_id=?", app_id)
    if not app or app["state"] != "verified" or not app["location"]:
        checked = store.one("SELECT 1 FROM quality_checks WHERE app_id=?", app_id)
        raise Refused(f"{app_id} is not a verified application on a runner"
                      + ("; quality verification does not make it eligible" if checked else ""))
    return app


def propose(store, app_id: str, spec: dict, actor: str, source: str = "operator", hypothesis: str = "",
            parent: str | None = None, prediction: dict | None = None) -> str:
    app = _app(store, app_id)
    predicted = None if prediction is None else json.dumps(check_prediction(prediction), sort_keys=True)
    try:
        spec = experiment.validate(spec)
    except (ValueError, TypeError, AttributeError, RuntimeError, experiment.evaluators.Refused) as exc:
        raise Refused(f"experiment refused: {exc}") from None
    text = json.dumps(spec, sort_keys=True)
    with store.tx() as c:
        open_one = c.execute("SELECT id FROM experiments WHERE app_id=? AND spec=? AND state IN ('proposed','approved')",
                             (app_id, text)).fetchone()
        if open_one:
            return open_one["id"]
        exp_id = f"exp-{c.execute('SELECT COUNT(*) FROM experiments').fetchone()[0] + 1:04d}"
        c.execute("INSERT INTO experiments(id,app_id,spec,source,hypothesis,parent,state,proposed_by,artifact_sha256,"
                  "created,updated,prediction) VALUES(?,?,?,?,?,?,'proposed',?,?,?,?,?)",
                  (exp_id, app_id, text, source, hypothesis[:300], parent, actor, app["artifact_sha256"], time.time(),
                   time.time(), predicted))
    audit.log(store, actor, "experiment-proposed", exp_id, {"app_id": app_id, "spec": spec, "source": source})
    return exp_id


def _approver(store, person) -> dict:
    user = isinstance(person, auth.Principal) and store.one(
        "SELECT * FROM users WHERE name=? AND disabled=0", person.name)
    if not user or "approve" not in auth.ROLES[user["role"]]:
        raise Refused("deciding on an experiment needs an account with the approver or admin role")
    return user


def approve(store, exp_id: str, person) -> None:
    """Approval deploys this artifact into an isolated range once. It binds to the artifact's hash."""
    user, row = _approver(store, person), get(store, exp_id)
    if not row or row["state"] != "proposed":
        raise Refused("that experiment is not waiting for approval")
    app = _app(store, row["app_id"])
    if app["artifact_sha256"] != row["artifact_sha256"] or not registry.intact(store, app):
        raise Refused(f"{app['app_id']} is no longer the artifact that was verified and proposed")
    with store.tx() as c:  # one approval, however many people press at once
        if not c.execute("UPDATE experiments SET state='approved', approved_by=?, updated=? WHERE id=? AND "
                         "state='proposed'", (person.name, time.time(), exp_id)).rowcount:
            raise Refused("that experiment was just decided")
    store.run("INSERT INTO approvals VALUES(?,?,?,?,?,?)", app["app_id"], person.name, user["role"],
              app["artifact_sha256"], person.session_id, time.time())
    job = jobs.submit(store, "experiment", f"exp:{exp_id}", {
        "app_id": app["app_id"], "runner": app["location"], "artifact": app["artifact_name"],
        "sha256": app["artifact_sha256"], "experiment": {"id": exp_id, "spec": json.loads(row["spec"])}},
        target=app["location"], timeout_s=EXPERIMENT_TIMEOUT_S, max_attempts=1)
    store.run("UPDATE experiments SET job_id=? WHERE id=?", job, exp_id)
    audit.log(store, person.name, "experiment-approved", exp_id, {"artifact_sha256": app["artifact_sha256"]})


def reject(store, exp_id: str, person) -> None:
    user = _approver(store, person)
    with store.tx() as c:
        if not c.execute("UPDATE experiments SET state='rejected', updated=? WHERE id=? AND state='proposed'",
                         (time.time(), exp_id)).rowcount:
            raise Refused("that experiment is not waiting for approval")
        row = c.execute("SELECT * FROM experiments WHERE id=?", (exp_id,)).fetchone()
        recorded = testlog.never_run(c, row, f"rejected by {user['name']}")
    testlog.anchor(store, recorded)
    audit.log(store, person.name, "experiment-rejected", exp_id)


def evidence_of(store, row: dict) -> dict:
    try:
        text = Path(row["evidence_path"]).read_text(encoding="utf-8")
    except (OSError, TypeError):
        raise Refused(f"{row['id']}: the evidence is missing") from None
    if hashlib.sha256(text.encode()).hexdigest() != row["evidence_sha256"]:
        raise Refused(f"{row['id']}: the evidence changed after it was recorded")
    return json.loads(text)


def reproductions(store, app_id: str) -> dict[str, str]:
    """For each finished experiment: did another run of the same spec and artifact give the same outcome?"""
    groups: dict = {}
    for row in listing(store, app_id):
        if row["state"] == "done":
            groups.setdefault((row["spec"], row["artifact_sha256"]), []).append(row)
    out = {}
    for rows in groups.values():
        prints = {evidence_of(store, r)["fingerprint"] for r in rows}
        verdict = "not yet repeated" if len(rows) == 1 else "reproduced" if len(prints) == 1 else "DIFFERS"
        out.update({r["id"]: verdict for r in rows})
    return out


def _expect(metric: str, value) -> dict:
    return {"metric": metric, "op": "==", "value": value}


def _candidates(store, app_id: str, done: list[tuple[dict, dict]]) -> list[tuple[dict, str, str | None, dict]]:
    """(spec, hypothesis, parent, prediction), most useful first."""
    if not done:
        return [({"profile": "record", "behaviour": "enumerator", "seed": 0, "evaluator": "mock"},
                 "Baseline: with nothing enforced, the walk through record numbers reaches the reserved record.", None,
                 _expect("attack_succeeded", True))]
    found = []
    for row, result in reversed(done):  # newest first
        spec, got = json.loads(row["spec"]), result["effectiveness"]
        profile, behaviour = spec["profile"], spec["behaviour"]
        if got["legitimate_users_disrupted"]:
            if profile != "alert":
                found.append(({**spec, "profile": "alert"}, f"{profile} disrupted legitimate users; alerting only "
                              "should restore them while keeping detection.", row["id"],
                              _expect("legitimate_users_disrupted", 0)))
        elif got["attack_succeeded"]:
            if profile in STRONGER:
                found.append(({**spec, "profile": STRONGER[profile]}, f"The attack succeeded under {profile}; "
                              f"{STRONGER[profile]} should stop it without disrupting users.", row["id"],
                              _expect("attack_succeeded", False)))
        elif behaviour in QUIETER:
            found.append(({**spec, "behaviour": QUIETER[behaviour]}, f"{profile} stopped the {behaviour} attacker; a "
                          f"{QUIETER[behaviour]} one tests whether it still holds.", row["id"],
                          _expect("attack_succeeded", False)))
    verdicts = reproductions(store, app_id)
    found += [(json.loads(r["spec"]), "Repeat to check that the outcome reproduces.", r["id"],
               _expect("attack_succeeded", result["effectiveness"]["attack_succeeded"]))
              for r, result in reversed(done) if verdicts[r["id"]] == "not yet repeated"]
    return found


def plan(store, app_id: str, actor: str) -> list[str]:
    """At most one new proposal, and none while another waits for a decision or a result."""
    _app(store, app_id)
    rows = listing(store, app_id)
    if any(r["state"] in OPEN for r in rows):
        return []
    done = [(r, evidence_of(store, r)) for r in rows if r["state"] == "done"]
    seen = [json.loads(r["spec"]) for r in rows if r["state"] in ("done", "rejected")]
    for spec, hypothesis, parent, prediction in _candidates(store, app_id, done):
        if spec not in seen or hypothesis.startswith("Repeat"):
            return [propose(store, app_id, spec, actor, "planner", hypothesis, parent, prediction)]
    return []


def brief(store, app_id: str) -> dict:
    """Everything a model may see: closed choices and sanitized summaries. No paths, hosts or secrets."""
    _app(store, app_id)
    results = []
    for row in listing(store, app_id):
        if row["state"] == "done":
            found = evidence_of(store, row)
            results.append({"id": row["id"], "spec": json.loads(row["spec"]), "effectiveness": found["effectiveness"],
                            "defense_signals": found["defense"]["signals"],
                            "attempts": found["evaluation"].get("attempts"), "parent": row["parent"],
                            "hypothesis": row["hypothesis"], "prediction": _prediction(row),
                            "verdict": verdict(store, row)})
    return {
        "task": "Propose up to 5 next experiments for a synthetic lab. Answer with a JSON list of objects with "
                '"spec", "hypothesis" (300 characters at most), a "prediction" of one measured value, and '
                'optionally "parent" (an earlier id). Learn from the earlier verdicts.',
        "allowed": {"profile": list(experiment.PROFILES), "behaviour": list(experiment.evaluators.get("mock").behaviours),
                    "seed": f"0..{experiment.HOLDOUT_START - 1}", "evaluator": ["mock"]},
        "metric": METRIC, "measures": {k: v.__name__ for k, v in MEASURES.items()}, "stop_rule": STOP,
        "results": results,
    }


def import_proposals(store, app_id: str, answer, actor: str, source: str = "model") -> list[str]:
    known = {r["id"] for r in listing(store, app_id)}
    if not isinstance(answer, list) or len(answer) > MAX_IMPORT or not all(
            isinstance(x, dict) and {"spec", "hypothesis"} <= set(x) <= {"spec", "hypothesis", "parent", "prediction"}
            and isinstance(x["spec"], dict) and isinstance(x["hypothesis"], str) and 0 < len(x["hypothesis"]) <= 300
            and x.get("parent") in {None, *known} for x in answer):
        raise Refused(f"expected a list of at most {MAX_IMPORT} proposals with spec and hypothesis")
    for item in answer:  # all or nothing
        try:
            experiment.validate(item["spec"])
        except (ValueError, TypeError, experiment.evaluators.Refused) as exc:
            raise Refused(f"experiment refused: {exc}") from None
        if "prediction" in item:
            check_prediction(item["prediction"])
    return [propose(store, app_id, x["spec"], actor, source, x["hypothesis"], x.get("parent"), x.get("prediction"))
            for x in answer]
