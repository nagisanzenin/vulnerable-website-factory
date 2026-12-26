#!/usr/bin/env python3
"""Local control panel (the "button") for the factory.

Open it in a browser, optionally pick an industry/class/difficulty, and click Build. The machine
then does the deterministic loop for you: pick the least-covered coverage cell -> generate a
runnable chassis lab (everything but the vulnerability) -> run your headless coding agent
(FACTORY_AGENT_CMD) to finish it -> verify with check_lab.py and verify_lab.py -> register ->
stand it up on a Cloudflare tunnel. The live URL appears in the page. Uncheck "fast (chassis)"
to build from scratch instead.

Run:
  scripts/factory_web.py                 # serves on http://127.0.0.1:8099
  scripts/factory_web.py --port 9000

SAFETY: this runs build/deploy shell commands, so it binds to 127.0.0.1 by default. To reach it
from elsewhere (e.g. a VPS), set FACTORY_WEB_TOKEN to a strong secret and bind with --host; every
request then needs that token (?token=... on first load, then an HttpOnly cookie, or
Authorization: Bearer / X-Factory-Token). Still keep it behind TLS/your own network controls; do
not expose an unauthenticated instance to the internet.
Set FACTORY_AGENT_CMD (or run scripts/factory_setup.py) to enable real builds; without it, only
"Preview" (plan) and "dry run" work.
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import factory_setup as fs  # noqa: E402
import select_challenge as sc  # noqa: E402

TAXONOMY = ROOT / "coverage" / "taxonomy.json"
REGISTRY = ROOT / "coverage" / "registry.json"

_PUBLIC_URL_RE = re.compile(r"^\s*public\s*:\s*(https://[a-z0-9-]+\.trycloudflare\.com)\s*$")
_LOCAL_URL_RE = re.compile(r"^\s*(?:local\s*:|app is up:)\s*(http://127\.0\.0\.1:\d+)\s*$")
_CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")

VALID_PROTOCOLS = ("auto", "quic", "http2")
MAX_BODY_BYTES = 16384
MAX_FINISHED_JOBS = 20
CSRF_TOKEN = secrets.token_urlsafe(24)

_UNSAFE_TOKEN_CHARS = set(";\r\n\0")


def _taxonomy() -> dict:
    return sc._load(TAXONOMY)


def _registry() -> dict:
    return sc._load(REGISTRY)


def _const_eq(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def is_loopback_host(host: str) -> bool:
    h = host.strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _parse_host_header(raw: str | None) -> tuple[str, int | None] | None:
    if not raw:
        return None
    val = raw.strip()
    if not val or any(ch in val for ch in "/\\@ \t\r\n"):
        return None
    try:
        parsed = urlparse(f"http://{val}")
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not hostname:
        return None
    return hostname.lower(), port


def check_host_header(host_header: str | None, bound_host: str) -> bool:
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    req_host, _ = parsed
    if is_loopback_host(bound_host):
        return req_host in ("127.0.0.1", "localhost", "::1")
    norm_bound = bound_host.strip().lower().strip("[]")
    if norm_bound in ("0.0.0.0", "::"):
        return True
    return req_host == norm_bound


def _validate_web_token(token: str | None) -> None:
    if token and any(ch in _UNSAFE_TOKEN_CHARS for ch in token):
        raise ValueError("FACTORY_WEB_TOKEN must not contain ';', CR, LF, or NUL characters")


def _bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    scheme, _, rest = auth_header.strip().partition(" ")
    if scheme.lower() == "bearer" and rest.strip():
        return rest.strip()
    return None


def check_token(expected, *, header=None, query=None, cookie_header=None, auth_header=None) -> bool:
    """Gate requests when FACTORY_WEB_TOKEN is set. No token configured == open (localhost default).
    A configured token must arrive as Authorization: Bearer, X-Factory-Token header, a ?token=
    query param, or the ftoken cookie, and is compared in constant time over UTF-8 bytes."""
    if not expected:
        return True
    given = _bearer_token(auth_header) or header or query
    if not given and cookie_header:
        for part in cookie_header.split(";"):
            p = part.strip()
            if p.startswith("ftoken="):
                given = unquote(p[len("ftoken="):])
                break
    return bool(given) and _const_eq(given, expected)


def agent_status() -> dict:
    """Which coding agent is connected, for the panel's status banner. Reads the live environment
    first (set by the user or by load_agent_env) and falls back to the saved .factory/agent.env."""
    saved = fs.read_agent_env()
    cmd = os.environ.get("FACTORY_AGENT_CMD") or saved.get("FACTORY_AGENT_CMD")
    pid = os.environ.get("FACTORY_AGENT_PROVIDER") or saved.get("FACTORY_AGENT_PROVIDER")
    label = fs.PROVIDERS[pid]["label"] if pid in fs.PROVIDERS else (pid or None)
    return {"connected": bool(cmd), "provider": pid, "label": label,
            "setup_cmd": "scripts/factory_setup.py"}


def options_payload() -> dict:
    """The choices offered in the dropdowns, straight from the taxonomy."""
    tax = _taxonomy()
    return {
        "classes": [{"id": c["id"], "label": f'{c["id"]} {c["family"]}'} for c in tax["classes"]],
        "industries": [{"id": i["id"], "label": i["label"]} for i in tax["industries"]],
        "difficulties": [{"id": d["id"], "label": d["id"]} for d in tax["difficulties"]],
    }


def plan_payload(industry=None, vuln_class=None, difficulty=None) -> dict:
    """What the machine would build next, plus the generated prompt (no side effects)."""
    tax, reg = _taxonomy(), _registry()
    sel = sc.select(tax, reg, industry=industry or None, vuln_class=vuln_class or None,
                    difficulty=difficulty or None)
    cls = sc._lookup(tax["classes"], sel["class"])
    return {
        "selection": sel,
        "prompt": sc.build_prompt(sel, tax),
        "local_only": bool(cls.get("local_only")),
    }


def coverage_payload() -> dict:
    """Coverage counts for the matrix view."""
    tax, reg = _taxonomy(), _registry()
    labs = sc._counted_labs(reg, include_in_progress=True)
    per_class: dict[str, int] = {c["id"]: 0 for c in tax["classes"]}
    per_industry: dict[str, int] = {i["id"]: 0 for i in tax["industries"]}
    for lab in labs:
        for cls in sc._classes_of(lab):
            if cls in per_class:
                per_class[cls] += 1
        ind = lab.get("industry")
        if ind in per_industry:
            per_industry[ind] += 1
    cells = len(tax["classes"]) * len(tax["industries"]) * len(tax["difficulties"])
    return {
        "labs": labs,
        "per_class": per_class,
        "per_industry": per_industry,
        "total_labs": len(labs),
        "total_cells": cells,
    }


def build_cmd(options: dict) -> list[str]:
    """Assemble the build_challenge.py command for a build request. Raises ValueError when a real
    (non-dry-run) build is asked for without FACTORY_AGENT_CMD configured."""
    workdir = options.get("workdir") or str(ROOT / "runs")
    # -u so build_challenge's stage output streams to the panel live instead of block-buffering
    # behind the pipe (which can leave the Activity log stuck on "Starting…" during a build).
    cmd = [sys.executable, "-u", str(SCRIPTS / "build_challenge.py"), "--workdir", workdir]
    for flag, key in (("--industry", "industry"), ("--class", "vuln_class"), ("--difficulty", "difficulty")):
        val = options.get(key)
        if val:
            if not isinstance(val, str):
                raise ValueError(f"{key} must be a string")
            cmd += [flag, val]
    protocol = options.get("protocol")
    if protocol is not None and protocol != "":
        if not isinstance(protocol, str) or protocol not in VALID_PROTOCOLS:
            raise ValueError(f"invalid protocol: {protocol!r} (must be one of {', '.join(VALID_PROTOCOLS)})")
    for bkey in ("chassis", "dry_run", "register", "deploy"):
        bval = options.get(bkey)
        if bval is not None and not isinstance(bval, bool):
            raise ValueError(f"{bkey} must be a boolean")
    if options.get("chassis") is False:
        cmd.append("--no-chassis")
    if options.get("dry_run"):
        cmd.append("--dry-run")
        return cmd  # plan mode: no agent, no side effects
    agent = os.environ.get("FACTORY_AGENT_CMD") or fs.read_agent_env().get("FACTORY_AGENT_CMD")
    if not agent:
        raise ValueError("FACTORY_AGENT_CMD is not set; use Preview/dry run, or set it to your agent CLI")
    cmd += ["--agent-cmd", agent]
    if options.get("register", True):
        cmd.append("--register")
    if options.get("deploy", True):
        cmd.append("--deploy")
        if protocol and protocol != "auto":
            cmd += ["--protocol", protocol]
    return cmd


def parse_deploy_meta(lines) -> tuple[str | None, str | None, bool]:
    """Pull the lab name, lab dir and whether it is a compose lab strictly from run-lab.sh's
    ``== run-lab ==`` banner section, so a teardown can stop the right container(s)."""
    name: str | None = None
    lab_dir: str | None = None
    compose = False
    in_section = False
    for raw in lines:
        s = raw.strip()
        if s == "== run-lab ==":
            in_section = True
            name = lab_dir = None
            compose = False
            continue
        if not in_section:
            continue
        if not s or s.startswith("== "):
            in_section = False
            continue
        if ":" not in s:
            continue
        key, val = (p.strip() for p in s.split(":", 1))
        if key == "name":
            name = val
        elif key == "lab dir":
            lab_dir = val
        elif key == "mode":
            compose = "compose" in val
    if name and not _CONTAINER_NAME_RE.fullmatch(name):
        name = None
    return name, lab_dir, compose


DEFAULT_BUILD_TIMEOUT_MIN = 30


def build_timeout_seconds() -> int:
    """Build time limit from FACTORY_BUILD_TIMEOUT_MIN (minutes; 0 disables; default 30)."""
    raw = (os.environ.get("FACTORY_BUILD_TIMEOUT_MIN") or "").strip()
    try:
        minutes = int(raw) if raw else DEFAULT_BUILD_TIMEOUT_MIN
    except ValueError:
        minutes = DEFAULT_BUILD_TIMEOUT_MIN
    return max(0, minutes) * 60


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _no_redirect_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirectHandler())


class Job:
    def __init__(self, cmd: list[str]):
        self.id = uuid.uuid4().hex[:12]
        self.cmd = cmd
        self.lines: list[str] = []
        self.stamps: list[float] = []
        self.status = "running"  # running | done | error | stopped
        self.url: str | None = None
        self.ready = False        # public/local URL has answered 200
        self.probe_done = False   # readiness probe finished (ready or timed out)
        self.proc: subprocess.Popen | None = None
        self.started = time.monotonic()
        self._last_out = self.started
        self.timeout_s = build_timeout_seconds()
        self.timed_out = False
        self.tick_s = 5.0
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

    def _append(self, line: str) -> None:
        """Record one activity line and the wall-clock time it arrived. Caller holds self._lock."""
        self.lines.append(line)
        self.stamps.append(time.time())

    def is_running(self) -> bool:
        with self._lock:
            return self.status == "running"

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _heartbeat(self) -> None:
        """Append a heartbeat line when the build goes quiet, so the panel always shows it's alive
        (the agent stage can run for minutes with little output), and abort a build that runs past
        its time limit before producing a lab URL. A deployed lab (URL known) is never timed out."""
        while not self._stop_event.wait(self.tick_s):
            with self._lock:
                if self.status != "running":
                    return
                elapsed = int(time.monotonic() - self.started)
                if self.timeout_s and self.url is None and elapsed >= self.timeout_s:
                    self.timed_out = True
                    self._append(
                        f"BUILD TIMED OUT after {self.timeout_s // 60} min with no lab yet; stopping it. "
                        "Raise FACTORY_BUILD_TIMEOUT_MIN to allow longer builds (0 = no limit)."
                    )
                elif time.monotonic() - self._last_out >= 15:
                    self._append(f"... still working ({elapsed}s elapsed)")
                    self._last_out = time.monotonic()
                    continue
                else:
                    continue
            self.stop()
            return

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                return
        try:
            proc.wait(timeout=10)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _run(self) -> None:
        with self._lock:
            if self.status == "stopped":
                return
        try:
            # Own session so a teardown can signal the whole tree (build -> run-lab.sh -> cloudflared).
            proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, bufsize=1, cwd=str(ROOT), start_new_session=True)
        except Exception as exc:  # pragma: no cover - defensive
            with self._lock:
                if self.status != "stopped":
                    self._append(f"failed to start: {exc}")
                    self.status = "error"
            return
        stopped_early = False
        with self._lock:
            self.proc = proc
            if self.status == "stopped":
                stopped_early = True
        if stopped_early:
            self._terminate_proc(proc)
            return

        in_run_lab = False
        local_url: str | None = None
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                if line.strip() == "== run-lab ==":
                    in_run_lab = True
                first_public = False
                with self._lock:
                    self._append(line)
                    self._last_out = time.monotonic()
                    if in_run_lab:
                        pm = _PUBLIC_URL_RE.match(line)
                        if pm and not self.url:
                            self.url = pm.group(1)
                            self._append("checking the public URL is reachable...")
                            first_public = True
                        else:
                            lm = _LOCAL_URL_RE.match(line)
                            if lm:
                                local_url = lm.group(1)
                if first_public:
                    threading.Thread(target=self._probe, daemon=True).start()
        finally:
            proc.stdout.close()
        code = proc.wait()
        self._stop_event.set()
        with self._lock:
            if self.status == "stopped":
                return  # a teardown ended this; don't relabel it
            if code == 0 and not self.url and local_url:
                self.url = local_url
                self.ready = True
                self.probe_done = True
            self.status = "done" if code == 0 else "error"

    def _probe(self) -> None:
        with self._lock:
            base_url = self.url or ""
        target = base_url.rstrip("/") + "/healthz"
        opener = _no_redirect_opener()
        for _ in range(120):
            with self._lock:
                if self.status != "running":
                    return
            try:
                with opener.open(target, timeout=5) as r:
                    if r.status == 200:
                        with self._lock:
                            if self.status != "running":
                                return
                            self.ready = True
                            self.probe_done = True
                            self._append("public URL is ready (200 OK)")
                        return
            except Exception:
                pass
            if self._stop_event.wait(1):
                return
        with self._lock:
            if self.status != "running":
                return
            if not self.ready:
                self._append("could not confirm the public URL within the time limit")
            self.probe_done = True

    def snapshot(self, since: int) -> dict:
        since = max(0, since)
        with self._lock:
            return {"status": self.status, "url": self.url, "ready": self.ready,
                    "probe_done": self.probe_done, "elapsed": int(time.monotonic() - self.started),
                    "timed_out": self.timed_out,
                    "lines": self.lines[since:], "stamps": self._stamps_since(since),
                    "total": len(self.lines)}

    def _stamps_since(self, since: int) -> list[float | None]:
        stamps = self.stamps[since:]
        missing = len(self.lines) - since - len(stamps)
        if missing > 0:
            stamps = [*stamps, *([None] * missing)]
        return stamps

    def stop(self) -> None:
        """Close the tunnel and tear down the lab's container(s). Signals the process group (which
        trips run-lab.sh's trap to kill cloudflared), then `docker compose down -v` or `docker rm -f --`."""
        with self._lock:
            if self.status == "stopped":
                return
            self.status = "stopped"
            proc = self.proc
            name, lab_dir, compose = parse_deploy_meta(self.lines)
        self._stop_event.set()
        if proc:
            self._terminate_proc(proc)
        docker = _docker()
        try:
            if compose and lab_dir:
                raw_path = Path(lab_dir) if os.path.isabs(lab_dir) else (ROOT / lab_dir)
                resolved_dir = raw_path.resolve()
                root_resolved = ROOT.resolve()
                if resolved_dir.is_relative_to(root_resolved) and resolved_dir.is_dir():
                    compose_cmd = [*docker, "compose"]
                    if name and _CONTAINER_NAME_RE.fullmatch(name):
                        compose_cmd += ["-p", name]
                    compose_cmd += ["down", "-v"]
                    subprocess.run(compose_cmd, cwd=str(resolved_dir), timeout=120,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
                else:
                    with self._lock:
                        self._append("teardown skipped: lab dir outside factory root")
            elif name and _CONTAINER_NAME_RE.fullmatch(name):
                subprocess.run([*docker, "rm", "-f", "--", name], timeout=120,
                               stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        except Exception as exc:  # pragma: no cover - teardown is best-effort
            with self._lock:
                self._append(f"teardown warning: {exc}")
        with self._lock:
            self.url = None
            self._append("lab stopped and torn down" if name is not None else "build cancelled")


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.Lock()
LABS_STATE_LOCK = threading.Lock()


def _prune_finished_jobs_locked() -> None:
    finished_ids = [jid for jid, job in JOBS.items() if not job.is_running()]
    excess = len(finished_ids) - MAX_FINISHED_JOBS
    for jid in finished_ids[: max(0, excess)]:
        JOBS.pop(jid, None)


def current_job_payload() -> dict:
    """The newest actively running job, so a reloaded page can pick its progress back up."""
    with JOBS_LOCK:
        jobs = list(JOBS.items())
    live = [job_id for job_id, job in jobs if job.is_running()]
    return {"job_id": live[-1] if live else None}


def _mark_done_job_stopped(job: Job) -> None:
    with job._lock:
        if job.status == "done":
            job.status = "stopped"
            job.url = None


def _stop_all_jobs() -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        if job.is_running():
            job.stop()
        else:
            _mark_done_job_stopped(job)


# --- Running labs -------------------------------------------------------------------------------
# run-lab.sh records each deployed lab in .factory/labs/<name>.json and labels single containers
# vwf.lab=<name>. Only labs found there can be stopped or deleted from the console.

_STATE_LOCAL_URL_RE = re.compile(r"^http://127\.0\.0\.1:\d{1,5}$")
_STATE_PUBLIC_URL_RE = re.compile(r"^https://[a-z0-9-]+\.trycloudflare\.com$")


class LabError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def labs_dir() -> Path:
    return Path(os.environ.get("FACTORY_STATE_DIR") or (ROOT / ".factory" / "labs"))


def _docker() -> list[str]:
    return shlex.split(os.environ.get("FACTORY_DOCKER") or "docker") or ["docker"]


def _running_containers() -> tuple[bool, set[str], set[str], set[str]]:
    """(docker reachable, container names, compose projects, vwf.lab labels) of running containers."""
    fmt = '{{.Names}}|{{.Label "com.docker.compose.project"}}|{{.Label "vwf.lab"}}'
    try:
        res = subprocess.run([*_docker(), "ps", "--format", fmt], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False, set(), set(), set()
    if res.returncode != 0:
        return False, set(), set(), set()
    names: set[str] = set()
    projects: set[str] = set()
    labelled: set[str] = set()
    for line in res.stdout.splitlines():
        parts = (line.split("|") + ["", ""])[:3]
        if parts[0]:
            names.add(parts[0])
        if parts[1]:
            projects.add(parts[1])
        if parts[2] and _CONTAINER_NAME_RE.fullmatch(parts[2]):
            labelled.add(parts[2])
    return True, names, projects, labelled


def _pid_is(pid, needle: str, local_url: str | None = None) -> bool:
    """True when pid is a live non-zombie process whose executable basename equals needle (and,
    when local_url is given, whose argv includes local_url)."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        res = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "stat=", "-o", "args="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if res.returncode != 0:
        return False
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if not lines:
        return False
    parts = lines[0].split(None, 1)
    if len(parts) < 2:
        return False
    stat_str, args = parts[0], parts[1].strip()
    if not stat_str or "Z" in stat_str or not args:
        return False
    try:
        tokens = shlex.split(args)
    except ValueError:
        tokens = args.split()
    argv0 = tokens[0] if tokens else ""
    if not argv0 or Path(argv0).name != needle:
        return False
    if local_url and not any(t == local_url or t.endswith(f"={local_url}") for t in tokens):
        return False
    return True


def _stop_tunnel(pid, local_url: str | None) -> bool:
    """Send SIGTERM to cloudflared, wait up to ~2s, escalate to SIGKILL if still alive.
    Returns True if the tunnel process is gone (or was not running)."""
    if not _pid_is(pid, "cloudflared", local_url):
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return not _pid_is(pid, "cloudflared", local_url)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if not _pid_is(pid, "cloudflared", local_url):
            return True
        time.sleep(0.1)
    if _pid_is(pid, "cloudflared", local_url):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        kill_deadline = time.monotonic() + 0.5
        while time.monotonic() < kill_deadline:
            if not _pid_is(pid, "cloudflared", local_url):
                return True
            time.sleep(0.05)
    return not _pid_is(pid, "cloudflared", local_url)


def _read_state(name: str) -> dict | None:
    if not _CONTAINER_NAME_RE.fullmatch(name):
        return None
    path = labs_dir() / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("name") != name:
        return None
    return data


def _write_state_unlocked(name: str, data: dict) -> None:
    path = labs_dir() / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{name}.", suffix=".tmp")
    closed = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            closed = True
            json.dump(data, fh, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _resolve_lab_dir(lab_dir) -> Path | None:
    if not isinstance(lab_dir, str) or not lab_dir:
        return None
    try:
        p = Path(lab_dir)
        if not p.is_absolute():
            p = ROOT / p
        return p.resolve()
    except (OSError, RuntimeError):
        return None


def _runs_dir_for(lab_dir) -> Path | None:
    """The lab dir resolved, only when it is a generated lab strictly inside runs/ (safe to delete)."""
    resolved = _resolve_lab_dir(lab_dir)
    if resolved is None:
        return None
    runs = (ROOT / "runs").resolve()
    if resolved == runs or not resolved.is_relative_to(runs) or not resolved.is_dir():
        return None
    return resolved


def _inside_root(lab_dir) -> Path | None:
    resolved = _resolve_lab_dir(lab_dir)
    if resolved is None:
        return None
    return resolved if resolved.is_relative_to(ROOT.resolve()) and resolved.is_dir() else None


def _display_dir(lab_dir) -> str | None:
    inside = _inside_root(lab_dir)
    if inside is None:
        return lab_dir if isinstance(lab_dir, str) else None
    return str(inside.relative_to(ROOT.resolve()))


def list_labs() -> dict:
    """Every lab the factory has deployed, with live container and tunnel status."""
    docker_ok, names, projects, labelled = _running_containers()
    labs: list[dict] = []
    seen: set[str] = set()
    state_dir = labs_dir()
    paths = sorted(state_dir.glob("*.json")) if state_dir.is_dir() else []
    for path in paths:
        st = _read_state(path.stem)
        if st is None:
            continue
        name = st["name"]
        mode = "compose" if st.get("mode") == "compose" else "single"
        running = (name in projects) if mode == "compose" else (name in names)
        local_url = st.get("local_url") if isinstance(st.get("local_url"), str) else ""
        public_url = st.get("public_url") if isinstance(st.get("public_url"), str) else ""
        tunnel = _pid_is(st.get("tunnel_pid"), "cloudflared", local_url or None)
        active = running or tunnel
        raw_started = st.get("started_at")
        started_at = raw_started if isinstance(raw_started, int) and not isinstance(raw_started, bool) else None
        labs.append({
            "name": name,
            "mode": mode,
            "lab_dir": _display_dir(st.get("lab_dir")),
            "status": "running" if active else "stopped",
            "tunnel": tunnel,
            "local_url": local_url if running and _STATE_LOCAL_URL_RE.fullmatch(local_url) else None,
            "public_url": public_url if tunnel and _STATE_PUBLIC_URL_RE.fullmatch(public_url) else None,
            "started_at": started_at,
            "deletes_files": _runs_dir_for(st.get("lab_dir")) is not None,
        })
        seen.add(name)
    for name in sorted(labelled - seen):
        labs.append({"name": name, "mode": "single", "lab_dir": None, "status": "running",
                     "tunnel": False, "local_url": None, "public_url": None,
                     "started_at": None, "deletes_files": False})
    return {"docker": docker_ok, "labs": labs}


def _quiet(cmd: list[str], cwd: Path | None = None) -> None:
    try:
        subprocess.run(cmd, cwd=str(cwd) if cwd else None, timeout=180,
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except (OSError, subprocess.SubprocessError):
        pass


def _compose_down(docker: list[str], name: str, lab_dir, *, remove_images: bool = False) -> None:
    cmd = [*docker, "compose", "-p", name, "down", "-v"]
    if remove_images:
        cmd += ["--rmi", "local"]
    cwd = _inside_root(lab_dir)
    if cwd is not None:
        _quiet(cmd, cwd=cwd)
        return
    with tempfile.TemporaryDirectory(prefix="vwf-compose-") as empty_dir:
        _quiet(cmd, cwd=Path(empty_dir))


def _resolve_lab(name) -> tuple[str, dict | None]:
    if not isinstance(name, str) or not _CONTAINER_NAME_RE.fullmatch(name):
        raise LabError("invalid lab name")
    st = _read_state(name)
    if st is None:
        _, _, _, labelled = _running_containers()
        if name not in labelled:
            raise LabError(f"unknown lab: {name}", 404)
    return name, st


def _stop_owning_jobs(name: str) -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        with job._lock:
            status = job.status
            owner = parse_deploy_meta(job.lines)[0]
        if owner != name:
            continue
        if status == "running":
            job.stop()
        elif status == "done":
            _mark_done_job_stopped(job)


def stop_lab(name) -> dict:
    """Close the lab's Cloudflare tunnel and remove its container(s). The image and files stay, so
    the lab shows as stopped and can still be deleted."""
    name, st = _resolve_lab(name)
    _stop_owning_jobs(name)
    docker = _docker()
    tunnel_dead = True
    if st is not None:
        local_url = st.get("local_url") if isinstance(st.get("local_url"), str) else ""
        tunnel_dead = _stop_tunnel(st.get("tunnel_pid"), local_url or None)
    if st is not None and st.get("mode") == "compose":
        _compose_down(docker, name, st.get("lab_dir"), remove_images=False)
    else:
        _quiet([*docker, "rm", "-f", "--", name])
    if st is not None and tunnel_dead:
        with LABS_STATE_LOCK:
            cur = _read_state(name)
            if cur is not None:
                cur.update(public_url=None, tunnel_pid=None)
                try:
                    _write_state_unlocked(name, cur)
                except OSError:
                    pass
    return {"stopped": True, "name": name}


def delete_lab(name, remove_files: bool = True) -> dict:
    """Stop the lab, remove its image(s) and record, and (for generated labs in runs/ only) its
    files. Labs under examples/ or assets/ are never deleted from disk."""
    name, st = _resolve_lab(name)
    _stop_owning_jobs(name)
    docker = _docker()
    if st is not None:
        local_url = st.get("local_url") if isinstance(st.get("local_url"), str) else ""
        _stop_tunnel(st.get("tunnel_pid"), local_url or None)
    if st is not None and st.get("mode") == "compose":
        _compose_down(docker, name, st.get("lab_dir"), remove_images=True)
    else:
        _quiet([*docker, "rm", "-f", "--", name])
        _quiet([*docker, "rmi", "-f", "--", name])
    files_removed = False
    target = _runs_dir_for(st.get("lab_dir")) if (st is not None and remove_files) else None
    if target is not None:
        shutil.rmtree(target, ignore_errors=True)
        files_removed = not target.exists()
    with LABS_STATE_LOCK:
        try:
            (labs_dir() / f"{name}.json").unlink()
        except OSError:
            pass
    return {"deleted": True, "name": name, "files_removed": files_removed}


def stop_all_labs() -> dict:
    _stop_all_jobs()
    stopped = []
    for lab in list_labs()["labs"]:
        if lab["status"] == "running" or lab.get("tunnel"):
            try:
                stop_lab(lab["name"])
                stopped.append(lab["name"])
            except LabError:
                pass
    return {"stopped": stopped}


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="factory-csrf" content="__CSRF_TOKEN__">
<title>Vulnerable Website Factory</title>
<style>
:root{color-scheme:dark;--bg:#0b0f17;--card:#131a26;--line:#233145;--ink:#e6edf6;--muted:#9fb2ca;--accent:#2563eb;--accent-ink:#60a5fa;--good:#2fbf71;--warn:#f5a623}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:860px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin:0 0 10px;font-weight:600}
.sub{color:var(--muted);margin:0 0 24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;margin:0 0 18px}
label{display:block;font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin:0 0 6px}
select,button{font:inherit;min-height:44px}
select{width:100%;padding:9px 10px;background:#0e1521;color:var(--ink);border:1px solid var(--line);border-radius:8px}
select:focus-visible,button:focus-visible,a:focus-visible,input:focus-visible{outline:2px solid var(--accent-ink);outline-offset:2px}
.row{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px}
.controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:16px}
button{padding:11px 18px;border-radius:9px;border:1px solid transparent;cursor:pointer;font-weight:600}
.primary{background:var(--accent);color:#fff}.ghost{background:transparent;border-color:var(--line);color:var(--ink)}
button:disabled{opacity:.5;cursor:not-allowed}
.check{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px;text-transform:none;letter-spacing:0;margin:0;min-height:44px}
.pick{font-size:14px;color:var(--ink);margin:14px 0 0}.pick b{color:var(--accent-ink)}
.badge{display:inline-block;margin-left:8px;padding:2px 8px;border-radius:6px;font-size:12px;font-weight:600;background:#241a10;border:1px solid #4d3a1f;color:var(--warn)}
pre{background:#0a0e16;border:1px solid var(--line);border-radius:8px;padding:12px;max-height:320px;overflow:auto;font-size:12.5px;white-space:pre-wrap;word-break:break-word;margin:0}
.url{display:none;margin-top:14px;padding:12px 14px;background:#10241a;border:1px solid #1f4d36;border-radius:9px}
.url a{color:var(--good);font-weight:700;word-break:break-all}
.url a.wait{color:var(--warn);pointer-events:none;text-decoration:none}
.muted{color:var(--muted);margin:0 0 8px}.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:6px;margin-top:10px}
.cell{background:#0e1521;border:1px solid var(--line);border-radius:7px;padding:8px;text-align:center;font-size:12px}
.cell .n{font-size:17px;font-weight:700}.cell.zero .n{color:var(--warn)}.cell.some .n{color:var(--good)}
.banner{display:flex;align-items:center;gap:10px;padding:11px 14px;border-radius:9px;margin:0 0 18px;font-size:13.5px;border:1px solid var(--line)}
.banner.on{background:#10241a;border-color:#1f4d36;color:var(--good)}
.banner.off{background:#241a10;border-color:#4d3a1f;color:var(--warn)}
.banner .dot{width:9px;height:9px;border-radius:50%;background:currentColor;flex:0 0 auto}
.banner code{background:#0a0e16;border:1px solid var(--line);border-radius:5px;padding:1px 6px;color:var(--ink)}
.danger{background:#2a1215;border-color:#7f1d1d;color:#fca5a5}.danger:not(:disabled):hover{background:#3b1519}
.sm{min-height:36px;padding:6px 12px;font-size:13px}
.cardhead{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}.cardhead h2{margin:0}
.acts{display:flex;gap:8px;flex-wrap:wrap}
.lab{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 12px;margin-top:10px;background:#0e1521;border:1px solid var(--line);border-radius:9px}
.lab .nm{font-weight:700}.lab .meta{color:var(--muted);font-size:12.5px;margin-top:3px}.lab .links a{color:var(--good);font-size:13px;margin-right:12px;word-break:break-all}
.pill{display:inline-block;margin-left:8px;padding:1px 8px;border-radius:6px;font-size:11.5px;font-weight:600;border:1px solid var(--line);color:var(--muted)}
.pill.run{color:var(--good);border-color:#1f4d36}.pill.pub{color:var(--warn);border-color:#4d3a1f}
@media (max-width:640px){.row{grid-template-columns:1fr}}
</style></head><body><div class="wrap">
<h1>Vulnerable Website Factory</h1>
<p class="sub">Click build. The coverage matrix decides what to make &mdash; no prompt to write.</p>
<div class="banner off" id="status"><span class="dot"></span><span id="statustext">Checking your AI&hellip;</span></div>

<div class="card">
  <div class="row">
    <div><label for="industry">Industry</label><select id="industry"><option value="">Auto (least covered)</option></select></div>
    <div><label for="class">Vuln class</label><select id="class"><option value="">Auto</option></select></div>
    <div><label for="difficulty">Difficulty</label><select id="difficulty"><option value="">Auto</option></select></div>
  </div>
  <div class="controls">
    <button class="primary" id="build" type="button">Build &amp; deploy</button>
    <button class="ghost" id="preview" type="button">Preview pick</button>
    <button class="danger" id="stop" type="button" disabled>Stop lab</button>
    <label class="check" for="fast"><input type="checkbox" id="fast" checked> fast (chassis)</label>
    <label class="check" for="dry"><input type="checkbox" id="dry"> dry run (plan only, no agent)</label>
  </div>
  <p class="pick" id="pick"></p>
  <div class="url" id="urlbox"><span id="urlstate">Live:</span> <a id="urllink" target="_blank" rel="noopener noreferrer" tabindex="-1" aria-disabled="true"></a></div>
</div>

<div class="card">
  <div class="cardhead"><h2>Running labs</h2><div class="acts"><button class="ghost sm" id="labsrefresh" type="button">Refresh</button><button class="danger sm" id="stopall" type="button" disabled>Stop all</button></div></div>
  <p class="muted" id="labsnote" style="margin-top:8px">Loading&hellip;</p>
  <div id="labs"></div>
</div>

<div class="card">
  <h2>Activity</h2>
  <pre id="log" class="mono">Ready.</pre>
</div>

<div class="card">
  <h2>Coverage</h2>
  <p class="muted" id="covsum"></p>
  <div class="grid" id="cov"></div>
</div>
</div>
<script>
const $=s=>document.querySelector(s);
const CSRF=($('meta[name="factory-csrf"]')||{}).content||'';
const opt=(el,items)=>items.forEach(i=>{const o=document.createElement('option');o.value=i.id;o.textContent=i.label;el.appendChild(o)});
function sel(){return{industry:$('#industry').value,class:$('#class').value,difficulty:$('#difficulty').value}}
function postHeaders(){return{'Content-Type':'application/json','X-Factory-CSRF':CSRF}}
async function fetchJson(url,opts){const r=await fetch(url,opts);let d={};try{d=await r.json()}catch(e){}if(!r.ok)throw new Error(d.error||('Request failed ('+r.status+')'));return d}
async function loadOpts(){try{const d=await fetchJson('api/options');opt($('#industry'),d.industries||[]);opt($('#class'),d.classes||[]);opt($('#difficulty'),d.difficulties||[])}catch(e){$('#log').textContent='Failed to load options: '+e.message}}
async function loadCov(){try{const d=await fetchJson('api/coverage');$('#covsum').textContent=`${d.total_labs} labs built across ${d.total_cells} matrix cells`;const g=$('#cov');g.replaceChildren();for(const c of Object.keys(d.per_class||{})){const n=d.per_class[c];const el=document.createElement('div');el.className='cell '+(n?'some':'zero');const num=document.createElement('div');num.className='n';num.textContent=String(n);const lbl=document.createElement('div');lbl.textContent=c;el.append(num,lbl);g.appendChild(el)}}catch(e){$('#covsum').textContent='Failed to load coverage: '+e.message}}
async function loadStatus(){try{const d=await fetchJson('api/status');const b=$('#status'),t=$('#statustext');t.replaceChildren();if(d.connected){b.className='banner on';const bold=document.createElement('b');bold.textContent=d.label||d.provider||'custom command';t.append(document.createTextNode('AI connected: '),bold,document.createTextNode(' \u2014 ready to build & deploy.'))}else{b.className='banner off';const code=document.createElement('code');code.textContent=d.setup_cmd||'scripts/factory_setup.py';t.append(document.createTextNode('No AI connected. Run '),code,document.createTextNode(' to pick your AI and sign in. Preview and dry run still work without it.'))}}catch(e){}}
async function preview(){try{const q=new URLSearchParams(sel());const d=await fetchJson('api/plan?'+q);const s=d.selection;const p=$('#pick');p.replaceChildren();const bold=document.createElement('b');bold.textContent=s.class;p.append(document.createTextNode('Next: '),bold,document.createTextNode(` \u00b7 ${s.industry} \u00b7 ${s.difficulty}`));if(d.local_only){const badge=document.createElement('span');badge.className='badge';badge.textContent='local only (no public tunnel)';p.appendChild(badge)}}catch(e){$('#pick').textContent=e.message}}
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
function ago(t){const s=Math.max(0,Math.floor(Date.now()/1000)-t);if(s<60)return s+'s';if(s<3600)return Math.floor(s/60)+'m';return Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m'}
function clock(t){const d=t?new Date(t*1000):new Date();return d.toLocaleTimeString([], {hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})}
function stamped(lines,stamps){return lines.map((ln,i)=>clock(stamps&&stamps[i])+'  '+ln).join('\\n')}
function logLine(msg){const log=$('#log');log.textContent+='\\n'+clock()+'  '+msg;log.scrollTop=log.scrollHeight}
function linkTo(url,prefix){const a=el('a',null,prefix+url);a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a}
let labsKey='',labsTimer=null,labsInFlight=false,labsPending=false;
const busyLabs=new Map();
function markBusy(key,delta){const n=(busyLabs.get(key)||0)+delta;if(n>0)busyLabs.set(key,n);else busyLabs.delete(key)}
async function labAction(path,body,btn,busy){const name=body&&body.name;const row=btn.closest('.lab');const btns=row?[...row.querySelectorAll('button')]:[btn];const prev=btns.map(b=>({b,d:b.disabled,t:b.textContent}));if(name)markBusy(name,1);btns.forEach(b=>b.disabled=true);btn.textContent=busy;try{await fetchJson(path,{method:'POST',headers:postHeaders(),body:JSON.stringify(body)})}catch(e){if(name)markBusy(name,-1);$('#labsnote').textContent=e.message;prev.forEach(({b,d,t})=>{b.disabled=d;b.textContent=t});labsKey='';return}if(name)markBusy(name,-1);labsKey='';loadLabs();loadCov()}
function renderLabs(d){if(busyLabs.size)return;const key=JSON.stringify(d)+Math.floor(Date.now()/60000);if(key===labsKey)return;labsKey=key;const box=$('#labs'),note=$('#labsnote');box.replaceChildren();const labs=d.labs||[];const live=labs.filter(l=>l.status==='running'||l.tunnel);$('#stopall').disabled=!live.length;
  if(!d.docker)note.textContent='Docker is not reachable, so running labs cannot be checked.';
  else if(!labs.length)note.textContent='No labs deployed yet. A lab shows up here once it is running.';
  else note.textContent=live.length+' running, '+(labs.length-live.length)+' stopped. Stop closes the Cloudflare tunnel and removes the container; Delete also removes the image and generated files.';
  if(!live.length&&currentJob&&!$('#build').disabled){currentJob=null;setStopState(false,'Stop lab');$('#urlbox').style.display='none'}
  for(const l of labs){const isLive=l.status==='running'||l.tunnel;const row=el('div','lab'),info=el('div'),top=el('div');top.append(el('span','nm',l.name),el('span','pill'+(isLive?' run':''),l.status));if(l.public_url)top.append(el('span','pill pub','public via Cloudflare'));info.append(top);
    const meta=[l.mode==='compose'?'compose':'single container'];if(l.lab_dir)meta.push(l.lab_dir);if(isLive&&l.started_at)meta.push('up '+ago(l.started_at));info.append(el('div','meta',meta.join(' \u00b7 ')));
    const links=el('div','links');if(l.local_url)links.append(linkTo(l.local_url,'local: '));if(l.public_url)links.append(linkTo(l.public_url,'public: '));if(links.childNodes.length)info.append(links);
    const acts=el('div','acts'),stop=el('button','danger sm','Stop'),del=el('button','ghost sm','Delete');stop.type=del.type='button';stop.disabled=!isLive;
    stop.onclick=()=>labAction('api/labs/stop',{name:l.name},stop,'Stopping\u2026');
    del.onclick=()=>{if(!confirm('Delete '+l.name+'? This stops it and removes its container and image'+(l.deletes_files?' and the generated files in '+l.lab_dir:'')+'.'))return;labAction('api/labs/delete',{name:l.name},del,'Deleting\u2026')};
    acts.append(stop,del);row.append(info,acts);box.append(row)}}
async function loadLabs(){if(labsInFlight){labsPending=true;return}labsInFlight=true;try{renderLabs(await fetchJson('api/labs'))}catch(e){labsKey='';$('#labsnote').textContent='Failed to load labs: '+e.message}finally{labsInFlight=false;if(labsPending){labsPending=false;loadLabs()}}}
function scheduleLabs(){clearTimeout(labsTimer);labsTimer=setTimeout(async()=>{await loadLabs();scheduleLabs()},5000)}
async function stopAll(){if(!confirm('Stop every running lab and close all Cloudflare tunnels?'))return;const b=$('#stopall');markBusy('__all__',1);b.disabled=true;b.textContent='Stopping\u2026';try{await fetchJson('api/labs/stop-all',{method:'POST',headers:postHeaders(),body:'{}'})}catch(e){markBusy('__all__',-1);$('#labsnote').textContent=e.message;b.disabled=false;b.textContent='Stop all';labsKey='';return}markBusy('__all__',-1);b.textContent='Stop all';labsKey='';if(currentJob){pollGen++;clearTimeout(timer);timer=null;currentJob=null;setStopState(false,'Stop lab');resetBtn();$('#urlbox').style.display='none';logLine('all labs stopped')}loadLabs()}
let timer=null,currentJob=null,pollGen=0;
function resetBtn(){$('#build').disabled=false;$('#build').textContent='Build & deploy'}
function setStopState(enabled,label){const s=$('#stop');s.disabled=!enabled;s.textContent=label||'Stop lab'}
function setLinkState(url,ready){const link=$('#urllink');link.textContent=url;if(ready){link.setAttribute('href',url);link.removeAttribute('tabindex');link.removeAttribute('aria-disabled');link.classList.remove('wait')}else{link.removeAttribute('href');link.setAttribute('tabindex','-1');link.setAttribute('aria-disabled','true');link.classList.add('wait')}}
async function stopLab(){if(!currentJob)return;const jobId=currentJob;const prevLabel=$('#stop').textContent;setStopState(false,'Stopping\u2026');try{await fetchJson('api/build/stop?job_id='+encodeURIComponent(jobId),{method:'POST',headers:postHeaders(),body:'{}'})}catch(e){logLine('Failed to stop lab: '+e.message);setStopState(true,prevLabel);return}pollGen++;clearTimeout(timer);timer=null;$('#urlbox').style.display='none';logLine('lab stopped and torn down');currentJob=null;setStopState(false,'Stop lab');resetBtn();loadCov();preview();loadLabs()}
async function poll(id,since,gen){
  if(gen!==pollGen)return;
  let d;try{d=await fetchJson('api/build/log?job_id='+encodeURIComponent(id)+'&since='+since)}catch(e){if(gen===pollGen)timer=setTimeout(()=>poll(id,since,gen),1500);return}
  if(gen!==pollGen)return;
  if(d.lines&&d.lines.length){$('#log').textContent+=('\\n'+stamped(d.lines,d.stamps));$('#log').scrollTop=$('#log').scrollHeight;since=d.total}
  if(d.url){$('#urlbox').style.display='block';setStopState(true,'Stop lab');
    if(d.ready){$('#urlstate').textContent='Live:';setLinkState(d.url,true)}
    else if(d.probe_done){$('#urlstate').textContent='Live (could not verify):';setLinkState(d.url,true)}
    else{$('#urlstate').textContent='Warming up\u2026';setLinkState(d.url,false);$('#build').textContent='Warming up\u2026'}}
  if(d.status==='running'&&!d.url){const s=d.elapsed||0;$('#build').textContent='Building\u2026 ('+Math.floor(s/60)+':'+String(s%60).padStart(2,'0')+')'}
  if(d.status==='error'){logLine('BUILD FAILED (see the lines above)')}
  if(d.ready||d.probe_done||d.status!=='running'){resetBtn();if(d.status!=='running'&&!d.url){currentJob=null;setStopState(false,'Stop lab')}loadCov();preview();loadLabs();return}
  timer=setTimeout(()=>poll(id,since,gen),1000);
}
async function build(){$('#build').disabled=true;$('#build').textContent='Building\u2026';const prevLog=$('#log').textContent;$('#log').textContent=clock()+'  Starting\u2026';const body={...sel(),dry_run:$('#dry').checked,chassis:$('#fast').checked};try{const d=await fetchJson('api/build',{method:'POST',headers:postHeaders(),body:JSON.stringify(body)});pollGen++;clearTimeout(timer);timer=null;$('#urlbox').style.display='none';currentJob=d.job_id;setStopState(true,'Cancel build');poll(d.job_id,0,pollGen)}catch(e){$('#log').textContent=(prevLog&&currentJob?prevLog+'\\n':'')+e.message;resetBtn()}}
async function resume(){try{const d=await fetchJson('api/build/current');if(!d.job_id||currentJob)return;currentJob=d.job_id;$('#build').disabled=true;$('#log').textContent=clock()+'  Reconnected to the current build';setStopState(true,'Cancel build');poll(d.job_id,0,++pollGen)}catch(e){}}
$('#preview').onclick=preview;$('#build').onclick=build;$('#stop').onclick=stopLab;
$('#labsrefresh').onclick=loadLabs;$('#stopall').onclick=stopAll;
loadOpts().then(preview);loadCov();loadStatus();resume();loadLabs().then(scheduleLabs);
</script></body></html>"""


def render_page() -> str:
    return PAGE.replace("__CSRF_TOKEN__", CSRF_TOKEN)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quieter
        pass

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bound_host(self) -> str:
        return str(getattr(self.server, "bound_host", None) or self.server.server_address[0])

    def _check_host(self) -> bool:
        if not check_host_header(self.headers.get("Host"), self._bound_host()):
            self._json({"error": "forbidden host"}, 403)
            return False
        return True

    def _authorized(self, q) -> bool:
        return check_token(
            os.environ.get("FACTORY_WEB_TOKEN"),
            header=self.headers.get("X-Factory-Token"),
            query=q.get("token"),
            cookie_header=self.headers.get("Cookie"),
            auth_header=self.headers.get("Authorization"),
        )

    def _has_bearer_auth(self) -> bool:
        expected = os.environ.get("FACTORY_WEB_TOKEN")
        if not expected:
            return False
        token = _bearer_token(self.headers.get("Authorization"))
        return bool(token) and _const_eq(token, expected)

    def _check_post_guards(self) -> bool:
        ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ct != "application/json":
            self._json({"error": "Content-Type must be application/json"}, 415)
            return False
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            self._json({"error": "cross-site request blocked"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin is not None:
            parsed_origin = urlparse(origin.strip())
            req_host = _parse_host_header(self.headers.get("Host"))
            orig_host = _parse_host_header(parsed_origin.netloc) if parsed_origin.scheme in ("http", "https") else None
            if req_host is None or orig_host is None or req_host != orig_host:
                self._json({"error": "origin mismatch"}, 403)
                return False
        if not self._has_bearer_auth():
            csrf = self.headers.get("X-Factory-CSRF") or ""
            if not csrf or not _const_eq(csrf, CSRF_TOKEN):
                self._json({"error": "invalid or missing CSRF token"}, 403)
                return False
        return True

    def _read_json_body(self) -> dict | None:
        """The request body as a JSON object, or None after sending the error response."""
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            length = 0
        else:
            try:
                length = int(raw_len.strip())
            except ValueError:
                self._json({"error": "invalid Content-Length"}, 400)
                return None
        if length < 0:
            self._json({"error": "invalid Content-Length"}, 400)
            return None
        if length > MAX_BODY_BYTES:
            self._json({"error": "request body too large"}, 413)
            return None
        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            opts = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json({"error": "bad json"}, 400)
            return None
        if not isinstance(opts, dict):
            self._json({"error": "json body must be an object"}, 400)
            return None
        return opts

    def do_GET(self):
        if not self._check_host():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self._authorized(q):
            return self._json({"error": "unauthorized: append ?token=YOUR_TOKEN (FACTORY_WEB_TOKEN)"}, 401)
        try:
            if u.path in ("/", "/index.html"):
                web_token = os.environ.get("FACTORY_WEB_TOKEN")
                if web_token and q.get("token") and _const_eq(q["token"], web_token):
                    cookie = f"ftoken={quote(web_token, safe='')}; Path=/; HttpOnly; SameSite=Strict"
                    proto = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
                    if proto == "https" or getattr(self.server, "secure_cookie", False):
                        cookie += "; Secure"
                    self.send_response(303)
                    self._send_security_headers()
                    self.send_header("Set-Cookie", cookie)
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = render_page().encode("utf-8")
                self.send_response(200)
                self._send_security_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/status":
                self._json(agent_status())
            elif u.path == "/api/options":
                self._json(options_payload())
            elif u.path == "/api/coverage":
                self._json(coverage_payload())
            elif u.path == "/api/plan":
                self._json(plan_payload(q.get("industry"), q.get("class"), q.get("difficulty")))
            elif u.path == "/api/labs":
                self._json(list_labs())
            elif u.path == "/api/build/current":
                self._json(current_job_payload())
            elif u.path == "/api/build/log":
                with JOBS_LOCK:
                    job = JOBS.get(q.get("job_id", ""))
                if not job:
                    self._json({"error": "unknown job"}, 404)
                else:
                    try:
                        since = max(0, int(q.get("since", "0")))
                    except ValueError:
                        since = 0
                    self._json(job.snapshot(since))
            else:
                self._json({"error": "not found"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)

    def do_POST(self):
        if not self._check_host():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self._authorized(q):
            return self._json({"error": "unauthorized"}, 401)
        if not self._check_post_guards():
            return
        if u.path == "/api/build/stop":
            with JOBS_LOCK:
                job = JOBS.get(q.get("job_id", ""))
            if not job:
                return self._json({"error": "unknown job"}, 404)
            job.stop()
            return self._json({"stopped": True})
        if u.path not in ("/api/build", "/api/labs/stop", "/api/labs/delete", "/api/labs/stop-all"):
            return self._json({"error": "not found"}, 404)

        opts = self._read_json_body()
        if opts is None:
            return

        if u.path.startswith("/api/labs/"):
            try:
                if u.path == "/api/labs/stop":
                    return self._json(stop_lab(opts.get("name")))
                if u.path == "/api/labs/delete":
                    rf = opts.get("remove_files")
                    if rf is not None and not isinstance(rf, bool):
                        return self._json({"error": "remove_files must be a boolean"}, 400)
                    return self._json(delete_lab(opts.get("name"), remove_files=True if rf is None else rf))
                return self._json(stop_all_labs())
            except LabError as exc:
                return self._json({"error": str(exc)}, exc.code)

        for field in ("industry", "class", "difficulty", "protocol"):
            val = opts.get(field)
            if val is not None and not isinstance(val, str):
                return self._json({"error": f"{field} must be a string"}, 400)

        if "workdir" in opts and opts["workdir"] is not None:
            raw_wd = opts["workdir"]
            if not isinstance(raw_wd, str):
                return self._json({"error": "workdir must be a string"}, 400)
            runs_root = (ROOT / "runs").resolve()
            candidate = (Path(raw_wd) if os.path.isabs(raw_wd) else (ROOT / raw_wd)).resolve()
            if not candidate.is_relative_to(runs_root):
                return self._json({"error": "workdir must resolve inside runs/"}, 400)
            opts["workdir"] = str(candidate)

        opts["vuln_class"] = opts.pop("class", None)
        try:
            cmd = build_cmd(opts)
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)

        with JOBS_LOCK:
            if any(existing.is_running() for existing in JOBS.values()):
                return self._json({"error": "another build or lab is already running; stop it first"}, 409)
            _prune_finished_jobs_locked()
            job = Job(cmd)
            JOBS[job.id] = job
        job.start()
        self._json({"job_id": job.id})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--secure-cookie", action="store_true", help="set Secure attribute on auth cookie")
    ap.add_argument(
        "--unsafe-no-auth",
        action="store_true",
        help="allow binding a non-loopback host without FACTORY_WEB_TOKEN (unsafe)",
    )
    args = ap.parse_args(argv)

    web_token = os.environ.get("FACTORY_WEB_TOKEN")
    try:
        _validate_web_token(web_token)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not is_loopback_host(args.host) and not web_token and not args.unsafe_no_auth:
        print(
            f"error: refusing to bind non-loopback host {args.host!r} without FACTORY_WEB_TOKEN. "
            "Set FACTORY_WEB_TOKEN (or pass --unsafe-no-auth if you accept the risk).",
            file=sys.stderr,
        )
        return 2

    fs.load_agent_env()  # pick up a FACTORY_AGENT_CMD saved by scripts/factory_setup.py
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.bound_host = args.host  # type: ignore[attr-defined]
    srv.secure_cookie = args.secure_cookie  # type: ignore[attr-defined]

    prev_sigterm = None
    if threading.current_thread() is threading.main_thread():
        def _handle_sigterm(_signum, _frame):
            threading.Thread(target=srv.shutdown, daemon=True).start()
        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    agent = "set" if (os.environ.get("FACTORY_AGENT_CMD") or fs.read_agent_env().get("FACTORY_AGENT_CMD")) else "NOT set (Preview/dry run only)"
    token = "REQUIRED (FACTORY_WEB_TOKEN set)" if web_token else "open (localhost)"
    if not is_loopback_host(args.host) and not web_token:
        print("WARNING: binding a non-loopback host with --unsafe-no-auth — anyone who can reach "
              f"{args.host}:{args.port} can run builds.", file=sys.stderr)
    print(f"Factory console on http://{args.host}:{args.port}  (agent: {agent}; auth: {token})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
        _stop_all_jobs()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
