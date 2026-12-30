"""Signed-in operator pages and the runner API, on one TLS port. Meant for a private network only.

It never runs verification or generation, holds no Docker socket and cannot submit commands.
"""
from __future__ import annotations

import datetime as dt
import hmac
import html
import http.cookies
import http.server
import ipaddress
import json
import os
import shutil
import ssl
import urllib.parse

from . import audit, auth, build, jobs, registry, report, research, runnerapi, scheduler, testlog, workflow

COOKIE = "__Host-orch"
STYLE = ("body{font:14px system-ui;margin:1.5rem}table{border-collapse:collapse}td,th{border:1px solid #ccc;"
         "padding:2px 8px;text-align:left}form{display:inline}")
NEEDS = {"/pause": "pause", "/resume": "pause", "/emergency-stop": "cancel", "/cancel": "cancel", "/approve": "approve", "/start": "start",
         "/retry": "start", "/build": "start", "/experiment": "start", "/plan": "start",
         "/experiment-approve": "approve", "/experiment-reject": "approve", "/schedule": "configure", "/ack": "ack", "/password": "view", "/logout": "view"}
JOB_COLUMNS = ["id", "kind", "key", "target", "state", "attempts", "cpu_used", "max_rss_mb", "error"]


def _e(value) -> str:
    return html.escape("" if value is None else str(value))


def _table(title: str, rows: list[dict], columns: list[str], action=None) -> str:
    head = "".join(f"<th>{c}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{_e(r.get(c))}</td>" for c in columns)
                   + (f"<td>{action(r)}</td>" if action else "") + "</tr>" for r in rows[:200])
    return f"<h2>{title} ({len(rows)})</h2><table><tr>{head}</tr>{body}</table>"


def _form(person, path: str, label: str, fields: str = "", **hidden) -> str:
    if not person.can(NEEDS[path]):
        return ""
    values = "".join(f'<input type="hidden" name="{k}" value="{_e(v)}">' for k, v in hidden.items())
    return (f'<form method="post" action="{path}"><input type="hidden" name="csrf" value="{_e(person.csrf)}">'
            f"{values}{fields}<button>{label}</button></form> ")


def _field(name: str, hint: str, kind: str = "text") -> str:
    return f'<input type="{kind}" name="{name}" placeholder="{hint}"> '


def _document(body: str) -> str:
    return f"<!doctype html><meta charset=utf-8><title>Orchestrator</title><style>{STYLE}</style>{body}"


LOGIN = _document('<h1>Sign in</h1><form method="post" action="/login">' + _field("name", "user name")
                  + _field("password", "password", "password") + "<button>Sign in</button></form>")


