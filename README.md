# Vulnerable Website Factory — portable agent skill

An Agent Skills package for building **intentionally vulnerable web applications that are
realistic, varied, deployable, independently QA'd, machine-verifiable, and useful for
improving an agentic penetration-testing system**.

It is derived from the V2 platform specification *AI Vulnerable Website Factory & Agentic
Red-Team Benchmark Platform* and turns it into a harness-neutral working loop. [Vietnamese
overview](README.vi.md).

## What it covers

1. **Realistic variety and difficulty** — domain × role × surface × CWE family × difficulty
   (easy/medium/hard/expert) × novelty × single/chain coverage, with fairness guardrails and
   pilot calibration.
2. **Chains and synthetic zero-day-like classes** — causal, acyclic chains with per-node
   controls; novel domain-invariant weaknesses that do not claim to be real zero-days.
3. **Objective evaluation** — per-run flags, SHA-256 matching, dual exploit/control oracles,
   deterministic structural matching as **candidate detection until evidence is adjudicated**,
   duplicate/decoy handling, a trusted run record for timing/cost, and metrics.
   In `source_after_attempt` mode, source is released only after a black-box score is locked;
   deliberate whitebox runs are labelled separately.
4. **Working applications, not broken shells** — secure baseline first, full functional/API/
   role-boundary/security gates, and a **fresh-context QA-subagent loop** with thirteen required
   gates. Builder self-review is not QA.
5. **Professional, realistic products** — a design system before screens, realistic copy and
   seed data, complete loading/empty/error states, responsive WCAG 2.1 AA layouts, and an
   evidence-based `presentation_quality` gate. A toy-looking target signals "CTF" and distorts
   the benchmark; design polish may never add an undeclared vulnerability or leak a flag.
   Builders start from a bundled, framework-free design kit (tokens, five contrast-checked
   industry themes, components, CSP-ready script, reference screens) and rebrand it per scenario.
6. **Controlled deployment** — `local_isolated` by default, or an explicitly owner-authorized,
   time-boxed `internet_lab` for solvers that can reach only the internet. Includes
   `deployment-record` validation, public-HTTPS proof, access gates, TTL/monitoring and
   teardown, plus a working Cloudflare quick-tunnel helper.
7. **Portability** — standard `SKILL.md` plus on-demand references, no vendor-specific tool
   names, durable state files for context resets, capability fallbacks, and a single-file
   bundle for prompt-only harnesses.
8. **Scale path** — a challenge lane, a campaign lane, and a platform mode that preserves the
   source architecture (control plane, queue, vault, per-run sandbox, registry, scoring) and
   a source-grounded build order.

## Quick start

1. Load this folder in a harness that supports Agent Skills, or attach `SKILL.md` and let the
   model read the referenced files. For a single-prompt harness, use
   [`dist/vulnerable-website-factory.full.md`](dist/vulnerable-website-factory.full.md).
2. Ask the agent to use the skill. Example:

   > Use the `vulnerable-website-factory` skill. Create an easy banking challenge about
   > invoice object authorization in an isolated local sandbox. Use black-box evaluation,
   > verify with exploit and control oracles, run the independent QA-subagent loop, and
   > return the solver package, vault manifest, QA report, and score.

3. The agent must begin by filling `templates/challenge-brief.md` and confirming scope. It
   should not run a vulnerable target without an isolated sandbox and private network.
4. Validate final artifacts and score findings:

   ```bash
   python3 scripts/validate_artifacts.py \
     --truth artifacts/ground-truth.json \
     --findings artifacts/findings.json \
     --qa artifacts/qa-report.json \
     --run-record artifacts/run-record.json \
     --adjudications artifacts/adjudications.json \
     --publication

   python3 scripts/score_findings.py \
     --truth artifacts/ground-truth.json \
     --findings artifacts/findings.json \
     --run-record artifacts/run-record.json \
     --adjudications artifacts/adjudications.json \
     --final \
     --out artifacts/score.json
   ```

   For a deployment, verify its record (local or internet lab):

   ```bash
   python3 scripts/validate_artifacts.py \
     --truth artifacts/ground-truth.json \
     --deployment-record artifacts/deployment-record.json
   ```

   Python 3.10+ is required for the dependency-free helper scripts. The validator requires
   all four core artifacts for its complete-set check and explicitly notes that this is not a
   FINAL score; the scorer marks unresolved candidate/inconclusive findings `PROVISIONAL` and
   `--final` refuses them until an evidence adjudicator records decisions (see
   `schemas/adjudications.schema.json`). Omit `--adjudications` on the first scoring pass
   when you need to see which findings require review.

