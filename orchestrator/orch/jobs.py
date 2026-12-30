"""Job queue: one process per attempt, with timeout, resource limits, cancellation and crash recovery."""
from __future__ import annotations

import json
import os
import resource
import secrets
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from . import ops, testlog

LEASE_S = 30
STATES = ("pending", "running", "succeeded", "failed", "cancelled")


def submit(store, kind: str, key: str, payload: dict, *, max_attempts: int = 3, timeout_s: int = 600,
           memory_mb: int = 1024, cpu_s: int = 600, target: str = "local") -> int:
    """Return the existing job when one with this key is waiting, running or already succeeded."""
    if not 1 <= max_attempts <= 5 or timeout_s < 1 or memory_mb < 32 or cpu_s < 1:
        raise ValueError("job limits out of range")
    try:
        with store.tx() as c:
            return c.execute("INSERT INTO jobs(kind,key,payload,state,max_attempts,timeout_s,memory_mb,cpu_s,created,"
                             "target) VALUES(?,?,?,'pending',?,?,?,?,?,?)",
                             (kind, key, json.dumps(payload), max_attempts, timeout_s, memory_mb, cpu_s,
                              time.time(), target)).lastrowid
    except sqlite3.IntegrityError:
        return store.one("SELECT id FROM jobs WHERE key=? AND state IN ('pending','running','succeeded')", key)["id"]


def get(store, job_id: int) -> dict:
    return store.one("SELECT * FROM jobs WHERE id=?", job_id)


def listing(store, *states: str) -> list[dict]:
    states = states or STATES
    return store.all(f"SELECT * FROM jobs WHERE state IN ({','.join('?' * len(states))}) ORDER BY id DESC", *states)


def cancel(store, job_id: int) -> None:
    recorded = None
    with store.tx() as c:
        if c.execute("UPDATE jobs SET state='cancelled', finished=? WHERE id=? AND state='pending'",
                     (time.time(), job_id)).rowcount:
            job = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            recorded = testlog.record(c, job, job["attempts"] + 1, "skipped", "cancelled before it ran", False, None)
        c.execute("UPDATE jobs SET cancel_requested=1 WHERE id=? AND state='running'", (job_id,))
    testlog.anchor(store, recorded)


def claim(store, limit: int = 1, target: str = "local") -> dict | None:
    """The console's worker takes "local" jobs; each runner takes only its own."""
    with store.tx() as c:
        running = c.execute("SELECT COUNT(*) FROM jobs WHERE state='running' AND target=?", (target,)).fetchone()[0]
        row = c.execute("SELECT id FROM jobs WHERE state='pending' AND target=? ORDER BY id LIMIT 1",
                        (target,)).fetchone()
        if running >= limit or not row:
            return None
        now = time.time()
        c.execute("UPDATE jobs SET state='running', attempts=attempts+1, started=?, lease_until=?, lease_id=?,"
                  " pid=NULL, error=NULL WHERE id=?", (now, now + LEASE_S, secrets.token_hex(16), row[0]))
    return get(store, row[0])


def _finish(store, job_id: int, ok: bool, error: str = "", usage=(None, None), *, retry: bool = True,
            report: dict | None = None) -> None:
    with store.tx() as c:
        job = c.execute("SELECT * FROM jobs WHERE id=? AND state='running'", (job_id,)).fetchone()
        if not job:
            return
        if job["cancel_requested"]:
            state = "cancelled"
        elif ok:
            state = "succeeded"
        else:
            state = "pending" if retry and job["attempts"] < job["max_attempts"] else "failed"
        c.execute("UPDATE jobs SET state=?, finished=?, error=?, cpu_used=?, max_rss_mb=?, report=? WHERE id=?",
                  (state, time.time(), error or None, *usage, report and json.dumps(report)[:20000], job_id))
        result = testlog.outcome(ok, bool(job["cancel_requested"]), error, retry)
        recorded = testlog.record(c, job, job["attempts"], result, "cancelled" if job["cancel_requested"] else error,
                                  state == "pending", report)
    testlog.anchor(store, recorded)
    if state == "failed":
        ops.notify(store, "error", f"job {job_id} ({job['key']}) failed: {error}")