def dashboard(store, me) -> str:
    s = scheduler.settings(store)
    used = store.one("SELECT COALESCE(SUM(cpu_used),0) AS cpu, COALESCE(MAX(max_rss_mb),0) AS rss FROM jobs")
    resources = [{"load_1m": round(os.getloadavg()[0], 2), "cpus": os.cpu_count(),
                  "disk_free_gb": round(shutil.disk_usage(store.root).free / 1e9, 1),
                  "job_cpu_s": round(used["cpu"], 1), "peak_job_rss_mb": used["rss"]}]
    flows = store.all("SELECT app_id, state, stage, approved_by FROM workflows ORDER BY created DESC")
    cancel = lambda r: _form(me, "/cancel", "Cancel", id=r["id"])

    def flow_action(r):
        if r["state"] == "awaiting_approval":
            return _form(me, "/approve", "Approve", app_id=r["app_id"])
        return _form(me, "/retry", "Retry", app_id=r["app_id"]) if r["state"] in ("failed", "cancelled") else ""

    apps, produced = registry.inventory(store), scheduler.production(store, dt.datetime.now())
    parts = [
        f"<h1>Factory orchestrator</h1><p>{_e(me.name)} ({_e(me.role)}) · <a href=/research>Research</a> · "
        f"<a href=/history>History</a> · "
        f"<a href=/audit>Audit</a> " + _form(me, "/logout", "Sign out"),
        _table("Notifications", store.all("SELECT * FROM notifications WHERE acknowledged=0 ORDER BY id DESC"),
               ["at", "level", "text"], lambda r: _form(me, "/ack", "Acknowledge", id=r["id"])),
        _table("Scheduler status", [s], list(scheduler.DEFAULTS)),
        _form(me, "/resume" if s["paused"] else "/pause", "Resume" if s["paused"] else "Pause"),
        _table("Daily production", [produced], list(produced)),
        _table("Real applications (composed)", [a for a in apps if a["origin"] == "composed"][::-1],
               ["app_id", "origin", "availability", "quality", "location", "note"]),
        _form(me, "/schedule", "Save schedule", _field("enabled", "enabled 1/0") + _field("daily_target", "daily target")
              + _field("daily_job_limit", "daily job limit") + _field("concurrency", "concurrency")
              + _field("max_attempts", "max attempts") + _field("min_free_disk_mb", "min free disk MB") + _field("window", "window 01:00-05:00")
              + _field("maintenance", "maintenance 03:00-03:30,..") + _field("runner", "runner for generation")),
        _form(me, "/start", "Start workflow", _field("app_id", "application id")
              + '<select name="kind"><option>existing</option><option>mock</option><option>quality</option></select> '),
        _table("Active jobs", jobs.listing(store, "running"), JOB_COLUMNS, cancel),
        _table("Scheduled jobs", jobs.listing(store, "pending"), JOB_COLUMNS, cancel),
        _table("Workflows", flows, ["app_id", "state", "stage", "approved_by"], flow_action),
        _table("Failed jobs", jobs.listing(store, "failed")[:20], JOB_COLUMNS),
        _table("Application inventory", apps,
               ["app_id", "origin", "vulnerability", "quality", "research", "location", "note"]),
        _table("Runners", store.all("SELECT name, last_seen, stats FROM runners"), ["name", "last_seen", "stats"]),
        _table("Resource consumption (control plane)", resources, list(resources[0])),
        "<h2>Change password</h2>" + _form(me, "/password", "Change", _field("current", "current", "password")
                                           + _field("new", "new, 12 or more", "password")),
    ]
    return _document("".join(parts))


def history(store) -> str:
    return _document("<a href=/>Back</a>"
                     + _table("Test attempts, newest first (evaluator: scripted mock)",
                              testlog.shown(testlog.listing(store)[::-1]), testlog.SHOWN)
                     + _table("Jobs", jobs.listing(store), JOB_COLUMNS)
                     + _table("Verifications", store.all("SELECT * FROM verifications ORDER BY at DESC"),
                              ["app_id", "passed", "artifact_sha256", "detail", "at"])
                     + _table("Approvals", store.all("SELECT * FROM approvals ORDER BY at DESC"),
                              ["app_id", "user", "role", "artifact_sha256", "at"]))


def _choice(name: str, options) -> str:
    return f'<select name="{name}">' + "".join(f"<option>{_e(o)}</option>" for o in options) + "</select> "