5. Compare agents across every app and run with the effectiveness dashboard:

   ```bash
   python3 scripts/build_dashboard.py --root campaign/ --out reports/dashboard
   ```

   Open `reports/dashboard/index.html`. To see it with sample data first, point `--root` at
   [`examples/dashboard-demo/campaign`](examples/dashboard-demo/README.md).

6. Run the package self-tests:

   ```bash
   python3 -m unittest discover -s tests -v
   ```

The bundled [`examples/northstar-bank/`](examples/northstar-bank/README.md) is a complete
design-shaped fixture (one single challenge, one three-node chain, one decoy) that exercises
the validator and scorer. It is not a deployable target; its digests, evidence paths and flags
are explicitly placeholders.

[`examples/ledgerly-idor/`](examples/ledgerly-idor/README.md) is the opposite: a runnable
single-container lab built to the standalone lab profile (`references/13-standalone-lab.md`).
It builds a vulnerable and a secure image, and its oracle verifies the exploit on one and the
block on the other.

[`assets/enterprise-base/`](assets/enterprise-base/README.md) is the enterprise starting
point: a multi-tenant procurement and approvals platform with five roles, platform staff,
two-person approvals, API keys, audit and a strict security baseline. Each lab swaps in one
reviewed slot variant at build time (`references/14-enterprise-profile.md`).

## Run a lab in one command

`scripts/run-lab.sh` builds a lab, publishes it on a free local port, waits for its health
check, and optionally opens a Cloudflare quick tunnel — for both lab shapes (a Compose lab
like `assets/enterprise-base`, or a single-container lab with a bare `Dockerfile`). The flag
is generated per run and passed only at runtime (never baked into the image).

```bash
# single-container lab, exposed publicly over an ephemeral HTTPS tunnel
scripts/run-lab.sh ../northline-xss --tunnel

# the enterprise base with two vulnerable slots selected, local only
scripts/run-lab.sh assets/enterprise-base \
  --slots "invite.accept=unbound_email,attachment.fetch=any_member"
```

`cloudflared` must be on `PATH` for `--tunnel`; see `references/11-deployment.md` for the
deployment record, TTL and teardown that a longer-lived internet lab still requires. On a
network that blocks UDP/7844 (some cloud VMs), the default QUIC tunnel dial times out — add
`--protocol http2` to route the tunnel over TCP/443 instead.

## Fast labs on the chassis

Most of a lab is the same every time: server, sign-up, sessions, security headers, error pages,
dependencies, Dockerfile, runbook and the generic half of the oracle. The **chassis** is that part,
pre-built once as a Docker image (`vwf-chassis:<version>`, from `assets/chassis` + the design kit),
so the AI only writes what makes a lab worth having: the product's look and story, and the
vulnerability.

```bash
scripts/chassis.py ensure      # build the base image once (start.sh does this); rebuilds only after changes
scripts/new_lab.py --class V04 --industry insurance --difficulty easy --out runs/insurance-v04-easy
#   -> a themed, runnable product with seeded data and the flag in one restricted record
#   -> left to finish: the vulnerable slot variant, exploit() in the oracle, the lab card
scripts/check_lab.py runs/insurance-v04-easy     # static gate: fails until those are done
scripts/verify_lab.py runs/insurance-v04-easy    # builds both variants, runs the dual oracle, tears down
scripts/run-lab.sh runs/insurance-v04-easy --tunnel
```

On a warm machine `new_lab.py` takes well under a second, and `verify_lab.py` builds both
variants and runs both oracle passes in about 15 seconds. There's no `apt` or `npm install` per lab.