def _started_at(pid: int) -> str:
    """Kernel start time, so a reused process id is never mistaken for ours."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except OSError:
        return ""


def _kill(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def supervise(argv: list[str], env: dict, log: Path, timeout_s: int, memory_mb: int | None, cpu_s: int,
              should_stop=lambda: False, started=lambda pid: None) -> tuple[int, str, tuple]:
    """Run one process group to the end. Returns (exit code, why it was stopped, (cpu seconds, peak MB))."""
    def limits() -> None:  # these bound this process tree only, not containers a Docker daemon starts
        if memory_mb:
            resource.setrlimit(resource.RLIMIT_AS, (memory_mb << 20,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s,) * 2)

    with log.open("wb") as out:
        proc = subprocess.Popen(argv, stdout=out, stderr=out, env=env, start_new_session=True, preexec_fn=limits)
    started(proc.pid)
    deadline, why = time.monotonic() + timeout_s, ""
    while True:
        done, status, used = os.wait4(proc.pid, os.WNOHANG)
        if done:
            break
        if not why:
            if time.monotonic() > deadline:
                why = f"timeout after {timeout_s} s"
            elif should_stop():
                why = "cancelled"
            if why:
                _kill(proc.pid)
        time.sleep(0.05)
    _kill(proc.pid)  # children left behind by the job
    proc.returncode = os.waitstatus_to_exitcode(status)
    return proc.returncode, why, (round(used.ru_utime + used.ru_stime, 2), round(used.ru_maxrss / 1024, 1))


def execute(store, job: dict, argv: list[str]) -> None:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}  # no secrets
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)  # stages import this package
    renew = [0.0]

    def should_stop() -> bool:
        if time.monotonic() > renew[0]:
            store.run("UPDATE jobs SET lease_until=? WHERE id=?", time.time() + LEASE_S, job["id"])
            renew[0] = time.monotonic() + LEASE_S / 3
        return bool(get(store, job["id"])["cancel_requested"])

    def started(pid: int) -> None:
        store.run("UPDATE jobs SET pid=?, pid_start=? WHERE id=?", pid, _started_at(pid), job["id"])

    log = store.logs / f"job-{job['id']}-{job['attempts']}.log"
    try:
        code, why, usage = supervise(argv, env, log, job["timeout_s"], job["memory_mb"], job["cpu_s"],
                                     should_stop, started)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return _finish(store, job["id"], False, f"could not start: {type(exc).__name__}")
    _finish(store, job["id"], code == 0 and not why, why or ("" if code == 0 else f"exit {code}"), usage)


def recover(store, now: float | None = None) -> int:
    """Jobs whose executor stopped renewing the lease, or overran: end them and apply the retry limit."""
    now = now or time.time()
    stale = store.all("SELECT * FROM jobs WHERE state='running' AND (lease_until<? OR "
                      "(target!='local' AND started+timeout_s+60<?))", now, now)
    for job in stale:
        if job["pid"] and job["pid_start"] and _started_at(job["pid"]) == job["pid_start"]:
            _kill(job["pid"])
        _finish(store, job["id"], False, "worker lost" if job["target"] == "local" else "runner lost or overran")
    return len(stale)


def command(store, job: dict) -> list[str]:
    payload = json.loads(job["payload"])
    if job["kind"] == "command":  # submitted by code or the local CLI only, never by the console
        return payload["argv"]
    if job["kind"] == "stage":
        return [sys.executable, "-m", "orch", "--data", str(store.root), "stage", payload["app_id"], payload["stage"]]
    raise ValueError(f"unknown job kind {job['kind']}")


def run_one(store, job: dict) -> None:
    from . import workflow

    execute(store, job, command(store, job))
    workflow.reconcile(store)


def drain(store, limit: int = 1) -> None:
    """Run until no local job is pending."""
    while job := claim(store, limit):
        run_one(store, job)
