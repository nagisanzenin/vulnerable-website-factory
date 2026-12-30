"""python3 -m orch [--data DIR] COMMAND"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import (audit, auth, backup, console, db, jobs, ops, planner_model, preflight, readiness, registry, report,
               research, runner, runnerapi, scheduler, testlog,
               workflow)

DATA = os.environ.get("ORCH_DATA", str(Path.home() / ".local/share/factory-orchestrator"))


def worker(store) -> None:
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    threads: list[threading.Thread] = []
    pruned = None
    while not stopping.is_set():
        now = dt.datetime.now()
        store.run("INSERT OR REPLACE INTO settings VALUES('heartbeat', ?)", json.dumps(time.time()))
        jobs.recover(store)
        workflow.reconcile(store)
        scheduler.tick(store, now)
        if pruned != now.date():
            ops.retention(store, int(os.environ.get("ORCH_RETENTION_DAYS", "30")))
            pruned = now.date()
        threads = [t for t in threads if t.is_alive()]
        if scheduler.may_claim(store, now) and (job := jobs.claim(store, scheduler.settings(store)["concurrency"])):
            threads.append(threading.Thread(target=jobs.run_one, args=(store, job)))
            threads[-1].start()
            continue
        stopping.wait(1)
    for thread in threads:
        thread.join(20)


def password() -> str:
    """Never from the command line, where other users and the shell history would see it."""
    return getpass.getpass("Password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")


def healthy(store) -> bool:
    beat = store.one("SELECT value FROM settings WHERE name='heartbeat'")
    return bool(beat) and time.time() - json.loads(beat["value"]) < 30


def main() -> int:
    parser = argparse.ArgumentParser(prog="orch", description=__doc__)
    parser.add_argument("--data", default=DATA)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("worker", "health", "status", "inventory", "production"):
        sub.add_parser(name)
    c = sub.add_parser("console")
    c.add_argument("--host", default="127.0.0.1")
    c.add_argument("--port", type=int, default=8090)
    c.add_argument("--cert", default=os.environ.get("ORCH_TLS_CERT"))
    c.add_argument("--key", default=os.environ.get("ORCH_TLS_KEY"))
    u = sub.add_parser("user")
    u.add_argument("action", choices=["add", "passwd", "disable", "list"])
    u.add_argument("name", nargs="?")
    u.add_argument("--role", choices=list(auth.ROLES), default="viewer")
    rn = sub.add_parser("runner")
    rn.add_argument("action", choices=["add", "revoke"])
    rn.add_argument("name")
    agent = sub.add_parser("runner-agent", help="on the execution host; needs no data directory")
    agent.add_argument("config", type=Path)
    agent.add_argument("--once", action="store_true")
    swept = sub.add_parser("runner-sweep", help="remove everything a runner left behind")
    swept.add_argument("config", type=Path)
    ready = sub.add_parser("runner-check", help="on the execution host: is it fit to run? runs no lab")
    ready.add_argument("config", type=Path)
    md = sub.add_parser("model", help="the model planner: disabled until policy and limits are recorded")
    md.add_argument("action", choices=["policy", "revoke", "limits", "status", "preview", "propose"])
    md.add_argument("target", nargs="?", help="application id, for preview and propose")
    md.add_argument("--user")
    md.add_argument("--replay", type=Path, help="propose from a recorded answer; nothing is sent")
    md.add_argument("--model", default=planner_model.DEFAULT_MODEL)
    md.add_argument("--statement", help="what the data policy allows, in your words")
    md.add_argument("--per-call-usd", type=float)
    md.add_argument("--total-usd", type=float)
    ap = sub.add_parser("app")
    ap.add_argument("action", choices=["locate"])
    ap.add_argument("app_id")
    ap.add_argument("runner")
    ap.add_argument("artifact")
    reg = sub.add_parser("register-remote")
    reg.add_argument("app_id")
    au = sub.add_parser("audit")
    au.add_argument("action", choices=["verify", "export"])
    sub.add_parser("preflight").add_argument("--running", action="store_true", help="on restart")
    rt = sub.add_parser("retention")
    rt.add_argument("--days", type=int, default=30)
    s = sub.add_parser("schedule")
    s.add_argument("--set", action="append", default=[], metavar="NAME=JSON")
    st = sub.add_parser("stage")
    st.add_argument("app_id")
    st.add_argument("stage")
    start = sub.add_parser("start")
    start.add_argument("app_id")
    start.add_argument("--kind", choices=["mock", "existing", "generate", "build", "quality", "compose"], default="mock")
    start.add_argument("--runner")
    start.add_argument("--spec", type=json.loads)
    a = sub.add_parser("approve")
    a.add_argument("app_id")
    a.add_argument("user")
    rs = sub.add_parser("research", help="propose, decide and summarize experiments")
    rs.add_argument("action", choices=["plan", "propose", "approve", "reject", "list", "brief", "import", "report", "compare"])
    rs.add_argument("target", nargs="?", help="application id, or experiment id for approve and reject")
    rs.add_argument("--spec", type=json.loads)
    rs.add_argument("--user")
    rs.add_argument("--file", type=Path)
    ts = sub.add_parser("tests", help="every test attempt, oldest first, as JSON lines")
    ts.add_argument("app_id", nargs="?")
    sub.add_parser("emergency-stop", help="pause and cancel everything queued or running")
    i = sub.add_parser("import-legacy")
    i.add_argument("registry", type=Path)
    i.add_argument("--root", type=Path, action="append", required=True)
    i.add_argument("--archive", type=Path)
    b = sub.add_parser("backup")
    b.add_argument("destination", type=Path)
    r = sub.add_parser("restore")
    r.add_argument("source", type=Path)
    r.add_argument("destination", type=Path)
    sw = sub.add_parser("swap", help="replace the data folder with a restored copy (services stopped)")
    sw.add_argument("staged", type=Path)
    args = parser.parse_args()
    if args.command == "restore":
        print(backup.restore(args.source, args.destination))
        return 0
    if args.command == "swap":
        print(f"restored; previous data is in {backup.swap(args.staged, Path(args.data))}")
        return 0
    if args.command in ("runner-agent", "runner-sweep"):
        config = json.loads(args.config.read_text(encoding="utf-8"))
        if args.command == "runner-sweep":
            worker_agent = runner.Agent(config)
            worker_agent.work.mkdir(parents=True, exist_ok=True)
            print(worker_agent.sweep())
        elif args.once:
            worker_agent = runner.Agent(config)
            worker_agent.start()
            print(json.dumps({"ran": worker_agent.run_once()}))
        else:
            runner.serve(config)
        return 0
    if args.command == "runner-check":
        result = readiness.check(runner.Agent(json.loads(args.config.read_text(encoding="utf-8"))))
        for item in result["checks"]:
            print(f"{'PASS' if item['ok'] else 'FAIL'} {item['check']}: {item['detail']}")
        print("ready" if result["ready"] else "NOT READY")
        return 0 if result["ready"] else 1
    store = db.Store(args.data)
    if args.command == "model":
        if args.action == "status":
            print(json.dumps(planner_model.status(store), indent=2))
        elif args.action == "preview":
            print(json.dumps(planner_model.request(store, args.target, args.model), indent=2))
        else:
            person = auth.authenticate(store, args.user, password())
            if args.action == "policy":
                planner_model.approve_policy(store, person, args.model, args.statement or "")
            elif args.action == "revoke":
                planner_model.revoke_policy(store, person)
            elif args.action == "limits":
                planner_model.set_limits(store, person, args.per_call_usd, args.total_usd)
            else:
                recorded = args.replay.read_text(encoding="utf-8") if args.replay else None
                print(json.dumps(planner_model.propose(store, args.target, person,
                                                       key=os.environ.get("ANTHROPIC_API_KEY", ""), replay=recorded)))
    elif args.command == "worker":
        worker(store)
    elif args.command == "health":
        return 0 if healthy(store) else 1
    elif args.command == "console":
        console.serve(store, args.host, args.port, args.cert, args.key).serve_forever()
    elif args.command == "stage":
        workflow.run_stage(store, args.app_id, args.stage)
    elif args.command == "start":
        config = {"kind": args.kind}
        if args.kind in ("generate", "build"):
            config.update(runner=args.runner, spec=args.spec or {})
        elif args.kind == "compose" and args.runner:
            config["runner"] = args.runner
        workflow.start(store, args.app_id, config, "cli")
    elif args.command == "research":
        if args.action in ("approve", "reject"):
            person = auth.authenticate(store, args.user, password())
            getattr(research, args.action)(store, args.target, person)
        elif args.action == "plan":
            print(json.dumps(research.plan(store, args.target, "cli")))
        elif args.action == "propose":
            print(research.propose(store, args.target, args.spec or {}, "cli"))
        elif args.action == "report":
            print(report.render(store, args.target))
        elif args.action == "compare":
            print(json.dumps(research.compare(store, args.target), indent=2))
        elif args.action == "brief":
            print(json.dumps(research.brief(store, args.target), indent=2))
        elif args.action == "import":
            answer = json.loads(args.file.read_text(encoding="utf-8"))
            print(json.dumps(research.import_proposals(store, args.target, answer, "cli")))
        else:
            for row in research.listing(store, args.target):
                print(f"{row['id']} {row['app_id']:16} {row['state']:9} {row['source']:8} {row['spec']}")
    elif args.command == "tests":
        for row in testlog.listing(store, args.app_id):
            print(json.dumps(row))
    elif args.command == "emergency-stop":
        print(workflow.emergency_stop(store, "cli"))
    elif args.command == "approve":
        workflow.approve(store, args.app_id, auth.authenticate(store, args.user, password()))
    elif args.command == "user":
        if args.action == "list":
            for row in store.all("SELECT name, role, disabled FROM users ORDER BY name"):
                print(f"{row['name']:24} {row['role']:10} {'disabled' if row['disabled'] else ''}")
        elif args.action == "add":
            auth.create_user(store, args.name, password(), args.role)
        elif args.action == "passwd":
            auth.set_password(store, args.name, password())
        else:
            auth.disable(store, args.name)
    elif args.command == "runner":
        if args.action == "add":
            print(runnerapi.add_runner(store, args.name))
        else:
            runnerapi.revoke(store, args.name)
    elif args.command == "app":
        registry.locate(store, args.app_id, args.runner, args.artifact)
        audit.log(store, "cli", "located", args.app_id, {"runner": args.runner, "artifact": args.artifact})
    elif args.command == "register-remote":
        registry._insert(store, args.app_id, "candidate", None, {"registered": "cli"})
    elif args.command == "audit":
        if args.action == "export":
            for row in store.all("SELECT * FROM audit ORDER BY seq"):
                print(json.dumps(row))
        else:
            ok = audit.verify(store)
            print("audit chain intact" if ok else "audit chain BROKEN")
            return 0 if ok else 1
    elif args.command == "preflight":
        problems = preflight.check(store, dict(os.environ), initial=not args.running)
        print("\n".join(problems) or "ready")
        return 1 if problems else 0
    elif args.command == "retention":
        print(json.dumps(ops.retention(store, args.days)))
    elif args.command == "schedule":
        given = dict(x.split("=", 1) for x in args.set)
        scheduler.configure(store, **{k: v if k == "runner" else json.loads(v) for k, v in given.items()})
        print(json.dumps(scheduler.settings(store)))
    elif args.command == "status":
        print(json.dumps({"scheduler": scheduler.settings(store), "worker_alive": healthy(store),
                          "jobs": {s: len(jobs.listing(store, s)) for s in jobs.STATES},
                          "verified_coverage": len(registry.coverage(store))}))
    elif args.command == "inventory":
        for app in registry.inventory(store):
            print(f"{app['app_id']:28} {app['origin']:11} {app['vulnerability']:26} {app['quality']:18} "
                  f"{app['research']}")
    elif args.command == "production":
        print(json.dumps(scheduler.production(store, dt.datetime.now()), indent=2))
        for app in registry.inventory(store):
            if app["origin"] == "composed":
                print(f"{app['app_id']:28} {app['availability']:12} {app['quality']:18} {app['note'] or ''}")
    elif args.command == "import-legacy":
        print(json.dumps(registry.import_legacy(store, args.registry, args.root, args.archive)))
    elif args.command == "backup":
        backup.create(store, args.destination)
        print(args.destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
