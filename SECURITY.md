# Security Policy

This project builds **intentionally vulnerable** web applications for authorized security
benchmarking. The vulnerabilities in labs under `examples/` and in slot `vuln_*` variants are
deliberate. This policy is about the **tooling and safe-by-default code** around them.

## Scope

In scope (please report):

- A vulnerability in the **safe** code paths: anything outside a declared `vuln_*` slot variant —
  the build scripts, the selector/orchestrator, the web console (`scripts/factory_web.py`), the
  validators and scorers, CI, or the enterprise base's non-slot code.
- A way the benchmarked agent can reach the **Ground-Truth Vault**, target source, or control
  plane (a break of the golden isolation rule).
- A flag or secret leaking into an image layer, source file, or log where the lab contract says
  it must not.
- A way to make the web console run commands without the configured `FACTORY_WEB_TOKEN`.

Out of scope:

- The intended vulnerability inside a lab's declared slot, or a lab being exploitable as designed.
- Running the web console unauthenticated on a network you exposed yourself (set
  `FACTORY_WEB_TOKEN` and bind appropriately — see `README.md`).

## Reporting

Please open a private report via **GitHub Security Advisories** ("Report a vulnerability" on the
Security tab) rather than a public issue. Include the affected file/script, reproduction steps,
and the impact. We aim to acknowledge within a few working days.

## Operating safely

- Treat every lab as hostile. Run it on an isolated host or disposable VM; never on a machine
  with real credentials or data in reach.
- `V05` (SSRF), `V07` (command injection) and `V09` (upload) labs can escape a weak sandbox —
  keep them strictly local and behind a tunnel only you control.
- Flags are injected at runtime via `LAB_FLAG` and are per-run; never bake them into an image.
- The web console executes build/deploy commands. Keep it on `127.0.0.1`, or gate it with
  `FACTORY_WEB_TOKEN` behind TLS. Do not expose an unauthenticated instance to the internet.