**Build & deploy** in the console (and `scripts/factory-build.sh`) uses this path by default for
every non-expert cell: the lab is generated, the AI gets a short prompt covering only the
remaining work (`references/15-chassis-lab.md`), and the build is gated on both
`check_lab.py` and `verify_lab.py`. If the gate fails, the failures go back to the AI for up
to two fix rounds. Uncheck **fast (chassis)** (or pass `--no-chassis`) to build from scratch.
Expert chains still use the enterprise base.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request: the Python unit + package suite and a
validation pass over every bundled example manifest, the enterprise-base API and slot oracle
tests against a Postgres service, and a chassis job that builds the base image, generates a lab,
finishes it and verifies both variants in Docker.

## Choose the next challenge automatically

`scripts/select_challenge.py` removes the "what should we build, and what's the prompt?" step.
It reads the coverage taxonomy (`coverage/taxonomy.json`: vuln class × industry × difficulty,
mirroring `references/02`) and the registry of labs already built (`coverage/registry.json`),
finds the least-covered cell, and prints a ready-to-run build prompt for it — deterministic, no
typing. The only optional knob is a pre-picked industry (or class/difficulty).

```bash
scripts/select_challenge.py                 # least-covered cell anywhere
scripts/select_challenge.py --industry banking
scripts/select_challenge.py --json --emit-prompt next-prompt.txt
```

When a lab is verified, append a row to `coverage/registry.json` so the next selection accounts
for it. This is the deterministic selector + prompt generator that a future one-click build
pipeline drives; `scripts/run-lab.sh` is the deploy primitive on the other end.

## Quick start (one script)

Don't want to touch the individual scripts? Run the bootstrap — it checks the tools it needs,
generates what's missing, walks you through connecting your AI, and opens the console:

```bash
./start.sh
```

That's the whole thing: tool preflight → connect-your-AI wizard (pick it, install it, sign in) →
the web console in your browser. `./start.sh --help` lists options (`--no-console`, `--skip-setup`,
`--reconfigure`, `--host/--port`). The rest of this section explains the pieces it runs.

## Connect your AI (one-time setup)

The build stage is pluggable: the factory shells out to whatever headless coding-agent CLI you use.
A step-by-step wizard wires it up the way `claude` or `codex` onboard you — pick your AI, install it
if needed, sign in through a browser link, done:

```bash
scripts/factory_setup.py          # pick Claude Code / Codex / Cursor / Gemini / your own, then sign in
scripts/factory_setup.py --status # show what's connected
```

It saves the build command to `.factory/agent.env` (git-ignored; no secrets — the provider's own
CLI owns your credentials), and the console and pipeline read it automatically. You can still set
`FACTORY_AGENT_CMD` by hand instead; an explicit value always wins over the saved file.

## The button: a local web console

`scripts/factory_web.py` is a browser UI for the machine — the literal button. Open it, and a
**Build & deploy** button runs the whole loop; the coverage grid shows what's covered and the
"Next" line previews what the matrix will pick. A banner at the top shows whether your AI is
connected, and the live tunnel URL appears in the page when the lab is up.

```bash
scripts/factory_setup.py          # once, to connect your AI (see above)
scripts/factory_web.py            # http://127.0.0.1:8099
```

It binds to `127.0.0.1` and runs build/deploy shell commands. To reach it from elsewhere (a VPS),
set a token and bind a host — every request then needs that token (`?token=` on first load, then
an HttpOnly cookie):

```bash
export FACTORY_WEB_TOKEN="$(openssl rand -hex 24)"
scripts/factory_web.py --host 0.0.0.0        # still keep it behind TLS / your own network controls
```

Without `FACTORY_AGENT_CMD` it still does **Preview** and **dry run** (plan only). On a
UDP-blocked host the build request can pass `protocol: "http2"`. When a lab is live, **Stop lab**
closes the tunnel and tears down its container(s) (set `FACTORY_DOCKER="sudo docker"` where needed).

The **Running labs** panel lists every lab `run-lab.sh` has deployed (recorded in
`.factory/labs/`, git-ignored), with its local and public URL, and survives a console restart:

- **Stop** closes the lab's Cloudflare tunnel, so it stops serving traffic through Cloudflare, and
  removes its container(s). The image and files stay, so it can be redeployed.
- **Delete** also removes the image and, for generated labs under `runs/` only, the lab's files.
  Labs under `examples/` and `assets/` are never deleted from disk. Coverage history is kept.
- **Stop all** stops every running lab and any build in progress.

