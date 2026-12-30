#!/usr/bin/env python3
"""Dynamic gate for a single-container lab: build both variants and run the dual oracle.

  scripts/verify_lab.py runs/insurance-v04-easy

1. Builds the vulnerable and secure images (--build-arg LAB_VARIANT=...). Chassis labs build
   the chassis image first if it is missing or stale (scripts/chassis.py ensure).
2. Starts both on free 127.0.0.1 ports with one fresh random flag (passed via --env-file).
3. Runs oracle/oracle.py --expect vulnerable against the first and --expect blocked against the
   second, and checks neither container's log contains the flag.
4. Tears everything down and writes a redacted summary to artifacts/evidence/verify.json.

Exit status: 0 = both passes passed, 1 = a check failed, 2 = usage/build failure.
Honors FACTORY_DOCKER (e.g. "sudo docker").
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import chassis  # noqa: E402

_FROM_RE = re.compile(r"^FROM\s+(.*)$", re.IGNORECASE)
_ARG_CHASSIS_RE = re.compile(r"^ARG\s+CHASSIS_IMAGE\s*=\s*(.+)$", re.IGNORECASE)
_CHASSIS_REF_RE = re.compile(
    rf"^(?:[^\s/]+/)?{re.escape(chassis.IMAGE_NAME)}(?:[:@]|$)",
    re.IGNORECASE,
)


def _docker() -> list[str]:
    return shlex.split(os.environ.get("FACTORY_DOCKER") or "docker") or ["docker"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_PORT_PUBLISH_MARKERS = (
    "ports are not available",
    "port is already allocated",
    "address already in use",
    "/forwards/expose",
)


def port_publish_failed(stderr: str) -> bool:
    """True when Docker refused to publish a host port (often Docker Desktop on WSL)."""
    text = (stderr or "").lower()
    return any(marker in text for marker in _PORT_PUBLISH_MARKERS)


def _flag_leak_forms(flag: str) -> list[str]:
    forms = [
        flag,
        urllib.parse.quote(flag, safe=""),
        base64.b64encode(flag.encode("utf-8")).decode("ascii"),
        flag.encode("utf-8").hex(),
    ]
    if flag.startswith("FLAG{") and flag.endswith("}") and len(flag) > 6:
        inner = flag[5:-1]
        forms.extend([
            inner,
            urllib.parse.quote(inner, safe=""),
        ])
    return sorted({f for f in forms if f}, key=len, reverse=True)


def _contains_flag(text: str, flag: str) -> bool:
    return any(form in text for form in _flag_leak_forms(flag))


def _redact_flag(text: str, flag: str) -> str:
    redacted = text
    for form in _flag_leak_forms(flag):
        redacted = redacted.replace(form, "FLAG{redacted}")
    return redacted


def _wait_healthy(
    port: int,
    docker: list[str] | None = None,
    name: str | None = None,
    timeout: float = 60.0,
) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        if docker and name:
            try:
                insp = _run(
                    [*docker, "inspect", "-f", "{{.State.Running}}", name],
                    capture_output=True,
                    timeout=10,
                )
                if insp.returncode == 0 and insp.stdout.strip().lower() == "false":
                    return False
            except (OSError, subprocess.SubprocessError):
                pass
        time.sleep(0.5)
    return False


def uses_chassis(lab: Path) -> bool:
    dockerfile = lab / "Dockerfile"
    if not dockerfile.is_file():
        return False
    raw = dockerfile.read_text(encoding="utf-8", errors="replace")
    joined = re.sub(r"\\\r?\n", " ", raw)
    chassis_arg: str | None = None
    final_from_ref: str | None = None
    for line in joined.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        arg_m = _ARG_CHASSIS_RE.match(stripped)
        if arg_m:
            val = arg_m.group(1).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
                val = val[1:-1]
            chassis_arg = val.strip()
            continue
        from_m = _FROM_RE.match(stripped)
        if from_m:
            tokens = from_m.group(1).split()
            idx = 0
            while idx < len(tokens) and tokens[idx].startswith("--"):
                idx += 1
            if idx < len(tokens):
                final_from_ref = tokens[idx]
    if not final_from_ref:
        return False
    resolved = final_from_ref
    if chassis_arg is not None:
        resolved = resolved.replace("${CHASSIS_IMAGE}", chassis_arg).replace("$CHASSIS_IMAGE", chassis_arg)
    return bool(_CHASSIS_REF_RE.match(resolved))


def _run(cmd: list[str], *, timeout: float | None = None, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", timeout=timeout, **kw)


def verify(lab: Path, *, keep: bool = False, quiet_build: bool = True) -> dict:
    lab = lab.resolve()
    slug = re.sub(r"[^a-z0-9]+", "-", lab.name.lower()).strip("-")[:48].rstrip("-") or "lab"
    run_id = secrets.token_hex(4)
    docker = _docker()
    result: dict = {"lab": lab.name, "passes": {}, "passed": False}
    if not (lab / "Dockerfile").is_file() or not (lab / "oracle" / "oracle.py").is_file():
        result["error"] = "lab needs a Dockerfile and oracle/oracle.py"
        return result
    if uses_chassis(lab) and chassis.ensure() != 0:
        result["error"] = "could not build the chassis image"
        return result

    flag = "FLAG{" + secrets.token_urlsafe(24) + "}"
    result["flag_sha256"] = hashlib.sha256(flag.encode()).hexdigest()
    variants = (("vulnerable", "vulnerable"), ("secure", "blocked"))
    containers: list[str] = []
    images: list[str] = []

    old_sigterm = None
    in_main_thread = threading.current_thread() is threading.main_thread()
    if in_main_thread:
        def _handle_sigterm(_signum: int, _frame: object) -> None:
            raise SystemExit(143)
        old_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    try:
        with tempfile.TemporaryDirectory() as tmp:
            flag_file = Path(tmp) / "run.flag"
            flag_file.touch(mode=0o600)
            flag_file.write_text(f"LAB_FLAG={flag}\n", encoding="utf-8")
            try:
                started = time.monotonic()
                for variant, _ in variants:
                    image = f"vwf-verify-{slug}-{run_id}:{variant}"
                    images.append(image)
                    print(f"verify: building {variant} image", flush=True)
                    try:
                        out = _run(
                            [*docker, "build", "-q" if quiet_build else "--progress=auto",
                             "--build-arg", f"LAB_VARIANT={variant}", "-t", image, str(lab)],
                            capture_output=quiet_build,
                            timeout=600,
                        )
                    except subprocess.TimeoutExpired:
                        result["error"] = f"docker build ({variant}) timed out"
                        return result
                    except OSError as exc:
                        result["error"] = f"docker build ({variant}) failed: {exc}"
                        return result
                    if out.returncode != 0:
                        result["error"] = f"docker build ({variant}) failed"
                        if quiet_build:
                            print((out.stderr or out.stdout or "")[-4000:], file=sys.stderr)
                        return result
                result["build_seconds"] = round(time.monotonic() - started, 1)

                oracle_started = time.monotonic()
                for variant, expect in variants:
                    image = f"vwf-verify-{slug}-{run_id}:{variant}"
                    name = f"vwf-verify-{slug}-{run_id}-{variant}"
                    containers.append(name)
                    port = 0
                    for attempt in range(1, 6):
                        port = _free_port()
                        try:
                            _run([*docker, "rm", "-f", "--", name], capture_output=True, timeout=60)
                            run = _run(
                                [*docker, "run", "-d", "--name", name, "--label", "vwf.verify=1",
                                 "-p", f"127.0.0.1:{port}:3000", "--env-file", str(flag_file), image],
                                capture_output=True,
                                timeout=60,
                            )
                        except subprocess.TimeoutExpired:
                            result["error"] = f"docker run ({variant}) timed out"
                            return result
                        except OSError as exc:
                            result["error"] = f"docker run ({variant}) failed: {exc}"
                            return result
                        if run.returncode == 0:
                            break
                        if attempt < 5 and port_publish_failed(run.stderr or ""):
                            print(f"verify: docker could not publish port {port}; retrying ({attempt}/5)",
                                  flush=True)
                            continue
                        result["error"] = f"docker run ({variant}) failed: {(run.stderr or '').strip()[:300]}"
                        return result
                    if not _wait_healthy(port, docker, name):
                        try:
                            logs = _run([*docker, "logs", "--tail", "40", name], capture_output=True, timeout=60)
                            redacted = _redact_flag((logs.stdout or "") + (logs.stderr or ""), flag)
                            print(redacted[-3000:], file=sys.stderr)
                        except (OSError, subprocess.SubprocessError):
                            pass
                        result["error"] = f"{variant} build never became healthy"
                        return result
                    print(f"verify: oracle --expect {expect} against the {variant} build", flush=True)
                    try:
                        oracle = _run(
                            [sys.executable, str(lab / "oracle" / "oracle.py"), "--base-url",
                             f"http://127.0.0.1:{port}", "--flag-file", str(flag_file), "--expect", expect],
                            capture_output=True,
                            timeout=300,
                        )
                    except subprocess.TimeoutExpired as exc:
                        raw_out = exc.stdout or ""
                        raw_err = exc.stderr or ""
                        if isinstance(raw_out, bytes):
                            raw_out = raw_out.decode("utf-8", errors="replace")
                        if isinstance(raw_err, bytes):
                            raw_err = raw_err.decode("utf-8", errors="replace")
                        text = _redact_flag(raw_out + raw_err, flag)
                        if text:
                            print(text, flush=True)
                        oracle_passed = False
                        failed_checks = ["oracle timed out"]
                    else:
                        text = _redact_flag((oracle.stdout or "") + (oracle.stderr or ""), flag)
                        print(text, flush=True)
                        oracle_passed = oracle.returncode == 0
                        failed_checks = [ln[6:] for ln in text.splitlines() if ln.startswith("FAIL  ")]
                        if not oracle_passed and not failed_checks:
                            non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
                            summary = non_empty[-1][:240] if non_empty else f"oracle exited {oracle.returncode}"
                            failed_checks = [summary]

                    try:
                        logs = _run([*docker, "logs", name], capture_output=True, timeout=60)
                        combined_logs = (logs.stdout or "") + (logs.stderr or "")
                        log_clean = logs.returncode == 0 and not _contains_flag(combined_logs, flag)
                    except (OSError, subprocess.SubprocessError):
                        log_clean = False

                    result["passes"][variant] = {
                        "expect": expect,
                        "oracle_passed": oracle_passed,
                        "logs_flag_free": log_clean,
                        "failed_checks": failed_checks,
                    }
                    try:
                        rm = _run([*docker, "rm", "-f", "--", name], capture_output=True, timeout=60)
                        if rm.returncode == 0 and name in containers:
                            containers.remove(name)
                    except (OSError, subprocess.SubprocessError):
                        pass

                result["oracle_seconds"] = round(time.monotonic() - oracle_started, 1)
                result["passed"] = all(
                    p["oracle_passed"] and p["logs_flag_free"] for p in result["passes"].values()
                )
                return result
            finally:
                for name in list(containers):
                    try:
                        _run([*docker, "rm", "-f", "--", name], capture_output=True, timeout=60)
                    except (OSError, subprocess.SubprocessError):
                        pass
                if not keep:
                    for image in list(images):
                        try:
                            _run([*docker, "rmi", "-f", image], capture_output=True, timeout=60)
                        except (OSError, subprocess.SubprocessError):
                            pass
    finally:
        if in_main_thread and old_sigterm is not None:
            signal.signal(signal.SIGTERM, old_sigterm)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lab_dir", type=Path)
    ap.add_argument("--keep-images", action="store_true", help="keep the vwf-verify-* images afterwards")
    ap.add_argument("--verbose-build", action="store_true", help="stream docker build output")
    ap.add_argument("--no-evidence", action="store_true", help="do not write artifacts/evidence/verify.json")
    args = ap.parse_args(argv)
    if not args.lab_dir.is_dir():
        print(f"not a directory: {args.lab_dir}", file=sys.stderr)
        return 2
    result = verify(args.lab_dir, keep=args.keep_images, quiet_build=not args.verbose_build)
    if not args.no_evidence:
        evidence = args.lab_dir / "artifacts" / "evidence" / "verify.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if "error" in result:
        print(f"verify: ERROR {result['error']}", file=sys.stderr)
        return 2
    print("verify: PASS" if result["passed"] else "verify: FAIL")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
