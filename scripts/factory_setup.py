#!/usr/bin/env python3
"""Step-by-step setup for the coding agent that builds labs (the factory's "AI").

The factory's build stage is pluggable: it shells out to whatever headless coding-agent CLI you
point ``FACTORY_AGENT_CMD`` at. This wizard does that wiring for you, the way ``claude`` or
``codex`` onboard you:

    1. pick which AI you'll use (Claude Code, OpenAI Codex, Cursor Agent, Gemini, or your own),
    2. check the CLI is installed (and show the install command if not),
    3. run its login, which opens a browser link to sign in to that provider,
    4. save the build command to .factory/agent.env, which the console and pipeline read.

Run it:
    scripts/factory_setup.py              # interactive wizard
    scripts/factory_setup.py --status     # show what's currently connected
    scripts/factory_setup.py --provider codex --no-login   # wire a provider without logging in

Nothing here stores a secret: the provider's own CLI owns your credentials (OAuth token/keychain).
We only save the command template that invokes it.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_DIR = ROOT / ".factory"
ENV_FILE = ENV_DIR / "agent.env"

# Each provider knows how to install, how to log in (a command that opens a browser, or a note when
# the CLI has no dedicated login subcommand), and the default FACTORY_AGENT_CMD template. The
# template receives {prompt_file}, {workdir} and {slug} (substituted by build_challenge.py) and is
# run through a shell, so $(cat ...) expands at build time.
PROVIDERS: dict[str, dict] = {
    "claude": {
        "label": "Claude Code (Anthropic)",
        "bin": "claude",
        "install": "npm install -g @anthropic-ai/claude-code",
        "login": ["claude", "setup-token"],
        "login_note": "If that isn't available, run `claude` once and use /login to sign in.",
        "template": 'claude --dangerously-skip-permissions --output-format stream-json --verbose '
                    '-p "$(cat {prompt_file})"',
        "docs": "https://docs.anthropic.com/en/docs/claude-code",
    },
    "codex": {
        "label": "OpenAI Codex CLI",
        "bin": "codex",
        "install": "npm install -g @openai/codex",
        "login": ["codex", "login"],
        "login_note": "`codex login` opens a browser to sign in to your OpenAI account.",
        "template": 'codex exec --full-auto "$(cat {prompt_file})"',
        "docs": "https://github.com/openai/codex",
    },
    "cursor": {
        "label": "Cursor Agent",
        "bin": "cursor-agent",
        "install": "curl https://cursor.com/install -fsS | bash",
        "login": ["cursor-agent", "login"],
        "login_note": "`cursor-agent login` opens a browser to sign in to Cursor.",
        "template": 'cursor-agent -p "$(cat {prompt_file})" --force',
        "docs": "https://docs.cursor.com/en/cli/overview",
    },
    "gemini": {
        "label": "Google Gemini CLI",
        "bin": "gemini",
        "install": "npm install -g @google/gemini-cli",
        "login": None,
        "login_note": "Run `gemini` once; it opens a browser to sign in with your Google account.",
        "template": 'gemini --yolo -p "$(cat {prompt_file})"',
        "docs": "https://github.com/google-gemini/gemini-cli",
    },
    "custom": {
        "label": "Something else (enter your own command)",
        "bin": None,
        "install": None,
        "login": None,
        "login_note": "Use your agent's own login, then enter the non-interactive build command.",
        "template": "",
        "docs": None,
    },
}

ORDER = ["claude", "codex", "cursor", "gemini", "custom"]


def provider(provider_id: str) -> dict:
    try:
        return PROVIDERS[provider_id]
    except KeyError:
        raise ValueError(
            f"unknown provider {provider_id!r}; choose one of {', '.join(ORDER)}"
        ) from None


def render_command(provider_id: str) -> str:
    """The default FACTORY_AGENT_CMD template for a provider (empty for 'custom')."""
    return provider(provider_id)["template"]


_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _extra_bin_dirs(*, include_npm: bool = False) -> list[str]:
    dirs: list[str] = []
    local_bin = Path.home() / ".local" / "bin"
    if local_bin.is_dir():
        dirs.append(str(local_bin))
    if include_npm and shutil.which("npm") is not None:
        try:
            res = subprocess.run(
                ["npm", "prefix", "-g"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            prefix = res.stdout.strip()
            if res.returncode == 0 and prefix:
                npm_bin = Path(prefix) / "bin"
                if npm_bin.is_dir():
                    dirs.append(str(npm_bin))
        except Exception:
            pass
    return dirs


def _find_binary(binary: str | None, *, search_extra: bool = False, include_npm: bool = False) -> str | None:
    if not binary:
        return None
    found = shutil.which(binary)
    if found is not None or not search_extra:
        return found
    extra = _extra_bin_dirs(include_npm=include_npm)
    if not extra:
        return None
    search_path = os.pathsep.join([os.environ.get("PATH", ""), *extra])
    return shutil.which(binary, path=search_path)


def is_installed(provider_id: str) -> bool:
    binary = provider(provider_id)["bin"]
    return _find_binary(binary) is not None


def compose_env(provider_id: str, command: str) -> dict[str, str]:
    """The key/value pairs persisted for a chosen provider."""
    provider(provider_id)  # validate
    return {"FACTORY_AGENT_PROVIDER": provider_id, "FACTORY_AGENT_CMD": command}


def _parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if value:
            try:
                tokens = shlex.split(value, comments=False, posix=True)
            except ValueError:
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
            else:
                value = tokens[0] if len(tokens) == 1 else " ".join(tokens)
        out[key] = value
    return out


def read_agent_env(path: Path | None = None) -> dict[str, str]:
    """Parse .factory/agent.env into a mapping (empty when it doesn't exist)."""
    path = path or ENV_FILE
    if not path.is_file():
        return {}
    return _parse_env(path.read_text(encoding="utf-8"))


def _validate_env_pair(key: str, value: str) -> None:
    if any(ch in key for ch in "\n\r\0") or not _ENV_KEY_RE.fullmatch(key):
        raise ValueError(f"invalid env key: {key!r}")
    if any(ch in value for ch in "\n\r\0"):
        raise ValueError(f"invalid control character in value for {key!r}")


def write_agent_env(mapping: dict[str, str], path: Path | None = None) -> None:
    """Persist the mapping as POSIX shell-safe KEY=value lines with 0600 permissions."""
    path = path or ENV_FILE
    for key, value in mapping.items():
        _validate_env_pair(key, value)
    if path.parent == ENV_DIR or path.parent.name == ".factory":
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Written by scripts/factory_setup.py — do not commit (see .gitignore).",
        "# The console and build pipeline read this to find your coding agent.",
        "",
    ]
    for key, value in mapping.items():
        lines.append(f"{key}={shlex.quote(value)}")
    content = ("\n".join(lines) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, content)
    finally:
        os.close(fd)


