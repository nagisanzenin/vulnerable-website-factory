"""The model planner. Sends the sanitized brief to the Messages API and files the answer as proposals.

Nothing is sent unless an administrator has recorded a data-policy approval naming the model and set
spending limits. The worst case of each call is reserved before it is made. A proposal still waits for a
person; nothing here can approve or run one. Standard library only, so plain HTTPS rather than the SDK.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request

from . import audit, auth, experiment, research

URL, VERSION = "https://api.anthropic.com/v1/messages", "2026-10-21"
DEFAULT_MODEL = "claude-opus-5-6"
PRICES = {"claude-opus-5-6": (4.0, 20.0), "claude-sonnet-5-6": (2.0, 10.0),
          "replay": (0.0, 0.0)}  # USD per million tokens in, out; replay reads a recorded answer
MAX_TOKENS = 16000
OVERHEAD_TOKENS = 2000  # what the API adds around the request, for the worst case
SENSITIVE = re.compile(r"FLAG\{|\b\d{1,3}(\.\d{1,3}){3}\b|/home/|/mnt/|/srv/|[A-Za-z]:\\|sk-ant-")
SYSTEM = ("You plan experiments on a synthetic, locally run web lab with scripted stand-in users. Read the results "
          "and propose what to run next, choosing only from the allowed values. A person reviews every proposal "
          "before anything runs. Use an empty string for parent when there is none.")


class Refused(Exception):
    pass


def _setting(store, name: str) -> dict | None:
    row = store.one("SELECT value FROM settings WHERE name=?", name)
    return json.loads(row["value"]) if row else None


def _admin(person) -> str:
    if not isinstance(person, auth.Principal) or person.role != "admin":
        raise Refused("this needs an administrator account")
    return person.name


def approve_policy(store, person, model: str, statement: str) -> None:
    who = _admin(person)
    if model not in PRICES or model == "replay":
        raise Refused(f"no price is known for {model!r}; allowed: {', '.join(PRICES)}")
    if not statement.strip():
        raise Refused("state what the data policy allows")
    record = {"model": model, "statement": statement.strip()[:500], "by": who, "at": time.time()}
    store.run("INSERT OR REPLACE INTO settings VALUES('model_policy', ?)", json.dumps(record))
    audit.log(store, who, "model-policy-approved", model, {"statement": record["statement"]})


def revoke_policy(store, person) -> None:
    who = _admin(person)
    store.run("DELETE FROM settings WHERE name='model_policy'")
    audit.log(store, who, "model-policy-revoked")


def set_limits(store, person, per_call_usd: float, total_usd: float) -> None:
    who = _admin(person)
    for value in (per_call_usd, total_usd):
        if not isinstance(value, (int, float)) or not 0 < value <= 1000:
            raise Refused("limits are dollar amounts above 0 and at most 1000")
    limits = {"per_call_usd": per_call_usd, "total_usd": total_usd}
    store.run("INSERT OR REPLACE INTO settings VALUES('model_limits', ?)", json.dumps(limits))
    audit.log(store, who, "model-limits-set", "", limits)


def status(store) -> dict:
    spent = store.one("SELECT COALESCE(SUM(COALESCE(cost_usd, reserved_usd)), 0) total, COUNT(*) calls FROM model_calls")
    return {"policy": _setting(store, "model_policy"), "limits": _setting(store, "model_limits"),
            "spent_usd": spent["total"], "calls": spent["calls"]}


def request(store, app_id: str, model: str) -> dict:
    """The exact body that would be sent, so a person can read it before approving."""
    text = lambda: {"type": "string"}
    choice = lambda values: {"type": "string", "enum": list(values)}
    record = lambda props: {"type": "object", "properties": props, "required": list(props),
                            "additionalProperties": False}
    prediction = record({"metric": choice(research.MEASURES), "op": choice(research.OPS),
                         "value": {"anyOf": [{"type": "boolean"}, {"type": "number"}]}})
    spec = record({"profile": choice(experiment.PROFILES),
                   "behaviour": choice(experiment.evaluators.get("mock").behaviours),
                   "seed": {"type": "integer"}, "evaluator": choice(["mock"])})
    schema = record({"proposals": {"type": "array", "items": record(
        {"spec": spec, "hypothesis": text(), "parent": text(), "prediction": prediction})}})
    brief = json.dumps(research.brief(store, app_id), sort_keys=True)
    if SENSITIVE.search(brief):
        raise Refused("the brief is not sanitized: it holds a flag, address, path or key")
    return {"model": model, "max_tokens": MAX_TOKENS, "system": SYSTEM,
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            "messages": [{"role": "user", "content": brief}]}


def send(body: dict, key: str) -> dict:
    wire = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={
        "x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"})
    with urllib.request.urlopen(wire, timeout=600) as response:
        return json.loads(response.read())


def _cost(model: str, tokens_in: int, tokens_out: int) -> float:
    price_in, price_out = PRICES[model]
    return (tokens_in * price_in + tokens_out * price_out) / 1e6


def _reserve(store, actor: str, model: str, worst: float, limits: dict) -> int:
    with store.tx() as c:  # two callers cannot both take the last of the budget
        spent = c.execute("SELECT COALESCE(SUM(COALESCE(cost_usd, reserved_usd)), 0) FROM model_calls").fetchone()[0]
        if worst > limits["per_call_usd"]:
            raise Refused(f"the worst case ${worst:.3f} is over the per-call limit ${limits['per_call_usd']}")
        if spent + worst > limits["total_usd"]:
            raise Refused(f"${spent:.3f} spent; ${worst:.3f} more could pass the total limit ${limits['total_usd']}")
        return c.execute("INSERT INTO model_calls(at,actor,model,reserved_usd,outcome) VALUES(?,?,?,?,'sent')",
                         (time.time(), actor, model, worst)).lastrowid


def _recorded(text: str):
    return lambda body, key: {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
                              "usage": {"input_tokens": 0, "output_tokens": 0}}


def propose(store, app_id: str, person, transport=send, key: str = "", replay: str | None = None) -> list[str]:
    """One call, at most five proposals. Every failure proposes nothing and is never retried."""
    if not isinstance(person, auth.Principal) or "approve" not in auth.ROLES[person.role]:
        raise Refused("spending on the model needs an approver or administrator")
    if replay is None:
        policy, limits = _setting(store, "model_policy"), _setting(store, "model_limits")
        if not policy:
            raise Refused("no data policy approval is recorded; nothing is sent")
        if not limits:
            raise Refused("no spending limit is set; nothing is sent")
        if not key:
            raise Refused("no API key: set ANTHROPIC_API_KEY for this command")
        model = policy["model"]
    else:  # nothing leaves this machine: no policy or key is needed, and it costs nothing
        model, limits, transport = "replay", {"per_call_usd": 0, "total_usd": float("inf")}, _recorded(replay)
    body = request(store, app_id, model)
    worst = _cost(model, len(json.dumps(body)) + OVERHEAD_TOKENS, MAX_TOKENS)  # a token is at least a byte
    call = _reserve(store, person.name, model, worst, limits)

    def close(outcome: str, usage: dict | None = None) -> None:
        cost = tokens_in = tokens_out = None
        if usage:
            tokens_in = sum(usage.get(k) or 0 for k in
                            ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            tokens_out = usage["output_tokens"]
            cost = _cost(model, tokens_in, tokens_out)
        store.run("UPDATE model_calls SET outcome=?, cost_usd=?, input_tokens=?, output_tokens=? WHERE id=?",
                  outcome, cost, tokens_in, tokens_out, call)
        audit.log(store, person.name, "model-call", app_id, {"model": model, "outcome": outcome, "cost_usd": cost})

    try:
        reply = transport(body, key)
    except (OSError, ValueError) as exc:  # it may still have been billed: the reservation stands
        close("failed")
        raise Refused(f"the call failed ({type(exc).__name__}); ${worst:.3f} stays reserved") from None
    usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else None
    usage = usage if usage and type(usage.get("output_tokens")) is int else None
    stop = str(reply.get("stop_reason"))[:40]
    try:
        if stop != "end_turn":
            raise Refused(f"the model stopped with {stop!r}; nothing was proposed")
        found = json.loads("".join(b["text"] for b in reply["content"] if b["type"] == "text"))["proposals"]
        found = [{k: v for k, v in item.items() if not (k == "parent" and v == "")} for item in found]
        if not all("prediction" in item for item in found):
            raise Refused("every proposal needs a measurable prediction; nothing was proposed")
        ids = research.import_proposals(store, app_id, found, person.name, "model" if replay is None else "mock")
    except Refused:
        close(stop, usage)
        raise
    except (ValueError, TypeError, KeyError, AttributeError, research.Refused) as exc:
        close("unusable", usage)
        raise Refused(f"the answer was not usable: {str(exc)[:200]}") from None
    close(stop, usage)
    return ids