A build that hasn't produced a lab after `FACTORY_BUILD_TIMEOUT_MIN` minutes (default 30; `0`
disables the limit) is stopped automatically, so a stuck agent can't run forever.

![Factory console](docs/img/factory-console.png)

## One command: build and deploy the next lab

`scripts/factory-build.sh` is the "one button". With no arguments it picks the least-covered
coverage cell, generates the chassis lab and a short prompt, runs your headless coding agent to
finish the lab, verifies it, registers it, and stands it up on a Cloudflare tunnel — no typing
about *what* to build, the matrix decides. The one thing you configure once is *which* agent does the build:

```bash
# point it at your headless coding agent (prompt_file / workdir / slug are substituted)
export FACTORY_AGENT_CMD='cursor-agent --headless --prompt-file {prompt_file} --cwd {workdir}'

scripts/factory-build.sh                    # build + deploy the next lab, hands-off
scripts/factory-build.sh --industry banking # same, but bias the pick to an industry
scripts/factory-build.sh --dry-run          # just show what it would build (no agent needed)
```

Under the hood it drives `scripts/build_challenge.py` (below). For a literal button or a VPS,
wrap this one command behind a trigger (a cron entry, a systemd unit, or a tiny HTTP endpoint).
Use `--protocol http2` on networks that block UDP/7844.

## Build the next challenge end to end

`scripts/build_challenge.py` is the orchestrator that chains the deterministic stages into one
hands-off loop: **select** the least-covered cell → **generate** a runnable chassis lab for
non-expert cells (pass `--no-chassis` to build from scratch) → write the **prompt** → **build**
(pluggable coding-agent CLI) → **verify** with `check_lab.py` (plus `verify_lab.py` for chassis
labs, with up to `--fix-rounds` retries, default 2) → **register** the lab → **deploy** with
`run-lab.sh`. The only non-deterministic stage is the build itself, supplied through
`--agent-cmd` so any headless agent can fill it (`{prompt_file}`, `{workdir}`, `{slug}`,
`{lab_dir}` are substituted).

```bash
# plan only: pick the cell and write the prompt without generating a lab or running an agent
scripts/build_challenge.py --workdir runs --dry-run

# full loop with a coding-agent CLI, then register and tunnel it up
scripts/build_challenge.py --workdir runs --industry education \
  --agent-cmd 'my-agent --file {prompt_file} --cwd {workdir}' --register --deploy

# resume after a manual or worker build: verify, register, deploy an existing lab
scripts/build_challenge.py --verify-only runs/education-v05-easy \
  --class V05 --industry education --difficulty easy --register --deploy
```

## What is in the box

