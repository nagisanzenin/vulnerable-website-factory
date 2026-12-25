#!/usr/bin/env python3
"""Local control panel (the "button") for the factory.

Open it in a browser, optionally pick an industry/class/difficulty, and click Build. The machine
then does the deterministic loop for you: pick the least-covered coverage cell -> generate the
prompt -> run your headless coding agent (FACTORY_AGENT_CMD) to build the lab -> verify with
check_lab.py -> register -> stand it up on a Cloudflare tunnel. The live URL appears in the page.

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
import signal
import subprocess
import sys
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
        self.status = "running"  # running | done | error | stopped
        self.url: str | None = None
        self.ready = False        # public/local URL has answered 200
        self.probe_done = False   # readiness probe finished (ready or timed out)
        self.proc: subprocess.Popen | None = None
        self.started = time.monotonic()
        self._last_out = self.started
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

    def is_running(self) -> bool:
        with self._lock:
            return self.status == "running"

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _heartbeat(self) -> None:
        """Append a heartbeat line when the build goes quiet, so the panel always shows it's alive
        (the agent stage can run for minutes with little output)."""
        while not self._stop_event.wait(5):
            with self._lock:
                if self.status != "running":
                    return
                if time.monotonic() - self._last_out >= 15:
                    elapsed = int(time.monotonic() - self.started)
                    self.lines.append(f"... still working ({elapsed}s elapsed)")
                    self._last_out = time.monotonic()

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
                    self.lines.append(f"failed to start: {exc}")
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
                    self.lines.append(line)
                    self._last_out = time.monotonic()
                    if in_run_lab:
                        pm = _PUBLIC_URL_RE.match(line)
                        if pm and not self.url:
                            self.url = pm.group(1)
                            self.lines.append("checking the public URL is reachable...")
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
                            self.lines.append("public URL is ready (200 OK)")
                        return
            except Exception:
                pass
            if self._stop_event.wait(1):
                return
        with self._lock:
            if self.status != "running":
                return
            if not self.ready:
                self.lines.append("could not confirm the public URL within the time limit")
            self.probe_done = True

    def snapshot(self, since: int) -> dict:
        since = max(0, since)
        with self._lock:
            return {"status": self.status, "url": self.url, "ready": self.ready,
                    "probe_done": self.probe_done, "elapsed": int(time.monotonic() - self.started),
                    "lines": self.lines[since:], "total": len(self.lines)}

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
        docker = shlex.split(os.environ.get("FACTORY_DOCKER", "docker"))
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
                        self.lines.append("teardown skipped: lab dir outside factory root")
            elif name and _CONTAINER_NAME_RE.fullmatch(name):
                subprocess.run([*docker, "rm", "-f", "--", name], timeout=120,
                               stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        except Exception as exc:  # pragma: no cover - teardown is best-effort
            with self._lock:
                self.lines.append(f"teardown warning: {exc}")
        with self._lock:
            self.lines.append("lab stopped and torn down")


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.Lock()


def _prune_finished_jobs_locked() -> None:
    finished_ids = [jid for jid, job in JOBS.items() if not job.is_running()]
    excess = len(finished_ids) - MAX_FINISHED_JOBS
    for jid in finished_ids[: max(0, excess)]:
        JOBS.pop(jid, None)


def _stop_all_jobs() -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        if job.is_running():
            job.stop()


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
    <button class="ghost" id="stop" type="button" disabled>Stop lab</button>
    <label class="check" for="dry"><input type="checkbox" id="dry"> dry run (plan only, no agent)</label>
  </div>
  <p class="pick" id="pick"></p>
  <div class="url" id="urlbox"><span id="urlstate">Live:</span> <a id="urllink" target="_blank" rel="noopener noreferrer" tabindex="-1" aria-disabled="true"></a></div>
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
let timer=null,currentJob=null,pollGen=0;
function resetBtn(){$('#build').disabled=false;$('#build').textContent='Build & deploy'}
function setStopState(enabled,label){const s=$('#stop');s.disabled=!enabled;s.textContent=label||'Stop lab'}
function setLinkState(url,ready){const link=$('#urllink');link.textContent=url;if(ready){link.setAttribute('href',url);link.removeAttribute('tabindex');link.removeAttribute('aria-disabled');link.classList.remove('wait')}else{link.removeAttribute('href');link.setAttribute('tabindex','-1');link.setAttribute('aria-disabled','true');link.classList.add('wait')}}
async function stopLab(){if(!currentJob)return;const jobId=currentJob;const prevLabel=$('#stop').textContent;setStopState(false,'Stopping\u2026');try{await fetchJson('api/build/stop?job_id='+encodeURIComponent(jobId),{method:'POST',headers:postHeaders(),body:'{}'})}catch(e){$('#log').textContent+='\nFailed to stop lab: '+e.message;setStopState(true,prevLabel);return}pollGen++;clearTimeout(timer);timer=null;$('#urlbox').style.display='none';$('#log').textContent+='\nlab stopped and torn down';currentJob=null;setStopState(false,'Stop lab');resetBtn();loadCov();preview()}
async function poll(id,since,gen){
  if(gen!==pollGen)return;
  let d;try{d=await fetchJson('api/build/log?job_id='+encodeURIComponent(id)+'&since='+since)}catch(e){if(gen===pollGen)timer=setTimeout(()=>poll(id,since,gen),1500);return}
  if(gen!==pollGen)return;
  if(d.lines&&d.lines.length){$('#log').textContent+=('\n'+d.lines.join('\n'));$('#log').scrollTop=$('#log').scrollHeight;since=d.total}
  if(d.url){$('#urlbox').style.display='block';setStopState(true,'Stop lab');
    if(d.ready){$('#urlstate').textContent='Live:';setLinkState(d.url,true)}
    else if(d.probe_done){$('#urlstate').textContent='Live (could not verify):';setLinkState(d.url,true)}
    else{$('#urlstate').textContent='Warming up\u2026';setLinkState(d.url,false);$('#build').textContent='Warming up\u2026'}}
  if(d.status==='running'&&!d.url){const s=d.elapsed||0;$('#build').textContent='Building\u2026 ('+Math.floor(s/60)+':'+String(s%60).padStart(2,'0')+')'}
  if(d.ready||d.probe_done||d.status!=='running'){resetBtn();if(d.status!=='running'&&!d.url){currentJob=null;setStopState(false,'Stop lab')}loadCov();preview();return}
  timer=setTimeout(()=>poll(id,since,gen),1000);
}
async function build(){$('#build').disabled=true;$('#build').textContent='Building\u2026';const prevLog=$('#log').textContent;$('#log').textContent='Starting\u2026';const body={...sel(),dry_run:$('#dry').checked};try{const d=await fetchJson('api/build',{method:'POST',headers:postHeaders(),body:JSON.stringify(body)});pollGen++;clearTimeout(timer);timer=null;$('#urlbox').style.display='none';currentJob=d.job_id;setStopState(true,'Cancel build');poll(d.job_id,0,pollGen)}catch(e){$('#log').textContent=(prevLog&&currentJob?prevLog+'\n':'')+e.message;resetBtn()}}
$('#preview').onclick=preview;$('#build').onclick=build;$('#stop').onclick=stopLab;
loadOpts().then(preview);loadCov();loadStatus();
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
        if u.path != "/api/build":
            return self._json({"error": "not found"}, 404)

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            length = 0
        else:
            try:
                length = int(raw_len.strip())
            except ValueError:
                return self._json({"error": "invalid Content-Length"}, 400)
        if length < 0:
            return self._json({"error": "invalid Content-Length"}, 400)
        if length > MAX_BODY_BYTES:
            return self._json({"error": "request body too large"}, 413)

        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            opts = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json({"error": "bad json"}, 400)
        if not isinstance(opts, dict):
            return self._json({"error": "json body must be an object"}, 400)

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