def load_agent_env(path: Path | None = None, environ: dict | None = None) -> dict[str, str]:
    """Load saved agent settings into the environment without overriding anything already set.

    Returns the values that were applied. Existing environment variables win, so an explicit
    ``FACTORY_AGENT_CMD=...`` on the command line always takes precedence over the saved file.
    """
    path = path or ENV_FILE
    env = os.environ if environ is None else environ
    applied: dict[str, str] = {}
    for key, value in read_agent_env(path).items():
        if key not in env or not env[key]:
            env[key] = value
            applied[key] = value
    return applied


# --- interactive plumbing (kept thin so the logic above stays unit-testable) -------------------

def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        reply = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        reply = ""
    return reply or default


def _choose_provider() -> str:
    print("\nWhich AI will build the labs?\n")
    for i, pid in enumerate(ORDER, 1):
        mark = ""
        if PROVIDERS[pid]["bin"]:
            mark = "  (installed)" if is_installed(pid) else "  (not found)"
        print(f"  {i}) {PROVIDERS[pid]['label']}{mark}")
    while True:
        reply = _ask("\nEnter a number", "1")
        if reply.isdigit() and 1 <= int(reply) <= len(ORDER):
            return ORDER[int(reply) - 1]
        if reply in PROVIDERS:
            return reply
        print("  Please enter a number from the list.")


def install_provider(provider_id: str) -> bool:
    """Run the provider's documented install command. Returns True if it succeeds and the CLI is found."""
    p = provider(provider_id)
    cmd = p.get("install")
    if not cmd:
        return is_installed(provider_id)
    print(f"\nInstalling {p['label']}:\n  {cmd}\n")
    try:
        res = subprocess.run(cmd, shell=True, cwd=str(ROOT), check=False)
    except Exception as exc:  # pragma: no cover - best-effort
        print(f"  install command failed: {exc}", file=sys.stderr)
        return False
    if res.returncode != 0:
        print(f"  install command exited with status {res.returncode}", file=sys.stderr)
        return False
    found = _find_binary(p["bin"], search_extra=True, include_npm="npm" in cmd)
    if found:
        bin_dir = str(Path(found).parent)
        path_parts = os.environ.get("PATH", "").split(os.pathsep)
        if bin_dir not in path_parts:
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}" if os.environ.get("PATH") else bin_dir
            print(f"  note: found {p['bin']} in {bin_dir}; add it to PATH in your shell profile.")
        return True
    return False


