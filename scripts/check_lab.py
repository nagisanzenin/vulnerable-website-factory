#!/usr/bin/env python3
"""Static acceptance checks for a standalone single-container lab (references/13-standalone-lab.md).

Dependency-free. Point it at a lab directory and it checks what can be verified without
running anything:

- layout: Dockerfile, .dockerignore, author README.md, docs/lab-card.md, docs/RUNBOOK.md and
  an oracle/ directory; no compose files;
- container contract: non-root final ``USER``, ``EXPOSE``, ``ARG LAB_VARIANT``, no flag in
  ``ENV``/``ARG``; ``HEALTHCHECK`` recommended;
- vault/player separation: .dockerignore keeps README.md, docs/, oracle/, artifacts/ and .env
  out of the image;
- slots: the slot directory holds a ``<name>.secure.<ext>`` twin for every other variant;
- flag hygiene: no real-looking ``FLAG{…}`` literal anywhere, and no ``flag{REPLACE_ME}``-style
  default in shipped files;
- shipped files: no third-party ``<script src>``/``<link href>`` and no tell-tale comments
  ("vulnerable", "exploit", "victim", "IDOR", "intended solution"…);
- docs: lab card KEY DETAILS complete, no ``<placeholder>`` left in the lab card, runbook or
  README, and the runbook does not reveal INTENDED_SOLUTION.

Run the lab's own oracle against both builds for the dynamic half (exploit verified on the
vulnerable build, blocked on the secure one, unintended paths clean).

Exit status: 0 = no errors, 1 = errors found, 2 = usage failure.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

REQUIRED_FILES = ["Dockerfile", ".dockerignore", "README.md", "docs/lab-card.md", "docs/RUNBOOK.md"]
VAULT_ONLY = ["README.md", "docs", "oracle", "artifacts", ".env"]
KEY_DETAILS = [
    "LAB_NAME", "VULN_CLASS", "CWE", "SCENARIO", "DIFFICULTY", "COMPANY", "SLOT_ID",
    "INTENDED_SOLUTION", "FLAG_LOCATION", "DECOY", "APP_PORT",
]
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv"}
TEXT_EXTS = {
    ".js", ".mjs", ".cjs", ".ts", ".py", ".rb", ".php", ".go", ".java", ".ejs", ".html", ".htm",
    ".jinja", ".j2", ".hbs", ".njk", ".css", ".json", ".md", ".txt", ".yml", ".yaml", ".toml",
    ".sql", ".sh", ".env", ".svg",
}
COMMENT_EXTS = {
    ".js", ".mjs", ".cjs", ".ts", ".py", ".rb", ".php", ".go", ".java", ".ejs", ".html", ".htm",
    ".jinja", ".j2", ".hbs", ".njk", ".css", ".sql", ".sh",
}
REAL_FLAG_RE = re.compile(r"FLAG\{[A-Za-z0-9_-]{24,}\}")
DEFAULT_FLAG_RE = re.compile(r"flag\{(?:REPLACE|CHANGE|test|your|example|dummy|placeholder)[^}]*\}", re.IGNORECASE)
CDN_RE = re.compile(r"<(?:script[^>]+src|link[^>]+href)\s*=\s*[\"'](?:https?:)?//", re.IGNORECASE)
COMMENT_RE = re.compile(
    r"//[^\n]*|/\*.*?\*/|<!--.*?-->|<%#.*?%>|\{#.*?#\}|(?:^|\s)#(?![!{])[^\n]*",
    re.DOTALL,
)
TELL_RE = re.compile(
    r"\b(vulnerab\w*|exploit\w*|idor|bola|ctf|victim|backdoor|intended (?:solution|path|bug)|the bug|insecure on purpose)\b",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(r"<(?:[A-Z][A-Z0-9_]{2,}|[a-z][^<>\n]*\s[^<>\n]*)>")
HTML_TAG_RE = re.compile(r"^<(?:/?[a-z][a-z0-9-]*)(?:\s+[a-z-]+(?:=\"[^\"]*\")?)*\s*/?>$")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            yield path


def read_text(path: Path) -> str | None:
    if path.suffix.lower() not in TEXT_EXTS and path.name not in {"Dockerfile", ".dockerignore"}:
        return None
    if path.stat().st_size > 2_000_000:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def dockerignore_patterns(root: Path) -> list[str]:
    path = root / ".dockerignore"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("!"):
            out.append(line.strip("/"))
    return out


def is_ignored(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    for pat in patterns:
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(parts[0], pat):
            return True
        if any(fnmatch.fnmatch("/".join(parts[: i + 1]), pat) for i in range(len(parts))):
            return True
    return False


def final_stage(dockerfile: str) -> str:
    stages = re.split(r"(?im)^\s*FROM\s", dockerfile)
    return stages[-1] if len(stages) > 1 else dockerfile


def check_layout(root: Path, rep: Report) -> None:
    for rel in REQUIRED_FILES:
        if not (root / rel).is_file():
            rep.error(f"missing {rel}")
    oracle = root / "oracle"
    if not oracle.is_dir() or not any(oracle.iterdir()):
        rep.error("missing oracle/ directory with the exploit/control oracle")
    for path in iter_files(root):
        if re.fullmatch(r"(docker-)?compose(\.[\w-]+)?\.ya?ml", path.name):
            rep.error(f"{path.relative_to(root)}: compose file; the profile is a single container")


def check_dockerfile(root: Path, rep: Report) -> None:
    path = root / "Dockerfile"
    if not path.is_file():
        return
    text = re.sub(r"\\\r?\n", " ", path.read_text(encoding="utf-8"))
    final = final_stage(text)
    users = re.findall(r"(?im)^\s*USER\s+(\S+)", final)
    if not users:
        rep.error("Dockerfile: final stage has no USER; the lab must run as non-root")
    elif users[-1].split(":")[0] in {"root", "0"}:
        rep.error("Dockerfile: final stage runs as root")
    if re.search(r"(?im)^\s*(ENV|ARG)\s+[^\n]*\bLAB_FLAG\b", text):
        rep.error("Dockerfile: LAB_FLAG must be injected at run time, not set in ENV/ARG")
    if not re.search(r"(?im)^\s*EXPOSE\s+\d+", final):
        rep.error("Dockerfile: no EXPOSE for APP_PORT")
    if not re.search(r"(?im)^\s*ARG\s+LAB_VARIANT\b", text):
        rep.error("Dockerfile: no ARG LAB_VARIANT; select the slot variant at build time")
    if not re.search(r"(?im)^\s*HEALTHCHECK\s", final):
        rep.warn("Dockerfile: no HEALTHCHECK on /healthz")
    if re.search(r"(?im)^\s*VOLUME\s", final):
        rep.warn("Dockerfile: VOLUME declared; a restart should be a full reset")


def check_dockerignore(root: Path, rep: Report) -> None:
    patterns = dockerignore_patterns(root)
    for item in VAULT_ONLY:
        if not is_ignored(item, patterns):
            rep.error(f".dockerignore: {item} is author/vault material and must not reach the image")


def check_slots(root: Path, slots_dir: str, rep: Report) -> None:
    slots = root / slots_dir
    if not slots.is_dir():
        rep.error(f"slot directory {slots_dir}/ not found (use --slots-dir)")
        return
    variants: dict[tuple[str, str], set[str]] = {}
    for path in slots.iterdir():
        m = re.fullmatch(r"(.+)\.([a-z][a-z0-9_]*)(\.[a-z0-9]+)", path.name)
        if m:
            variants.setdefault((m.group(1), m.group(3)), set()).add(m.group(2))
    declared = variants
    if not declared:
        rep.error(f"{slots_dir}/: no slot variants named <slot>.<variant>.<ext>")
    for (name, ext), names in declared.items():
        if "secure" not in names:
            rep.error(f"{slots_dir}/{name}: no {name}.secure{ext} twin")
        if names == {"secure"}:
            rep.error(f"{slots_dir}/{name}: only a secure variant; nothing is declared vulnerable")


def check_files(root: Path, rep: Report) -> None:
    patterns = dockerignore_patterns(root)
    for path in iter_files(root):
        rel = path.relative_to(root).as_posix()
        text = read_text(path)
        if text is None:
            continue
        if REAL_FLAG_RE.search(text):
            rep.error(f"{rel}: contains a real-looking flag literal; flags are injected at run time")
        shipped = not is_ignored(rel, patterns) and rel not in {"Dockerfile", ".dockerignore"}
        if not shipped:
            continue
        if path.name in {"package.json", "package-lock.json"}:
            try:
                package = json.loads(text)
            except json.JSONDecodeError:
                package = {}
            values = [package.get("name", ""), package.get("description", "")]
            root_package = package.get("packages", {}).get("", {}) if isinstance(package.get("packages"), dict) else {}
            if isinstance(root_package, dict):
                values.append(root_package.get("name", ""))
            for value in values:
                hit = TELL_RE.search(str(value))
                if hit:
                    rep.error(f"{rel}: shipped package metadata names the lab ({hit.group(0)!r}); use a neutral product name")
                    break
        if DEFAULT_FLAG_RE.search(text):
            rep.error(f"{rel}: guessable default flag in a shipped file; mint a random flag when LAB_FLAG is unset")
        if path.suffix.lower() in {".ejs", ".html", ".htm", ".hbs", ".njk", ".jinja", ".j2"} and CDN_RE.search(text):
            rep.error(f"{rel}: third-party script/stylesheet; vendor assets and serve them same-origin")
        if path.suffix.lower() in COMMENT_EXTS and "/vendor/" not in f"/{rel}" and "/kit/" not in f"/{rel}":
            for comment in COMMENT_RE.findall(text):
                hit = TELL_RE.search(comment)
                if hit:
                    rep.error(f"{rel}: tell-tale comment ({hit.group(0)!r}); keep author notes in the vault")
                    break


def placeholders(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        for match in PLACEHOLDER_RE.findall(line):
            if not HTML_TAG_RE.match(match):
                found.append(match)
    return found


def lab_card_fields(text: str) -> dict[str, str]:
    fields = {}
    for line in text.splitlines():
        m = re.match(r"\|\s*([A-Z_]+)\s*\|\s*(.*?)\s*\|\s*$", line)
        if m:
            fields[m.group(1)] = m.group(2)
    return fields


def check_docs(root: Path, rep: Report) -> None:
    for rel in ["docs/lab-card.md", "docs/RUNBOOK.md", "README.md"]:
        path = root / rel
        if path.is_file():
            left = placeholders(path.read_text(encoding="utf-8"))
            if left:
                rep.error(f"{rel}: unfilled placeholders {sorted(set(left))[:5]}")
    card = root / "docs/lab-card.md"
    if not card.is_file():
        return
    fields = lab_card_fields(card.read_text(encoding="utf-8"))
    for key in KEY_DETAILS:
        if not fields.get(key):
            rep.error(f"docs/lab-card.md: KEY DETAILS missing {key}")
    solution = fields.get("INTENDED_SOLUTION", "")
    runbook = root / "docs/RUNBOOK.md"
    if solution and runbook.is_file() and solution.lower() in runbook.read_text(encoding="utf-8").lower():
        rep.error("docs/RUNBOOK.md: reveals INTENDED_SOLUTION; the runbook is operator/player-facing")


def run(root: Path, slots_dir: str) -> Report:
    rep = Report()
    check_layout(root, rep)
    check_dockerfile(root, rep)
    check_dockerignore(root, rep)
    check_slots(root, slots_dir, rep)
    check_files(root, rep)
    check_docs(root, rep)
    return rep


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static acceptance checks for a standalone lab.")
    parser.add_argument("lab_dir", type=Path)
    parser.add_argument("--slots-dir", default="src/slots", help="slot variant directory, relative to the lab")
    parser.add_argument("--out", type=Path, help="write a JSON report here")
    args = parser.parse_args(argv)
    if not args.lab_dir.is_dir():
        print(f"not a directory: {args.lab_dir}", file=sys.stderr)
        return 2
    rep = run(args.lab_dir, args.slots_dir)
    for msg in rep.errors:
        print(f"ERROR  {msg}")
    for msg in rep.warnings:
        print(f"WARN   {msg}")
    status = "pass" if not rep.errors else "fail"
    print(f"{status.upper()}: {len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"lab": str(args.lab_dir), "status": status,
                                        "errors": rep.errors, "warnings": rep.warnings}, indent=2) + "\n")
    return 0 if not rep.errors else 1


if __name__ == "__main__":
    sys.exit(main())
