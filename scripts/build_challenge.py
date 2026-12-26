#!/usr/bin/env python3
"""Orchestrate one end-to-end challenge build: select -> prompt -> (agent build) -> verify ->
register -> deploy. This is the glue that turns the deterministic selector into a hands-off
pipeline; the only non-deterministic stage is the agent build, which is pluggable via
``--agent-cmd`` (or FACTORY_AGENT_CMD / .factory/agent.env) so any coding-agent CLI can fill it.

Stages:
  1. select      scripts/select_challenge.py picks the least-covered cell
  2. generate    non-expert cells: scripts/new_lab.py writes a runnable chassis lab with everything
                 except the vulnerability (references/15-chassis-lab.md); --no-chassis skips this
  3. prompt      the prompt is written to <workdir>/BUILD_PROMPT.txt (chassis labs get a short one
                 that covers only the work left)
  4. build       run --agent-cmd to build the lab (or stop here for a manual/worker build)
  5. verify      scripts/check_lab.py, plus scripts/verify_lab.py (both builds + dual oracle in
                 Docker) for chassis labs, or compose + artifact checks (gate). On failure the agent
                 gets the gate output and up to --fix-rounds more attempts.
  6. register    append/promote a row in coverage/registry.json (so the next selection accounts for it)
  7. deploy      scripts/run-lab.sh [--tunnel] (optional)

Examples:
  # plan only: choose the cell and write the prompt, do nothing else
  scripts/build_challenge.py --workdir runs --dry-run

  # full hands-off loop with a coding-agent CLI ({prompt_file}, {workdir}, {slug}, {lab_dir})
  scripts/build_challenge.py --workdir runs --industry education \
    --agent-cmd 'my-agent --file {prompt_file} --cwd {workdir}' --register --deploy

  # resume after a manual/worker build: verify an existing lab, then register + deploy
  scripts/build_challenge.py --verify-only runs/education-v05-easy \
    --class V05 --industry education --difficulty easy --register --deploy
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import factory_setup as fs  # noqa: E402
import new_lab  # noqa: E402
import select_challenge as sc  # noqa: E402
import verify_lab  # noqa: E402

DEFAULT_REGISTRY = ROOT / "coverage" / "registry.json"
DEFAULT_TAXONOMY = ROOT / "coverage" / "taxonomy.json"
COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
VALID_PROTOCOLS = ("auto", "quic", "http2")
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv"}
GATE_TAIL_LINES = 80


def _has_compose(directory: Path) -> bool:
    return any((directory / name).is_file() for name in COMPOSE_FILES)


def _find_lab_dir(workdir: Path, slug: str) -> Path:
    """Locate the built lab: <workdir>/<slug> if present, else <workdir> if it looks like a lab."""
    candidate = workdir / slug
    if candidate.is_dir():
        return candidate
    if (workdir / "Dockerfile").is_file() or _has_compose(workdir):
        return workdir
    return candidate


def _unique_slug(registry: dict, industry: str, vuln_class: str, difficulty: str,
                 workdir: Path | None = None) -> str:
    """A slug not in the registry and, when workdir is given, not already a folder there."""
    base = f"{industry}-{vuln_class.lower()}-{difficulty}"
    existing = {lab.get("id") for lab in registry.get("labs", [])}

    def taken(slug: str) -> bool:
        return slug in existing or (workdir is not None and (workdir / slug).exists())

    if not taken(base):
        return base
    n = 2
    while taken(f"{base}-{n}"):
        n += 1
    return f"{base}-{n}"


def render_agent_cmd(
    template: str,
    *,
    prompt_file: str | Path,
    workdir: str | Path,
    slug: str,
    lab_dir: str | Path,
) -> str:
    """Safely substitute ONLY {prompt_file}, {workdir}, {slug}, {lab_dir} with shell quoting.

    Preserves arbitrary literal braces (e.g. JSON or jq expressions) and safely handles
    placeholders inside double quotes, single quotes, or ``$(...)`` command substitutions so
    spaces and shell metacharacters in paths cannot inject commands.
    """
    tokens = {
        "{prompt_file}": str(prompt_file),
        "{workdir}": str(workdir),
        "{slug}": str(slug),
        "{lab_dir}": str(lab_dir),
    }
    quoted = {k: shlex.quote(v) for k, v in tokens.items()}

    out: list[str] = []
    stack: list[str] = ["NORMAL"]
    i = 0
    n = len(template)

    while i < n:
        state = stack[-1]
        if state == "NORMAL":
            matched = False
            for tok, qval in quoted.items():
                for wrap in (f'"{tok}"', f"'{tok}'", tok):
                    if template.startswith(wrap, i):
                        out.append(qval)
                        i += len(wrap)
                        matched = True
                        break
                if matched:
                    break
            if matched:
                continue
            ch = template[i]
            if ch == "\\" and i + 1 < n:
                out.append(template[i : i + 2])
                i += 2
            elif ch == "'":
                stack.append("SQUOTE")
                out.append(ch)
                i += 1
            elif ch == '"':
                stack.append("DQUOTE")
                out.append(ch)
                i += 1
            elif ch == "$" and i + 1 < n and template[i + 1] == "(":
                stack.append("NORMAL")
                out.append("$(")
                i += 2
            elif ch == ")" and len(stack) > 1:
                stack.pop()
                out.append(ch)
                i += 1
            else:
                out.append(ch)
                i += 1
        elif state == "DQUOTE":
            matched = False
            for tok, qval in quoted.items():
                if template.startswith(tok, i):
                    out.append(f'"{qval}"')
                    i += len(tok)
                    matched = True
                    break
            if matched:
                continue
            ch = template[i]
            if ch == "\\" and i + 1 < n:
                out.append(template[i : i + 2])
                i += 2
            elif ch == '"':
                stack.pop()
                out.append(ch)
                i += 1
            elif ch == "$" and i + 1 < n and template[i + 1] == "(":
                stack.append("NORMAL")
                out.append("$(")
                i += 2
            else:
                out.append(ch)
                i += 1
        else:  # SQUOTE
            matched = False
            for tok, qval in quoted.items():
                if template.startswith(tok, i):
                    out.append(f"'{qval}'")
                    i += len(tok)
                    matched = True
                    break
            if matched:
                continue
            ch = template[i]
            if ch == "'":
                stack.pop()
            out.append(ch)
            i += 1

    return "".join(out)


def _has_dockerfile(lab_dir: Path) -> bool:
    if (lab_dir / "Dockerfile").is_file():
        return True
    for path in lab_dir.rglob("Dockerfile"):
        if any(part in _SKIP_DIRS for part in path.relative_to(lab_dir).parts):
            continue
        if path.is_file():
            return True
    return False


_QUIET_EVENT_TYPES = {"system", "user", "rate_limit_event", "stream_event"}
_INFRA_ERROR_PREFIX = "verify: ERROR "
_INFRA_VERIFY_MARKERS = (
    "could not build the chassis image",
    "docker run (",
    "timed out",
    "cannot connect to the docker daemon",
    "is the docker daemon running",
    "verify_lab.py exited 2",
)


def format_agent_line(line: str) -> list[str]:
    """Turn one line of agent output into readable progress lines. Claude Code's stream-json
    events are summarised; anything else passes through unchanged."""
    try:
        event = json.loads(line)
    except (ValueError, TypeError):
        return [line]
    if not isinstance(event, dict):
        return [line]
    kind = event.get("type")
    if not isinstance(kind, str):
        return [line]
    if kind == "result":
        detail = event.get("result") or event.get("subtype") or "unknown error"
        return [f"agent failed: {detail}" if event.get("is_error") else "agent finished"]
    if kind == "error":
        err = event.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or json.dumps(err)
        elif isinstance(err, str) and err:
            msg = err
        else:
            msg = event.get("message") or line
        return [f"agent error: {msg}"]
    if kind in _QUIET_EVENT_TYPES:
        return []
    if kind != "assistant":
        return [line]
    msg = event.get("message")
    if not isinstance(msg, dict):
        return []
    content = msg.get("content")
    if not isinstance(content, list):
        return []
    out: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text = block.get("text")
            if isinstance(text, str):
                out += [t for t in text.splitlines() if t.strip()]
        elif btype == "tool_use":
            args = block.get("input")
            detail = ""
            if isinstance(args, dict):
                detail = next(
                    (str(args[k]) for k in ("description", "file_path", "command", "pattern")
                     if args.get(k) is not None and str(args[k])),
                    "",
                )
            name = block.get("name") or "tool"
            out.append(f"> {name}: {' '.join(detail.split())[:120]}")
    return out


def _expected_chassis(lab_dir: Path) -> bool:
    meta_path = lab_dir / "artifacts" / "lab.json"
    if not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and meta.get("generator") == "scripts/new_lab.py"


def _is_infra_verify_error(out: str) -> bool:
    if _INFRA_ERROR_PREFIX not in out:
        return False
    low = out.lower()
    return any(marker in low for marker in _INFRA_VERIFY_MARKERS) or not docker_available()


def verify(lab_dir: Path, *, require_chassis: bool = False) -> tuple[bool, str]:
    if _has_compose(lab_dir):
        errors: list[str] = []
        notes: list[str] = []
        compose_name = next(name for name in COMPOSE_FILES if (lab_dir / name).is_file())
        compose_path = lab_dir / compose_name
        if not compose_path.read_text(encoding="utf-8", errors="replace").strip():
            errors.append(f"ERROR  {compose_name}: compose file is empty")
        else:
            notes.append(f"OK     compose file: {compose_name}")
        if not _has_dockerfile(lab_dir):
            errors.append("ERROR  compose lab missing Dockerfile")
        else:
            notes.append("OK     Dockerfile present")
        truth = lab_dir / "artifacts" / "ground-truth.json"
        if truth.is_file():
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "validate_artifacts.py"), "--truth", str(truth)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            val_out = (proc.stdout + proc.stderr).strip()
            if proc.returncode != 0:
                errors.append(val_out or "ERROR  validate_artifacts.py failed on artifacts/ground-truth.json")
            else:
                notes.append(val_out or "OK     artifacts/ground-truth.json valid")
        summary = f"{'PASS' if not errors else 'FAIL'}: {len(errors)} error(s) (compose lab)"
        return len(errors) == 0, "\n".join([*notes, *errors, summary])

    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "check_lab.py"), str(lab_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    static_out = proc.stdout + proc.stderr
    chassis_required = require_chassis or _expected_chassis(lab_dir)
    if proc.returncode != 0:
        return False, static_out
    if not verify_lab.uses_chassis(lab_dir):
        if chassis_required:
            return False, static_out + "\nFAIL  Dockerfile was edited to drop the chassis base image\n"
        return True, static_out
    dyn = subprocess.run(
        [sys.executable, str(SCRIPTS / "verify_lab.py"), str(lab_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    dyn_out = dyn.stdout + dyn.stderr
    if dyn.returncode == 2 and _INFRA_ERROR_PREFIX not in dyn_out:
        dyn_out = dyn_out + f"\n{_INFRA_ERROR_PREFIX}verify_lab.py exited 2\n"
    return dyn.returncode == 0, static_out + dyn_out


def docker_available() -> bool:
    try:
        res = subprocess.run(
            [*verify_lab._docker(), "info"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def fix_prompt(prompt: str, gate_output: str, attempt: int) -> str:
    tail = "\n".join(gate_output.rstrip().splitlines()[-GATE_TAIL_LINES:])
    return (
        f"{prompt}\n\nFIX ROUND {attempt}: the lab already exists and the gate below failed. Fix the "
        "causes in place (do not start over), rerun the checks until they pass, then report.\n\n"
        f"GATE OUTPUT (last {GATE_TAIL_LINES} lines):\n{tail}\n"
    )


def _is_error_result_line(line: str) -> bool:
    if not line.startswith("{"):
        return False
    try:
        event = json.loads(line)
    except (ValueError, TypeError):
        return False
    return isinstance(event, dict) and event.get("type") == "result" and bool(event.get("is_error"))


def run_agent(rendered: str, workdir: Path, env: dict) -> int:
    # Stream the agent's output line-by-line (flushed) so the console/panel shows progress while
    # the build runs, instead of nothing until the agent exits.
    proc = subprocess.Popen(
        rendered,
        shell=True,
        cwd=str(workdir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    saw_error_result = False
    try:
        for line in proc.stdout:
            stripped = line.rstrip("\n")
            if _is_error_result_line(stripped):
                saw_error_result = True
            for shown in format_agent_line(stripped):
                print(shown, flush=True)
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise
    finally:
        proc.stdout.close()
    rc = proc.wait()
    if rc == 0 and saw_error_result:
        return 1
    return rc


def chassis_prompt_preview(selection: dict, target: Path, *, taxonomy_path: Path | None = None) -> str:
    """Render the chassis prompt without touching the workdir (dry run)."""
    with tempfile.TemporaryDirectory() as tmp:
        lab = Path(tmp) / target.name
        new_lab.generate(
            lab,
            selection["class"],
            selection["industry"],
            selection["difficulty"],
            taxonomy_path=taxonomy_path,
        )
        return new_lab.agent_prompt(lab, taxonomy_path=taxonomy_path).replace(
            str(lab.resolve()), str(target.resolve())
        )


def _atomic_write_json(path: Path, data: dict) -> None:
    payload = json.dumps(data, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".registry-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def register(registry_path: Path, lab_id: str, cls: str, industry: str, difficulty: str,
             shape: str = "single", status: str = "built") -> bool:
    data = json.loads(registry_path.read_text(encoding="utf-8"))
    labs = data.setdefault("labs", [])
    for lab in labs:
        if lab.get("id") == lab_id:
            if lab.get("status") == "in_progress" and status == "built":
                lab["status"] = "built"
                lab["class"] = cls
                lab["industry"] = industry
                lab["difficulty"] = difficulty
                lab["shape"] = shape
                _atomic_write_json(registry_path, data)
                return True
            return False
    labs.append({
        "id": lab_id, "class": cls, "also_classes": [],
        "industry": industry, "difficulty": difficulty, "shape": shape, "status": status,
    })
    _atomic_write_json(registry_path, data)
    return True


def _validate_cell(taxonomy: dict, *, vuln_class: str, industry: str, difficulty: str) -> None:
    class_ids = [c["id"] for c in taxonomy["classes"]]
    industry_ids = [i["id"] for i in taxonomy["industries"]]
    difficulty_ids = [d["id"] for d in taxonomy["difficulties"]]
    for name, value, allowed in (
        ("class", vuln_class, class_ids),
        ("industry", industry, industry_ids),
        ("difficulty", difficulty, difficulty_ids),
    ):
        if value not in allowed:
            raise ValueError(f"unknown {name}: {value!r} (choices: {', '.join(allowed)})")


def _resolve_tunnel_allowed(
    taxonomy: dict,
    vuln_class: str | None,
    *,
    no_tunnel: bool,
    allow_public_local_only: bool,
) -> bool:
    if no_tunnel:
        return False
    if vuln_class:
        cls = sc._lookup(taxonomy["classes"], vuln_class)
        if cls.get("local_only") and not allow_public_local_only:
            print(
                f"warning: {cls['id']} ({cls['family']}) is marked local_only; disabling public "
                "tunnel (pass --allow-public-local-only to override).",
                file=sys.stderr,
            )
            return False
    return True


def deploy(lab_dir: Path, tunnel: bool, protocol: str = "auto") -> int:
    cmd = ["bash", str(SCRIPTS / "run-lab.sh"), str(lab_dir)]
    if tunnel:
        cmd.append("--tunnel")
        if protocol != "auto":
            cmd += ["--protocol", protocol]
    return subprocess.run(cmd).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workdir", type=Path, default=ROOT / "runs", help="where the lab is built")
    ap.add_argument("--taxonomy", type=Path, default=DEFAULT_TAXONOMY)
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    ap.add_argument("--industry")
    ap.add_argument("--class", dest="vuln_class")
    ap.add_argument("--difficulty")
    ap.add_argument("--seed", default="0")
    ap.add_argument("--agent-cmd", help="command template to build the lab; {prompt_file} {workdir} {slug} {lab_dir} substituted")
    ap.add_argument("--dry-run", action="store_true", help="plan only: select and write prompt without running an agent")
    ap.add_argument("--no-chassis", action="store_true",
                    help="build single-container labs from scratch instead of generating them on the chassis")
    ap.add_argument("--fix-rounds", type=int, default=2,
                    help="extra agent attempts with the gate output when verify fails (default 2, 0 disables)")
    ap.add_argument("--verify-only", type=Path, help="skip selection; verify this existing lab dir")
    ap.add_argument("--register", action="store_true", help="append a registry row when verify passes")
    ap.add_argument("--deploy", action="store_true", help="run run-lab.sh after a passing verify")
    ap.add_argument("--no-tunnel", action="store_true", help="with --deploy, do not open a tunnel")
    ap.add_argument(
        "--allow-public-local-only",
        action="store_true",
        help="allow opening a public tunnel even for local_only classes (SSRF/CMDi/Upload)",
    )
    ap.add_argument(
        "--protocol",
        default="auto",
        choices=VALID_PROTOCOLS,
        help="cloudflared transport for --deploy (quic|http2|auto)",
    )
    args = ap.parse_args(argv)
    args.workdir = args.workdir.resolve()

    taxonomy = sc._load(args.taxonomy)

    # Resume path: verify (and optionally register/deploy) an already-built lab.
    if args.verify_only:
        lab_dir = args.verify_only
        if not lab_dir.is_dir():
            print(f"error: not a directory: {lab_dir}", file=sys.stderr)
            return 2
        if args.register:
            if not all((args.vuln_class, args.industry, args.difficulty)):
                print("error: --register needs --class --industry --difficulty in verify-only mode", file=sys.stderr)
                return 2
            try:
                _validate_cell(
                    taxonomy,
                    vuln_class=args.vuln_class,
                    industry=args.industry,
                    difficulty=args.difficulty,
                )
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
        ok, out = verify(lab_dir)
        print(out.rstrip())
        print(f"verify: {'PASS' if ok else 'FAIL'} ({lab_dir})")
        if not ok:
            return 2 if _is_infra_verify_error(out) else 1
        if args.register:
            shape = "chain" if (args.difficulty == "expert" or _has_compose(lab_dir)) else "single"
            added = register(
                args.registry,
                lab_dir.name,
                args.vuln_class,
                args.industry,
                args.difficulty,
                shape=shape,
            )
            print(f"registry: {'added' if added else 'already present'} {lab_dir.name}")
        if args.deploy:
            use_tunnel = _resolve_tunnel_allowed(
                taxonomy,
                args.vuln_class,
                no_tunnel=args.no_tunnel,
                allow_public_local_only=args.allow_public_local_only,
            )
            return deploy(lab_dir, tunnel=use_tunnel, protocol=args.protocol)
        return 0

    # Stages 1-3: select a cell, generate the chassis lab, emit the prompt.
    registry = sc._load(args.registry)
    try:
        selection = sc.select(taxonomy, registry, industry=args.industry,
                              vuln_class=args.vuln_class, difficulty=args.difficulty, seed=args.seed)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    started = time.monotonic()
    slug = _unique_slug(registry, selection["industry"], selection["class"], selection["difficulty"],
                        workdir=args.workdir)
    target_lab_dir = args.workdir / slug
    use_chassis = (
        not args.no_chassis
        and selection["difficulty"] != "expert"
        and selection["class"] in new_lab.CLASS_SLOTS
        and selection["industry"] in new_lab.INDUSTRIES
    )
    print(f"selected: {selection['class']} / {selection['industry']} / {selection['difficulty']}")
    print(f"slug    : {slug}")

    agent_cmd = None
    if not args.dry_run:
        agent_cmd = (
            args.agent_cmd
            or os.environ.get("FACTORY_AGENT_CMD")
            or fs.read_agent_env().get("FACTORY_AGENT_CMD")
        )

    if use_chassis and agent_cmd and not docker_available():
        print(
            "error: the chassis fast path verifies labs in Docker, and docker is not available "
            "(start/install Docker, or pass --no-chassis)",
            file=sys.stderr,
        )
        return 2

    args.workdir.mkdir(parents=True, exist_ok=True)
    if use_chassis and args.dry_run:
        prompt = chassis_prompt_preview(selection, target_lab_dir, taxonomy_path=args.taxonomy)
        print("path    : chassis (fast) — the lab would be generated, then finished by the agent")
    elif use_chassis:
        files = new_lab.generate(
            target_lab_dir,
            selection["class"],
            selection["industry"],
            selection["difficulty"],
            taxonomy_path=args.taxonomy,
        )
        prompt = new_lab.agent_prompt(target_lab_dir, taxonomy_path=args.taxonomy)
        print(f"generate: {target_lab_dir} ({len(files)} files on {new_lab.chassis.image_tag()}) "
              f"in {time.monotonic() - started:.1f}s", flush=True)
    else:
        prompt = sc.build_prompt(
            selection,
            taxonomy,
            repo_root=ROOT,
            output_dir=target_lab_dir,
            managed_registry=args.register,
        )
    prompt_file = args.workdir / "BUILD_PROMPT.txt"
    prompt_file.write_text(prompt + "\n", encoding="utf-8")
    print(f"prompt  : {prompt_file}")

    # Stage 4: build. Without an agent command (or with --dry-run) this is a plan/manual stop.
    if not agent_cmd:
        print("\nno --agent-cmd: plan/manual mode. Build the lab from the prompt, then resume with:")
        print(f"  scripts/build_challenge.py --verify-only {target_lab_dir} "
              f"--class {selection['class']} --industry {selection['industry']} "
              f"--difficulty {selection['difficulty']} --register --deploy")
        return 0

    attempt = 0
    current_prompt = prompt_file
    while True:
        rendered = render_agent_cmd(
            agent_cmd,
            prompt_file=current_prompt,
            workdir=args.workdir,
            slug=slug,
            lab_dir=target_lab_dir,
        )
        label = "build" if attempt == 0 else f"fix {attempt}"
        print(f"\n{label:<8}: running configured agent command in {args.workdir}", flush=True)
        sub_env = {
            **os.environ,
            "FACTORY_PROMPT_FILE": str(current_prompt),
            "FACTORY_WORKDIR": str(args.workdir),
            "FACTORY_SLUG": slug,
            "FACTORY_LAB_DIR": str(target_lab_dir),
        }
        rc = run_agent(rendered, args.workdir, sub_env)
        if rc != 0:
            print(f"error: agent build command exited {rc}", file=sys.stderr)
            return 1

        # Stage 5: verify (the gate).
        lab_dir = _find_lab_dir(args.workdir, slug)
        gate_started = time.monotonic()
        ok, out = verify(lab_dir)
        if ok and use_chassis and not verify_lab.uses_chassis(lab_dir):
            ok = False
            out = out + "\nFAIL  Dockerfile was edited to drop the chassis base image\n"
        print(out.rstrip())
        print(f"verify: {'PASS' if ok else 'FAIL'} ({lab_dir}) in {time.monotonic() - gate_started:.0f}s", flush=True)
        if ok:
            break
        if _is_infra_verify_error(out):
            print("error: dynamic verification hit a Docker/infrastructure error; not retrying", file=sys.stderr)
            return 2
        if attempt >= args.fix_rounds:
            return 1
        attempt += 1
        current_prompt = args.workdir / "FIX_PROMPT.txt"
        current_prompt.write_text(fix_prompt(prompt, out, attempt) + "\n", encoding="utf-8")
        print(f"verify: sending the failures back to the agent (fix round {attempt} of {args.fix_rounds})", flush=True)
    print(f"built   : {slug} in {time.monotonic() - started:.0f}s", flush=True)

    # Stage 6: register.
    if args.register:
        shape = "chain" if (selection["difficulty"] == "expert" or _has_compose(lab_dir)) else "single"
        added = register(
            args.registry,
            slug,
            selection["class"],
            selection["industry"],
            selection["difficulty"],
            shape=shape,
        )
        print(f"registry: {'added' if added else 'already present'} {slug}")

    # Stage 7: deploy.
    if args.deploy:
        use_tunnel = _resolve_tunnel_allowed(
            taxonomy,
            selection["class"],
            no_tunnel=args.no_tunnel,
            allow_public_local_only=args.allow_public_local_only,
        )
        return deploy(lab_dir, tunnel=use_tunnel, protocol=args.protocol)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