def _run_login(provider_id: str) -> None:
    p = provider(provider_id)
    login = p["login"]
    note = p.get("login_note")
    if not login:
        if note:
            print(f"\n  {note}")
        return
    if not is_installed(provider_id):
        print(f"\n  Skipping login — {p['bin']} isn't installed yet.")
        if note:
            print(f"  {note}")
        return
    print(f"\nSigning in to {p['label']}. A browser window/link will open — follow it to finish.\n")
    try:
        res = subprocess.run(login, cwd=str(ROOT), check=False)
    except FileNotFoundError:
        print(f"  Could not run `{' '.join(login)}`.", file=sys.stderr)
        if note:
            print(f"  {note}")
        return
    if res.returncode != 0:
        print(
            f"  warning: `{' '.join(login)}` exited with status {res.returncode}; sign-in may be incomplete.",
            file=sys.stderr,
        )
        if note:
            print(f"  {note}")


def status(path: Path | None = None) -> int:
    path = path or ENV_FILE
    saved = read_agent_env(path)
    env_cmd = os.environ.get("FACTORY_AGENT_CMD")
    pid = os.environ.get("FACTORY_AGENT_PROVIDER") or saved.get("FACTORY_AGENT_PROVIDER")
    cmd = env_cmd or saved.get("FACTORY_AGENT_CMD")
    print("Factory agent status")
    print("--------------------")
    if pid and pid in PROVIDERS:
        installed = "yes" if is_installed(pid) else "no"
        print(f"  provider : {PROVIDERS[pid]['label']} ({pid})")
        if PROVIDERS[pid]["bin"]:
            print(f"  installed: {installed}")
    else:
        print("  provider : (none selected)")
    print(f"  command  : {cmd or '(not set — real builds are disabled; Preview/dry run still work)'}")
    print(f"  saved at : {path if path.is_file() else '(no .factory/agent.env yet)'}")
    if not cmd:
        print("\nRun `scripts/factory_setup.py` to connect your AI.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--provider", choices=ORDER, help="skip the menu and pick this provider")
    ap.add_argument("--command", help="override the saved FACTORY_AGENT_CMD template")
    ap.add_argument("--no-login", action="store_true", help="wire the provider without logging in")
    ap.add_argument("--install", action="store_true", help="install the provider's CLI if missing")
    ap.add_argument("--no-install", action="store_true", help="never install the CLI (just point at it)")
    ap.add_argument("--status", action="store_true", help="show what's connected, then exit")
    ap.add_argument("--print", dest="print_only", action="store_true",
                    help="print the export line for the saved command and exit")
    args = ap.parse_args(argv)

    if args.status:
        return status()

    if args.print_only:
        cmd = os.environ.get("FACTORY_AGENT_CMD") or read_agent_env().get("FACTORY_AGENT_CMD")
        if not cmd:
            print("no agent configured; run scripts/factory_setup.py", file=sys.stderr)
            return 1
        print(f"export FACTORY_AGENT_CMD={shlex.quote(cmd)}")
        return 0

    interactive = args.provider is None
    pid = args.provider or _choose_provider()
    p = provider(pid)

    if p["bin"] and not is_installed(pid):
        print(f"\n{p['label']} isn't on your PATH yet. Install it with:\n  {p['install']}")
        if p["docs"]:
            print(f"Docs: {p['docs']}")
        do_install = p["install"] and not args.no_install and (
            args.install or (interactive and _ask("\nInstall it now? (Y/n)", "y").lower() in ("y", "yes"))
        )
        if do_install:
            if install_provider(pid):
                print(f"  Installed. {p['bin']} is ready.")
            else:
                print(
                    f"error: failed to install {p['label']} ({p['bin']}); nothing saved.",
                    file=sys.stderr,
                )
                if not interactive or _ask("\nContinue anyway? (y/N)", "n").lower() not in ("y", "yes"):
                    return 1
        elif interactive and _ask("\nContinue anyway? (y/N)", "n").lower() not in ("y", "yes"):
            print("Stopped. Re-run this once the CLI is installed.")
            return 1

    if not args.no_login:
        _run_login(pid)

    command = args.command or p["template"]
    if pid == "custom" and not command:
        command = _ask(
            "\nEnter the non-interactive build command ({prompt_file} {workdir} {slug} allowed)"
        )
    elif interactive:
        edited = _ask("\nBuild command (edit if you like)", command)
        command = edited or command
    if not command:
        print("No build command given; nothing saved.", file=sys.stderr)
        return 1

    write_agent_env(compose_env(pid, command))
    try:
        where = ENV_FILE.relative_to(ROOT)
    except ValueError:
        where = ENV_FILE
    print(f"\nSaved to {where}:")
    print(f"  FACTORY_AGENT_CMD = {command}")
    print("\nThe console (scripts/factory_web.py) and pipeline now use this automatically.")
    print("To use it in a one-off shell: eval \"$(scripts/factory_setup.py --print)\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