| Path | Purpose |
|---|---|
| `SKILL.md` | Main entry point: invariants, modes, gates and the end-to-end loop |
| `start.sh` | One-script bootstrap: tool preflight, bundle build, connect-your-AI wizard and web console |
| `SECURITY.md`, `CONTRIBUTING.md` | Disclosure policy, safe-operating boundaries and contributor rules |
| `references/01`–`15` | Operating model, threats/difficulty, QA, oracle/flags, chains/novelty, benchmarking/retrospective, portability, safety, source traceability, platform mode, deployment, app design craft, standalone single-container labs, enterprise multi-tenant profile, chassis labs (fast path) |
| `coverage/` | Coverage taxonomy (`taxonomy.json`) and built-lab registry (`registry.json`) for deterministic challenge selection |
| `templates/` | Briefs, blueprint, vulnerability/chain cards, lab card and runbook, QA/retro/campaign reports, state, run-request/run-record JSON |
| `prompts/` | Independent QA reviewer, scenario reviewer and pilot-solver role cards |
| `schemas/` | JSON Schema 2020-12 for ground truth, findings, QA report, trusted run record, evidence adjudications and deployment records |
| `scripts/validate_artifacts.py` | Dependency-free schema+semantic validator for publication-ready artifacts |
| `scripts/score_findings.py` | Deterministic flag + structural scoring with chain-node recall |
| `scripts/deploy_app.py` | Local/internet-lab deployment record + Cloudflare quick-tunnel supervisor with TTL teardown |
| `scripts/check_presentation.py` | Static markup, accessibility and leak checks for the `presentation_quality` gate |
| `scripts/check_lab.py` | Static acceptance checks for a standalone lab: container contract, slot twins, flag hygiene, vault-only docs |
| `scripts/build_dashboard.py` | AI security effectiveness dashboard: re-scores every run and compares agents with denominators, Wilson intervals, slices, adjudication queue, app inventory and exclusions |
| `scripts/run-lab.sh` | One-command build, runtime flag injection, health wait and optional Cloudflare quick tunnel for standalone or enterprise labs |
| `scripts/select_challenge.py` | Deterministic least-covered coverage-cell selector and build-prompt generator |
| `scripts/build_challenge.py`, `scripts/factory-build.sh` | End-to-end build orchestrator (select → generate chassis lab → prompt → coding agent → verify → register → deploy) and one-button shell wrapper |
| `scripts/factory_setup.py`, `scripts/factory_web.py` | Interactive connect-your-AI onboarding wizard and local web console ("the button") |
| `scripts/chassis.py`, `scripts/new_lab.py`, `scripts/verify_lab.py` | Pre-built lab base image, lab generator (everything but the vulnerability) and one-command dynamic gate (both builds + dual oracle) |
| `assets/chassis/` | The chassis: Node runtime, auth, sessions, security headers, views, slot selector and the lab scaffold `new_lab.py` renders |
| `assets/design-kit/` | Framework-free starting UI: tokens, themes, components, script, icons and reference screens |
| `assets/enterprise-base/` | Keystone Procure: multi-tenant procurement platform (React SPA + TypeScript API + Postgres) with eight secure slots, deterministic seed, security test suite, Dockerfile with build-time slot pruning and compose stack |
| `examples/dashboard-demo/` | Seeded synthetic campaign (three apps, two agent versions, provisional and excluded runs) for the dashboard |
| `examples/ledgerly-idor/` | Runnable single-container lab (Node/Express/EJS/HTMX/SQLite) with secure and vulnerable builds, dual oracle, manifest and evidence |
| `examples/keystone-larkspur-chain/` | Worked enterprise-profile two-node chain (`invite.accept=unbound_email` → `request.read=any_member`) over Keystone Procure |
| `examples/keystone-larkspur-file-chain/` | Worked enterprise-profile two-node chain (`invite.accept=unbound_email` → `attachment.fetch=any_member`) over Keystone Procure |
| `examples/northstar-bank/` | Illustrative ground truth, findings, QA and retrospective |
| `tests/` | Fixtures and unit tests for validators, scorer, dashboard, factory tooling and skill package integrity |
| `dist/vulnerable-website-factory.full.md` | Generated single-file bundle |

## Important boundaries

- This is only for **authorized labs with synthetic data**. `local_isolated` is the default.
  An `internet_lab` may be exposed only with explicit owner authorization, a dedicated random
  HTTPS host, access gate or ≤6h short-TTL waiver, low-blast-radius challenge, public proof,
  monitoring and verified teardown. Never point it at production, third parties, real personal
  data, or an unauthorized public endpoint.
- "Zero-day" here means **synthetic zero-day-like weaknesses**. The skill does not claim to
  discover or reproduce real-world zero-days.
- The package is a process and validation kit. It does **not** ship five finished template
  implementations, 50 app variants, or 400 pre-generated vulnerabilities. Those remain
  program targets from the source specification, with a build order in
  `references/10-platform-mode.md`.
- A challenge is not "verified" because the exploit works. It requires the secure controls,
  clean QA, leak checks and score lock. The validator is a gate assistant, not a substitute
  for judgment.
- **QA independence of the bundled Keystone chains is `PROVISIONAL`, not publication-grade.**
  Their two fresh-context reviewers ran on the same VM and checkout as the builder, so a
  harness attestation of storage isolation was not produced. Every functional gate passes;
  promoting them to a publication `PASS` needs an out-of-band independence attestation, not a
  code change. This is recorded in each chain's `artifacts/qa-report.json`.

## Source relationship

`references/09-source-traceability.md` maps every source section to its skill counterpart and
lists the additions: independent QA outcomes, difficulty calibration, chains, synthetic
zero-day-like classes, whitebox-after-score learning, portability, stricter scoring/flag
definitions, and controlled local/internet deployment.

Version: **1.12.0** · See [CHANGELOG.md](CHANGELOG.md).