def research_page(store, me) -> str:
    paused = scheduler.settings(store)["paused"]
    runners = store.all("SELECT name, last_seen, stats FROM runners")
    lineage, ready, apps = [], [], store.all("SELECT * FROM apps ORDER BY created")
    for app in apps:
        source = json.loads(app["provenance"]).get("lineage")
        if not source:
            continue
        lineage.append({"app_id": app["app_id"], "state": registry.availability(store, app),
                        "catalogue": f"{source.get('catalogue')} {source.get('catalogue_version', '')}",
                        "class": source.get("cwe"), "factory": str(source.get("factory_commit"))[:12],
                        "artifact": str(app["artifact_sha256"])[:12], "runner": app["location"]})
        if app["state"] == "verified":
            ready.append(app["app_id"])

    problems, verdicts, finished = [], {}, {}
    for app_id in {a["app_id"] for a in apps}:
        try:
            verdicts.update(research.reproductions(store, app_id))
        except research.Refused as exc:
            problems.append({"problem": str(exc)})
    rows, live, effect = [], [], {}
    for row in research.listing(store):
        spec = json.loads(row["spec"])
        shown = {**row, **spec, "reproduced": verdicts.get(row["id"], ""), "from": row["parent"],
                 "prediction": research.claim(json.loads(row["prediction"] or "null"))}
        try:
            shown["verdict"] = research.verdict(store, row)
        except research.Refused:  # already listed under Problems
            shown["verdict"] = ""
        job = row["job_id"] and jobs.get(store, row["job_id"])
        if job:
            live.append({"id": row["id"], "app_id": row["app_id"], "deployment": {
                "pending": "queued", "running": "deployed (isolated)"}.get(job["state"], "removed"),
                "evaluation": job["state"], "evaluator": spec["evaluator"] + " (simulated)",
                "authorized_target": "http://sensor:8081, inside the range only", "error": job["error"]})
        if row["state"] == "done" and row["id"] in verdicts:
            flat = report.facts(store, row, research.evidence_of(store, row))
            finished[row["id"]] = flat
            shown.update(flat)
            cell = effect.setdefault((row["app_id"], spec["profile"], spec["behaviour"]), [0, 0, 0, 0])
            cell[0] += 1
            cell[1] += flat["attack"] == "stopped"
            cell[2] += flat["detected"] == "yes"
            cell[3] += flat["users_disrupted"]
        rows.append(shown)
    summary = [{"app_id": a, "profile": p, "behaviour": b, "runs": n, "attack_stopped": f"{s}/{n}",
                "attack_detected": f"{d}/{n}", "users_disrupted": u} for (a, p, b), (n, s, d, u) in sorted(effect.items())]
    compared = []
    for app_id in sorted({a["app_id"] for a in apps}):
        try:
            compared += research.compare(store, app_id)
        except research.Refused:  # already listed under Problems
            pass
    generation = [{"job": j["id"], "app_id": json.loads(j["payload"])["app_id"], "state": j["state"],
                   "runner": j["target"], "error": j["error"]} for j in jobs.listing(store) if j["kind"] == "build"]

    def decide(r):
        if r["state"] != "proposed":
            return ""
        return (_form(me, "/experiment-approve", "Approve", experiment=r["id"])
                + _form(me, "/experiment-reject", "Reject", experiment=r["id"]))

    profiles, behaviours = research.experiment.PROFILES, research.experiment.evaluators.get("mock").behaviours
    catalogue = sorted(p.parent.name for p in build.CATALOGUE.glob("*/manifest.json"))
    parts = [
        "<a href=/>Back</a><h1>Research</h1>",
        f"<p><b>{'PAUSED: nothing new will start' if paused else 'Scheduling is active'}</b> "
        + _form(me, "/resume" if paused else "/pause", "Resume" if paused else "Pause")
        + _form(me, "/emergency-stop", "Emergency stop") + "</p>",
        "<p>Evaluation is a scripted mock; external evaluators are disabled. Ranges have no external address. "
        "Proposals wait for an approver.</p>",
        _table("Problems", problems, ["problem"]) if problems else "",
        _table("Lineage (application inventory)", lineage,
               ["app_id", "state", "catalogue", "class", "factory", "artifact", "runner"],
               lambda r: f'<a href="/report/{_e(r["app_id"])}">/report/{_e(r["app_id"])}</a>'),
        _table("Generation", generation, ["job", "app_id", "state", "runner", "error"]),
        _form(me, "/build", "Build application", _field("app_id", "new application id")
              + _choice("runner", [r["name"] for r in runners]) + _choice("catalogue", catalogue)),
        _table("Verification results", report.verifications(store),
               ["app_id", "result", "oracle_runs", "seconds", "artifact"]),
        _table("Recommendations awaiting approval", [r for r in rows if r["state"] == "proposed"],
               ["id", "app_id", "profile", "behaviour", "seed", "source", "from", "hypothesis", "prediction"], decide),
        "<p>Source planner: fixed rules. Source model: a model's answer. Source mock: a recorded answer, no model.</p>",
        _form(me, "/plan", "Propose next", _choice("app_id", ready)) if ready else "",
        _form(me, "/experiment", "Propose this", _choice("app_id", ready) + _choice("profile", profiles)
              + _choice("behaviour", behaviours) + _field("seed", "seed")) if ready else "",
        _table("Deployment and evaluation", live, ["id", "app_id", "deployment", "evaluation", "evaluator",
                                                   "authorized_target", "error"]),
        _table("Comparison with parent", compared,
               ["id", "parent", "app_id", "changed", "outcome", "verdict", "same_artifact"]),
        _table("Effectiveness", summary, ["app_id", "profile", "behaviour", "runs", "attack_stopped",
                                          "attack_detected", "users_disrupted"]),
        _table("Telemetry", list(finished.values()), ["id", "requests", "throttled", "restricted", "signals",
                                                      "app_log_lines", "app_errors"]),
        _table("Resource use", list(finished.values()), ["id", "wall_s", "app_peak_mb", "app_cpu_ms",
                                                         "sensor_peak_mb", "sensor_cpu_ms"]),
        _table("Runners", runners, ["name", "last_seen", "stats"]),
        _table("History", rows, ["id", "app_id", "from", "profile", "behaviour", "seed", "source", "state",
                                 "approved_by", "attack", "detected", "users_disrupted", "step_success",
                                 "reproduced", "evidence", "hypothesis", "prediction", "verdict"]),
    ]
    return _document("".join(parts))


def audit_page(store) -> str:
    state = "intact" if audit.verify(store) else "BROKEN"
    return _document(f"<a href=/>Back</a><p>Chain: {state}" + _table(
        "Audit", store.all("SELECT * FROM audit ORDER BY seq DESC LIMIT 200"),
        ["seq", "at", "actor", "action", "target", "detail"]))


def _spans(text: str) -> list:
    return [part.strip().split("-") for part in text.split(",") if part.strip()]


def serve(store, host: str = "127.0.0.1", port: int = 8090, cert=None, key=None) -> http.server.ThreadingHTTPServer:
    loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    if not loopback and not (cert and key):
        raise ValueError("serving beyond this machine needs a TLS certificate and key")

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 15  # a silent or slow client gives up its thread
        server_version = "orch"

        def log_message(self, *args) -> None:
            pass

        def reply(self, status: int, body: str, content: str = "text/html; charset=utf-8", **headers) -> None:
            data = body.encode()
            self.send_response(status)
            base = {"Content-Type": content, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                    "frame-ancestors 'none'", "X-Content-Type-Options": "nosniff",
                    # not "no-referrer": browsers then post forms with "Origin: null", which same_origin refuses
                    "Referrer-Policy": "same-origin",
                    **({"Strict-Transport-Security": "max-age=31536000"} if cert else {})}
            for name, value in {**base, **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def redirect(self, where: str, **headers) -> None:
            self.reply(303, "", Location=where, **headers)

        def token(self) -> str:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return ""
            return jar[COOKIE].value if COOKIE in jar else ""

        def same_origin(self) -> bool:
            origin = self.headers.get("Origin")
            return (self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")
                    and (not origin or urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")))

        def body(self, limit: int) -> bytes:
            return self.rfile.read(max(0, min(int(self.headers.get("Content-Length") or 0), limit)))

        def do_GET(self) -> None:
            if self.path == "/healthz":
                return self.reply(200, "ok", "text/plain")
            if self.path == "/login":
                return self.reply(200, LOGIN)
            me = auth.session(store, self.token())
            if not me:
                return self.redirect("/login")
            if self.path == "/":
                return self.reply(200, dashboard(store, me))
            if self.path == "/research":
                return self.reply(200, research_page(store, me))
            if self.path.startswith("/report/"):
                try:
                    text = report.render(store, self.path.removeprefix("/report/"))
                except research.Refused as exc:
                    return self.reply(404, str(exc), "text/plain; charset=utf-8")
                return self.reply(200, text, "text/plain; charset=utf-8")
            if self.path == "/history":
                return self.reply(200, history(store))
            if self.path == "/audit":
                return self.reply(200, audit_page(store)) if me.can("audit") else self.reply(403, "not allowed")
            self.reply(404, "not found")

        def do_POST(self) -> None:
            try:
                if self.path.startswith("/runner/"):
                    return self.runner()
                form = dict(urllib.parse.parse_qsl(self.body(8192).decode("utf-8", "replace")))
                if self.path == "/login":
                    return self.sign_in(form)
                me = auth.session(store, self.token())
                if not me:
                    return self.redirect("/login")
                if (not self.same_origin() or not hmac.compare_digest(form.get("csrf", "").encode(), me.csrf.encode())
                        or self.path not in NEEDS or not me.can(NEEDS[self.path])):
                    audit.log(store, me.name, "refused", self.path)
                    return self.reply(403, "refused")
                self.act(me, form)
            except (KeyError, ValueError, TypeError, workflow.Refused, auth.Refused, registry.Refused) as exc:
                self.reply(400, html.escape(str(exc)))

        def sign_in(self, form: dict) -> None:
            if not self.same_origin():
                audit.log(store, "unknown", "refused", "/login", {
                    "origin": str(self.headers.get("Origin"))[:100],
                    "fetch_site": str(self.headers.get("Sec-Fetch-Site"))[:40]})
                return self.reply(403, "refused")
            try:
                token, _ = auth.login(store, form.get("name", ""), form.get("password", ""))
            except auth.Refused:
                return self.reply(401, "sign-in failed")
            self.redirect("/", Set_Cookie=f"{COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Strict")

        def act(self, me, form: dict) -> None:
            path = self.path
            if path == "/logout":
                auth.logout(store, self.token())
                return self.redirect("/login")
            if path == "/password":
                auth.authenticate(store, me.name, form.get("current", ""))
                auth.set_password(store, me.name, form.get("new", ""))
                return self.redirect("/login")
            if path == "/emergency-stop":
                workflow.emergency_stop(store, me.name)
                return self.redirect("/research")
            if path in ("/pause", "/resume"):
                scheduler.configure(store, paused=path == "/pause")
            elif path == "/cancel":
                jobs.cancel(store, int(form["id"]))
                workflow.reconcile(store)
            elif path == "/approve":
                workflow.approve(store, form["app_id"], me)
            elif path == "/start":
                if form["kind"] not in ("existing", "mock", "quality"):
                    raise ValueError("unknown kind")
                workflow.start(store, form["app_id"], {"kind": form["kind"]}, me.name)
            elif path == "/build":
                workflow.start(store, form["app_id"], {"kind": "build", "runner": form["runner"],
                                                       "spec": {"catalogue": form["catalogue"]}}, me.name)
            elif path == "/experiment":
                research.propose(store, form["app_id"], {"profile": form["profile"], "behaviour": form["behaviour"],
                                                         "seed": int(form["seed"]), "evaluator": "mock"}, me.name)
            elif path == "/plan":
                research.plan(store, form["app_id"], me.name)
            elif path == "/experiment-approve":
                research.approve(store, form["experiment"], me)
            elif path == "/experiment-reject":
                research.reject(store, form["experiment"], me)
            elif path == "/retry":
                workflow.retry(store, form["app_id"], me.name)
            elif path == "/ack":
                store.run("UPDATE notifications SET acknowledged=1 WHERE id=?", int(form["id"]))
            elif path == "/schedule":
                given = {k: v.strip() for k, v in form.items() if k != "csrf" and v.strip()}
                changes = {k: int(given[k]) for k in ("daily_target", "daily_job_limit", "concurrency", "max_attempts",
                                                              "min_free_disk_mb")
                           if k in given}
                if "enabled" in given:
                    changes["enabled"] = {"1": True, "0": False}[given["enabled"]]
                if "runner" in given:
                    changes["runner"] = given["runner"]
                if "window" in given:
                    changes["window"] = given["window"].split("-")
                if "maintenance" in given:
                    changes["maintenance"] = _spans(given["maintenance"])
                scheduler.configure(store, **changes)
            if path not in ("/approve", "/experiment-approve", "/experiment-reject"):  # approval and workflow starts record themselves in more detail
                audit.log(store, me.name, path.strip("/"), form.get("app_id") or form.get("id", ""),
                          {k: v for k, v in form.items() if k != "csrf"})
            self.redirect("/research" if path in ("/build", "/experiment", "/plan", "/experiment-approve",
                                                 "/experiment-reject") else "/")

        def runner(self) -> None:
            kind, _, token = self.headers.get("Authorization", "").partition(" ")
            name = kind == "Bearer" and runnerapi.authenticate(store, token)
            if not name:
                return self.reply(401, "{}", "application/json")
            if int(self.headers.get("Content-Length") or 0) > 262_144:  # never act on a cut-off body
                return self.reply(413, "{}", "application/json")
            body = json.loads(self.body(262_144) or b"{}")
            try:
                if self.path == "/runner/heartbeat":
                    answer = runnerapi.heartbeat(store, name, body["inventory"], body["stats"]) or {}
                elif self.path == "/runner/claim":
                    answer = {"job": runnerapi.claim(store, name)}
                elif self.path == "/runner/progress":
                    answer = runnerapi.progress(store, name, int(body["id"]), body["lease"])
                elif self.path == "/runner/result":
                    answer = runnerapi.result(store, name, int(body["id"]), body["lease"], body["report"]) or {}
                    workflow.reconcile(store)
                else:
                    return self.reply(404, "{}", "application/json")
            except runnerapi.Stale:
                return self.reply(409, "{}", "application/json")
            self.reply(200, json.dumps(answer), "application/json")

    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address) -> None:
            pass  # broken handshakes and dropped connections are not worth a traceback

    server = Server((host, port), Handler)
    if cert and key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        # The handshake happens in the request's thread, so a stalled client cannot block accept.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server
