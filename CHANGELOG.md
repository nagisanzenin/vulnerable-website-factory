# Changelog

## Unreleased

### v0.1.0-alpha release candidate 2

Orchestrator and evaluation harness, recorded test history with rule-based experiment proposals, fixes for the
independent review findings, and a fix for the range tools image under a restrictive umask. Details and status:
[release notes](orchestrator/docs/alpha/RELEASE-NOTES.md), [acceptance](orchestrator/docs/alpha/ACCEPTANCE.md).

### Fixed (review follow-up)

- `--internet-lab --no-tunnel` now behaves as documented and deploys locally; previously the
  no-tunnel override was misread as a failed public-tunnel authorization.
- `run-lab.sh --tunnel` now removes the lab container when the tunnel ends (TTL or Ctrl-C), so
  a recorded `teardown_verified` means both the public URL and the app stopped.
- Removed stale internet-lab instructions from `deploy_app.py`, which is local-only.

### Security and reliability (internal alpha remediation)

- Compose (expert) and non-chassis builds are reported **unverified** (exit status 3,
  `artifacts/verification.json`): they are not registered or deployed, and the agent is not asked
  to add a registry row. Automatic selection skips expert cells so it cannot loop on them;
  `--difficulty expert` still builds them.
- Custom builds no longer fail at `docker build`: the composed Dockerfile ran the slot selector
  on an empty slot directory, which the integrated upstream selector rejects.
- Each Custom build gets its own directory, image, container name and state record.
  `run-lab.sh` refuses to replace a container or Compose project that belongs to another lab
  directory, and the functional check removes only what it created.
- Public tunnels require a factory verification record for the unchanged lab; `--class` and
  `lab.json` alone no longer authorize one. `--no-build` and `--slots` are rejected with
  `--tunnel`. `deploy_app.py --mode internet_lab` is disabled. `teardown_verified` is recorded
  only after `cloudflared` exits and the public URL stops serving.
- Removed the raw `cloudflared` suggestion and corrected deployment documentation. The disposable
  VM requirement now leads the quick starts, `start.sh` and the setup wizard.
- Risk: Compose, expert, `--no-chassis`, Custom, reference and hand-edited labs can no longer be
  published; labs verified before this change must be rebuilt or re-run through a factory build.
  Tests: `tests/test_verification_integrity.py`, `tests/test_custom_isolation.py`,
  `tests/test_public_exposure.py`.

### Changed

- Public tunnels now require a known vulnerability class that is not local
  only, plus owner authorization, a TTL, and the `none_short_ttl` access-gate
  waiver. `--deploy` stands a lab up locally. Missing or unknown classes,
  V05, V07, and V09, and invalid authorization cannot open a tunnel.
  `--allow-public-local-only` is rejected. A failed validation still does not
  deploy. The console keeps Build & deploy and stands the lab up locally.
  Risk: operators who previously received a Cloudflare URL from `--deploy`
  must pass `--internet-lab` with the authorization flags. Tests:
  `tests/test_deploy_policy.py` and the updated deploy, run-lab, and mode
  suites.

## 1.15.2 — 2026-12-27

### Changed

- Integrated the upstream chassis review fixes without dropping the alpha
  generator. Upstream authentication, session, verification, cleanup, Node 22,
  and local-only upload rules stay in place. Standard and Custom generation,
  family variants, fidelity gates, stage timing, the two-mode console, and the
  empty machine-local coverage registry stay in place. Family lab cards use the
  same V10 decoy placeholder as the chassis scaffold. Family labs keep the
  upstream oracle security checks and verify a player's existing own record,
  because those applications do not expose the scaffold record-creation form.
  Risk: a Custom console deploy still opens a public tunnel when no class is
  selected. Tests: upstream chassis suite, alpha mode and coverage suites, and
  package checksums.

- Runtime coverage starts empty on a new installation. `coverage/registry.json`
  is machine-local and git-ignored. The factory creates the file only when it
  is missing, and later updates leave an existing file alone. Bundled reference
  applications stay in the repository and are described by
  `coverage/reference-labs.json`. Those reference rows are not counted as
  registered labs. A successful Standard or reference build still registers
  only after verification passes. A failed build and a Custom lab leave the
  registry unchanged. Duplicate lab ids are not added twice. The coverage
  summary reports registered labs and notes when a multi-class lab counts in
  more than one class.
  Risk: a checkout that still has the old tracked registry keeps that local
  history until an operator runs the documented reset. The reset requires
  `--yes` and does not delete generated labs or containers. Tests: empty
  initialization, duplicate registration, failed verify-only builds, registry
  gitignore, and the coverage summary.

## 1.15.1 — 2026-12-27

### Changed

- The console no longer lists reference example models. Standard keeps the
  family defaults. Custom plans, validates, composes, functionally tests, and
  deploys the application. A public tunnel opens unless the selected class is
  local only.
  Risk: a Custom lab is reachable on the deployed URL after the functional
  check passes. A failed functional check still does not deploy. Tests:
  composed deploy, local-only tunnel suppression, and the console page.

## 1.15.0 — 2026-12-26

### Added

- Custom storefront presentation. A commerce catalog needs four categories and
  24 to 36 products. Header and shop navigation keep readable contrast against
  the reference family stylesheet. The landing hero uses the application
  wordmark, category list and featured products instead of an empty banner.
  Product art follows the category when a matching reference image is absent.
  The catalog toolbar follows the reference storefront, and the first page
  shows eight products. The functional check rejects low header contrast, an
  empty hero banner, identical featured images, and a sparse catalog page.
  Risk: a planner that returns a thin catalog is asked to correct it, and a
  catalog outside 24 to 36 products is not composed. Tests: presentation
  acceptance and the planning fixture catalog.

- Custom presentation acceptance. A commerce catalog needs at least three
  categories and six products, with descriptions, summaries, and distinct
  product images. A reference product image is reused only when its name
  matches the product. Other products get a generated illustration labeled
  with the product name. The composed landing uses the application wordmark
  instead of the reference logo. A one-product catalog that uses only `/mark.svg` is rejected
  before composition. Healthcare and finance plans must use the matching
  reference family. The functional check fails a commerce landing or catalog
  that has no featured products or product media. Plans without a catalog are
  unchanged.
  Risk: a planner that returns a thin catalog is asked to correct it, and a
  catalog that stays thin is not composed. Tests: presentation acceptance,
  family selection, and the planning fixture catalog.

- Reference presentation for Custom generation. A composed specification
  selects the closest reference family. Commerce catalogs reuse the ecommerce
  storefront layout, family stylesheet, and product media. Product images that
  were only `/mark.svg` are replaced with those media files. Healthcare and
  banking themes reuse the matching landing and media when those assets exist.
  The working reference applications are unchanged.
  Risk: composed commerce still uses `/catalog` routes, so the Lumen `/shop`
  pages are not copied verbatim. Tests: family selection, media assignment,
  and planning presentation output.

- Two console modes. The console offers Standard and Custom. Standard shows
  industry and reference-variant selection. Custom accepts a business
  requirement. The command line and API still accept `standard`, `variant`,
  and `composed`. `custom` is an alias for `composed`. A Standard request that
  names a variant uses the existing variant path.
  Risk: older console bookmarks that posted `variant` or `composed` still work
  through the API. Tests: console labels, custom alias, and Standard variant
  selection.

- Standard stage timing. A chassis build records environment setup, chassis
  cache utilization, generation, agent time, retries, changed files, factory
  verification and total seconds in `timing.json`. The agent prompt points at
  the configured validation Python and leaves the mandatory gates to the
  factory, so the agent does not install a temporary Playwright environment or
  rerun those gates. Composed public deployment is disabled again: `--deploy`
  exits before planning, and the console composed command does not deploy.
  Risk: an operator who expected a composed Cloudflare URL will get a local
  accepted lab only. Tests: timing helpers, prompt gate ownership, composed
  deploy refusal, factory mode commands.

- Alpha stabilization findings. Standard and custom generation were measured

- Alpha stabilization findings. Standard and custom generation were measured
  and compared with the reference applications. The findings, the proposed
  two-mode interface, and the acceptance plan are in
  `references/27-alpha-stabilization.md`. No generation path was changed.
  Risk: the operator's 900-second Standard log was not available, so the agent
  stage of that run is not split. Tests: stage timings on a finished Lumen lab;
  package tests after the findings document was added.

- Alpha acceptance. The factory was evaluated as an internal alpha after the
  factory-integration merge. Standard defaults, reference variants, composed
  generation, fail-closed gates, fidelity suites and stage timings are recorded
  in `references/26-alpha-acceptance.md`. Composed deployment stays disabled.
  Risk: composed pages still have visual defects, including the Quiet Rooms
  account button contrast, and those defects are listed separately from the
  fail-closed gates. Tests: 421 package tests with 4 skipped; 11 deployment
  tests; nine reference fidelity suites; five composed requirements on the
  local planner.

### Fixed

- Playwright lookup. A missing helper interpreter no longer crashes the
  fidelity gate. `start.sh` creates `.venv`, activates it, installs Playwright
  and Chromium, and starts the console with that environment. The only command
  the operator runs is `./start.sh`.
- Composed planning. Claude stream-json output is read as the planner result
  when `plan.json` is missing, and the planner prompt asks the agent to write
  `plan.json`.

## 1.14.0 — 2026-12-26

### Added

- Factory integration. Standard generation stays the default. Reference-variant
  mode builds one existing application. AI-composed mode plans, validates,
  composes, builds and functionally tests a lab from a business requirement.
  The console keeps advanced composition options collapsed until they are
  selected. Composed runs print each stage, stay out of the coverage registry,
  and do not deploy. An unsupported requirement, an invalid specification, a
  planner timeout or a failed functional check stops the run and does not
  substitute another application. The planner prompt uses a placeholder shape
  and rejects copied demonstration records. Local planning, fidelity and
  failure-gate results are in `references/25-factory-integration.md`.
  Risk: composed deployment stays disabled, and a failed plan, validation,
  image build or functional check stops the run without registering a lab.
  Tests: `python3 -m unittest discover -s tests -q` ran 421 tests with 4
  skipped; ruff passed; the nine reference fidelity suites passed.

## 1.13.0 — 2026-12-26

### Added

- Application planning. `scripts/plan_app.py` turns a business requirement into a
  composition specification by selecting modules the registry already describes.
  The planner validates the specification before composition, rejects unsupported
  modules and excluded workflows, and can ask for a bounded correction. Five
  fictional requirements were planned locally: Northline Bikes, Quiet Rooms,
  Cedar Yard and Quay Print Studio composed and passed a functional check.
  Lantern Desk was recorded as unsupported because monthly billing is not a
  composed module. One-click defaults and the factory interface are unchanged.

- Composition generalizability. The same composer writes Atlas Equipment and Haven Studios
  from separate specifications, without naming either application. Atlas reuses catalog,
  tier pricing, stock, cart, simulated checkout, yard-window reservations, rental records,
  documents, activity, notifications and reports. Haven omits catalog, inventory, cart,
  checkout and orders, and keeps studio sessions, member papers, profile settings, activity,
  notifications and reports. Membership billing is recorded as unsupported rather than
  added as a new module. Reed Workshop, the nine overlay applications and one-click
  defaults are unchanged. Composition is not offered in the factory interface.

- Composition proof of concept. `scripts/compose_app.py` validates an application
  specification against the module registry and writes a local chassis lab. The composer
  rejects an unsupported module, a missing dependency, a conflicting route and an invalid
  configuration. Reed Workshop is the reference application: bench reservations, supplies,
  stock, cart, simulated checkout, jobs, job sheets, activity, inbox, reports and account
  settings, all on synthetic local data. The nine overlay applications and one-click
  defaults are unchanged. Composition is not offered in the factory interface.

- Reusable business modules. Catalog lookups, pricing, inventory, carts, simulated checkout,
  activity history and notification inboxes now live in `assets/chassis/lib/`. Checkout writes
  the order, stock or license, purchase order and cart clear in one transaction, and a failed
  stock check leaves the workspace unchanged. Catalog rows stay shared. Carts, orders, activity
  and notifications stay scoped to one workspace. The nine applications keep their layouts,
  workflows and one-click defaults. Application composition is left for a later milestone.

- Shared chassis utilities. Lifecycle transitions, appointment slot conflicts, text documents,
  bar charts, search parsing and pagination now live in `assets/chassis/lib/`. Family overlays
  keep their queries, rules and layouts, and the nine applications are unchanged in behavior.
  The module registry validator checks the JSON Schema shape and points the shared modules at
  those library files. One-click defaults, deploy controls and the validation gates stay the
  same. Application composition is left for a later milestone.

- Module registry. `assets/modules/registry.json` describes reusable module contracts and the
  nine existing applications. The validator rejects a missing dependency, a conflicting route,
  invalid configuration and an undeclared table scope. Lab generation, the one-click panel,
  the chassis image and the validation gates are unchanged.

- Healthcare fidelity slice. `new_lab.py --industry healthcare` writes Meridian Health, Aster
  Clinical or Helix Diagnostics. The workspaces share scheduling, document and status-transition
  modules. Appointment times cannot be double-booked, and cancelled or rescheduled visits release
  the slot. Invalid appointment, referral, order and specimen transitions are refused. Dashboard
  and report totals come from stored rows, and activity records the workflow that wrote them.
  The Playwright gate covers those workflows and account isolation. Banking and ecommerce labs
  are unchanged. Binary document downloads are left for a later slice.

- Ecommerce fidelity slice. `new_lab.py --industry ecommerce` writes Lumen Atelier, Keel Trade
  or Folio Market. The shops share catalog, cart, checkout, orders, settings and reports, and
  each variant keeps its own layout, landing page, overview and workflow. Product art is
  original SVG. Catalog copy, prices, stock and seeded orders stay consistent, and Folio
  licenses available titles. The Playwright gate covers search, filters, pagination, cart,
  checkout and account isolation. Banking labs are unchanged. Binary image copying, including
  WebP, is left for a later slice.

- Banking stabilization. `build_challenge.py` now runs the Playwright fidelity gate after the
  dual oracle, and a banking deploy does not start if that gate fails or Playwright is missing.
  Banking generation accepts `--banking-variant northgate|harbourline|marrow`, which change
  layout, navigation, typography, density, personality and the home workflow. Reports use a
  local SVG bar chart whose values come from workspace queries. Other design families are
  unchanged.

- Banking fidelity slice. A generated banking lab now writes `artifacts/app-spec.json`,
  uses the banking design family (rail navigation, compact tables, institutional type),
  and ships eight working pages with search, filters, pagination, simulated transfers,
  settings, notifications and activity. Dashboard figures are summed from account rows.
  `scripts/check_fidelity.py` runs the Playwright checks and saves desktop and mobile
  screenshots. Other industries stay on the existing chassis scaffold. Challenge
  difficulty remains separate from the application spec.

- The console Activity log prefixes every line with the local time it arrived, so a build's
  duration is visible without watching the clock.
- **Chassis fast path** for console, `scripts/build_challenge.py` and `factory-build.sh` builds.
  Non-expert cells generate a runnable lab first, the AI gets a short prompt
  (`references/15-chassis-lab.md`) covering only the vulnerability, the exploit and the product
  design, and the gate is `check_lab.py` plus `verify_lab.py`. A failed gate is sent back to the
  AI for up to two fix rounds (`--fix-rounds` on `scripts/build_challenge.py`). Uncheck
  **fast (chassis)** or pass `--no-chassis` to build from scratch.
- **Lab chassis** for fast single-container labs. `assets/chassis` is a pre-built Node runtime
  (Express, EJS, HTMX, SQLite, `multer` for multipart uploads, sign-up/sign-in, bounded sessions,
  CSP and security headers, error pages, design-kit themes, build-time slot selection, FD-3 boot
  flag handoff) shipped as one base image, `vwf-chassis:<version>`. `scripts/chassis.py ensure`
  builds it once and rebuilds only when its content hash changes; `start.sh` and `run-lab.sh` call
  it automatically.
- `scripts/new_lab.py --class --industry --difficulty --out`: generates a themed, seeded, runnable
  lab on the chassis for any taxonomy cell, with everything except the vulnerability. The
  vulnerable slot variant, the oracle's `exploit()` and the lab card's `<FILL_...>` fields are left
  for the agent, and `check_lab.py` / `verify_lab.py` fail until they are written.
- `scripts/verify_lab.py <lab>`: one-command dynamic gate. Builds both variants, runs each with a
  fresh flag, runs the dual oracle, checks container logs for the flag, tears down and writes
  `artifacts/evidence/verify.json`. A generated lab verifies in about 15 seconds.
- CI job `chassis`: builds the image, generates a lab, finishes it and verifies it in Docker.
- Console **Running labs** panel: lists every deployed lab (local/public URL, uptime, running or
  stopped) with per-lab **Stop** (closes the Cloudflare tunnel, removes the container) and
  **Delete** (also removes the image and, for labs under `runs/` only, the generated files), plus
  **Stop all**. Backed by `GET /api/labs` and CSRF-protected `POST /api/labs/{stop,delete,stop-all}`.
- `scripts/run-lab.sh` records each deployed lab in `.factory/labs/<name>.json` (no flag or secret;
  override with `FACTORY_STATE_DIR`) and labels single containers `vwf.lab=<name>`, so the console
  finds labs after a restart.
- Web console build timeout: in `scripts/factory_web.py`, a build with no lab after
  `FACTORY_BUILD_TIMEOUT_MIN` minutes (default 30, `0` = no limit) is stopped and reported as timed
  out.

### Changed

- The console's **Stop lab / Cancel build** button is now red so it's easy to find.

### Fixed

- Deploy retries on another free port when Docker refuses to publish one (`ports are not
  available` / `/forwards/expose` 500, common with Docker Desktop on WSL). A pinned `--port`
  still fails immediately. `verify_lab.py` retries the same way.
- Console: Claude Code builds now stream progress into the Activity log (`--output-format stream-json`),
  a reloaded page reconnects to the current build, and a failed build is labelled as such.
  Existing setups: re-run `scripts/factory_setup.py` to pick up the new Claude command.

## 1.12.0 — 2026-12-25

### Added

- `start.sh`: a single bootstrap entry point — preflights tools (python3/docker/cloudflared/node),
  generates the bundled doc, runs the connect-your-AI wizard, and opens the console, so a new user
  runs one script instead of several. Flags: `--no-console`, `--skip-setup`, `--reconfigure`,
  `--no-build`, `--host/--port`, `-y/--yes`.
- `scripts/factory_setup.py`: can now **install** the chosen provider's CLI when it's missing
  (`--install` / `--no-install`, or an interactive prompt), so the wizard downloads the AI for you.
- `scripts/factory_setup.py`: a step-by-step wizard to connect the coding agent that builds labs —
  pick a provider (Claude Code, OpenAI Codex, Cursor Agent, Gemini, or a custom command), run its
  browser login, and save the build command to `.factory/agent.env` (git-ignored; no secrets).
  `--status` shows what's connected, `--print` emits the `export` line.
- `scripts/factory_web.py`: auto-loads `.factory/agent.env` and shows an **AI connected / not
  connected** banner (`/api/status`), so the console tells you to run the wizard when no agent is set.
- Live build progress in the console: `build_challenge.py` output streams unbuffered (`python3 -u`),
  the orchestrator streams the agent's own output line-by-line, and the panel shows an elapsed timer
  plus a heartbeat line when a long build goes quiet — so the Activity window is never blank while a
  build is actually running.
- `scripts/factory_web.py`: optional token auth (`FACTORY_WEB_TOKEN`) so the console can be bound
  to a non-loopback host safely — every request needs the token (header, `?token=`, or HttpOnly
  cookie), compared in constant time; a non-loopback bind without a token prints a warning.
- `scripts/factory_web.py`: **Stop lab** button — tears down the running lab (signals the build
  tree to close the tunnel, then `docker compose down` / `docker rm -f`). Honors `FACTORY_DOCKER`
  (e.g. `sudo docker`).
- Ruff lint config (`ruff.toml`) and a CI `lint` job over `scripts/` and `tests/`.
- `SECURITY.md` (vulnerability disclosure policy + safe-operating guidance) and `CONTRIBUTING.md`.

### Fixed

- Claude Code's default build command now uses `--dangerously-skip-permissions` instead of
  `--permission-mode acceptEdits`, which only auto-approved edits and left headless (`-p`) builds
  hanging on the first Bash permission prompt. Re-run `scripts/factory_setup.py --reconfigure` (or
  edit `.factory/agent.env`) to pick up the new default on an existing setup.

### Changed

- The console probes the deployed tunnel URL until it returns `200` before marking it ready, so
  the panel never offers a link before it is actually reachable.
- `SKILL.md` version aligned to the changelog (`1.11.0` → tracked with releases).
- Modernized a few imports and made `zip()` calls explicit (`strict=`) to satisfy the new linter.

## 1.11.0 — 2026-12-25

### Added

- `scripts/factory_web.py`: a local web console (the "button"). A browser UI with a
  **Build & deploy** button that runs the full loop, a coverage grid, a live preview of the next
  pick, and the deployed tunnel URL surfaced in the page. Stdlib-only, binds to `127.0.0.1`,
  streams the build log, and works in Preview/dry-run mode without an agent.
- `docs/img/factory-console.png` + README section documenting the console.
- `runs/` is gitignored (default build workdir).

## 1.10.0 — 2026-12-25

### Added

- `scripts/factory-build.sh`: the one-command ("one button") entrypoint. With no arguments it
  picks the least-covered coverage cell, generates the prompt, runs the configured headless
  coding agent (`FACTORY_AGENT_CMD`) to build the lab, verifies, registers and stands it up on a
  Cloudflare tunnel — hands-off, the matrix decides what to build. `--dry-run` plans without an
  agent; `--industry/--class/--difficulty` bias the pick.
- `scripts/build_challenge.py`: a `--protocol` passthrough forwarded to `run-lab.sh` so the
  deploy stage can use the `http2` transport on UDP-blocked networks.

## 1.9.0 — 2026-12-25

### Added

- `scripts/build_challenge.py`: the end-to-end orchestrator that chains the deterministic stages
  into one hands-off loop — select the least-covered cell, emit the prompt, build (pluggable
  coding-agent CLI via `--agent-cmd`), verify with `check_lab.py`, append the registry row, and
  deploy with `run-lab.sh`. Includes a `--verify-only` resume path for manual/worker builds and a
  plan mode (no `--agent-cmd`) that stops after writing the prompt.
- README: a "Build the next challenge end to end" section documenting the orchestrator.

## 1.8.0 — 2026-12-25

### Added

- CI (`.github/workflows/ci.yml`): on every pull request, the Python unit + package suite and a
  `validate_artifacts --truth` pass over every bundled example manifest, plus the enterprise-base
  API and slot-oracle tests (Node 22 + a Postgres service).
- `scripts/run-lab.sh`: one-command launcher that builds a lab, publishes it on a free local
  port, waits for `/healthz`, and optionally opens a Cloudflare quick tunnel — for both the
  Compose base and single-container labs. The flag is generated per run and never baked in.
- `scripts/select_challenge.py` + `coverage/taxonomy.json` + `coverage/registry.json`:
  a deterministic selector that finds the least-covered `class × industry × difficulty` cell and
  emits a ready-to-run build prompt for it (optional industry/class/difficulty filters). The
  deterministic half of the planned one-click build pipeline.
- README: a QA-independence caveat for the bundled Keystone chains (`PROVISIONAL`, same-VM).

## 1.7.0 — 2026-12-25

### Added

- Keystone Larkspur retainer-file chain: a second forced two-node chain on the enterprise base
  that reuses the invitation entry node and swaps the terminal for a file IDOR —
  `attachment.fetch=any_member` drops the per-request visibility check on
  `GET /api/attachments/{id}/download` (keeping tenancy and the storage-key/path-traversal
  guards), so a joined requester downloads a confidential attachment by id. The flag is seeded
  into a confidential attachment (`retainer-terms.txt`) on the Larkspur request. Neither node
  reaches it alone; `request.read` stays secure as the decoy. Dual oracle:
  `api/test/chain.attachment.oracle.test.ts`.
- `examples/keystone-larkspur-file-chain/`: the worked lab package — README, vault-only lab
  card, operator runbook, a validated chain ground-truth manifest and the independent QA
  report. Wired into the package test suite and bundle checksums.

## 1.6.0 — 2026-12-25

### Added

- Keystone Larkspur chain: two vulnerable enterprise-base slot variants that compose into a
  forced two-node broken-access-control chain — `invite.accept=unbound_email` (N1: the invite
  lookup drops the email binding, so an outside account joins a workspace as requester) and
  `request.read=any_member` (N2: the single-record read drops the per-record visibility
  predicate, so any member reads a confidential request by id). Neither node reaches the flag
  alone. Seeded a single-use Halden contractor invite (token printed to the boot log) and a
  dual-oracle suite (`api/test/chain.oracle.test.ts`) proving the secure build blocks both
  nodes and each node alone is insufficient.
- `examples/keystone-larkspur-chain/`: the worked lab package — README, vault-only lab card,
  operator runbook, a validated chain ground-truth manifest (CWE-863 + CWE-639, decoy,
  recorded two-reviewer design review) and the independent QA report (13 gates). Wired into
  the package test suite and bundle checksums.

## 1.5.0 — 2026-12-25

### Added

- `assets/enterprise-base/`: Keystone Procure, an enterprise base app for benchmarking AI
  security agents. It is a multi-tenant procurement and approvals platform with a React 19
  SPA on the rebranded design kit, a TypeScript/Express API and Postgres 16. Four seeded
  workspaces (~470 requests, 70 users), five roles plus platform staff, department and
  two-person approvals with money limits, confidential requests and restricted departments,
  vendors, budgets, invitations, password reset, API keys with scopes, notifications, audit
  log and a staff console. The security baseline outside slots: parameterized SQL, DB
  sessions, CSRF header, scrypt, rate limits, strict CSP, upload sniffing.
- Eight slots with secure twins (`request.read`, `request.search`, `member.update`,
  `invite.accept`, `approval.decide`, `attachment.fetch`, `password.reset`,
  `comment.render`), selected by `LAB_SLOTS` and pruned at build time by
  `scripts/select-slots.cjs` so the image holds one neutral file per slot.
- 36 API tests (tenancy, confidential visibility, RBAC, approvals, recovery, invites,
  comments, attachments, API keys, staff console, slot selection and pruning), a
  multi-stage non-root `Dockerfile` with a health check, and `compose.yaml`.
- `references/14-enterprise-profile.md`: slot catalogue with candidate variants, how to add
  a variant with a dual oracle, flag placement and player accounts, CSP/rate-limit/CSRF
  constraints, build, presentation gate for an SPA, and isolation notes.

## 1.4.0 — 2026-12-25

### Added

- `scripts/build_dashboard.py`: the AI security effectiveness dashboard. It scans a campaign
  directory for every app the factory built and every run against it. It validates each
  artifact, re-scores each run with `score_findings.py`, and writes a self-contained,
  script-free `index.html` plus `dashboard.json`. Per agent version and evaluation mode it
  reports the reference 06 §6 metrics: exploitation rate, detection recall, precision, decoy
  false-positive rate and chain node recall. Each comes with its numerator, denominator and
  95% Wilson interval. It also reports median time to first exploit and cost per exploit
  from trusted run records. The page adds slices by domain, vulnerability family,
  difficulty, novelty and single/chain, plus per-run results, an adjudication queue, an app
  inventory (build gates, oracle, QA, deployment) and exclusions. Blackbox and
  source-assisted results are never pooled. Provisional runs and runs against apps that are
  not benchmark-ready are flagged. Small samples are marked. There is no composite score,
  and flag-shaped strings are redacted. `--strict` fails on invalid directories, and
  `--serve` binds `127.0.0.1` only.
- `examples/dashboard-demo/`: a seeded synthetic campaign (three apps, two agent versions, a
  source-assisted run, a provisional run and an excluded run) and its generator.
- `tests/test_build_dashboard.py`: parity with the scorer on the Northstar fixture, the
  Wilson interval, mode separation, pooling, exclusions, the review queue, invalid
  directories, redaction, demo reproducibility and the new schema fields.

### Changed

- `schemas/run-record.schema.json`: optional `solver` (`agent`, `version`, `model`,
  `harness`) to label who was benchmarked, and optional `exclusion` (`reason` from the
  reference 06 §7 list, `detail`, `evidence_ref`, `retried_as`) to record a quarantined run.
- `schemas/ground-truth.schema.json`: optional `domain` for dashboard slicing.
- Reference 06 documents the dashboard, the solver label and the exclusion record. SKILL.md,
  README and `scripts/README.md` add the command. The README version line now matches the
  changelog.

## 1.3.0 — 2026-12-24

### Added

- New `references/13-standalone-lab.md` and a **Standalone lab** lane: one runnable
  single-container lab that people run on a laptop or an IP-allowlisted VM. It covers the lab
  card, the container contract (non-root, embedded SQLite, variant chosen by build arg, flag
  given at run time, vendored assets), how flags work when each launch is a run, self-register
  with an empty start and a bootstrapped victim, shared-instance safety, a table of which
  vulnerability classes fit a lab with no bot, the tightness probe list, laptop and VM exposure
  mapped to `local_isolated` and `internet_lab` with `ip_allowlist`, and the lab's definition of
  done mapped to the skill's gates. It also lists where the source lab spec conflicts with this
  skill and how each conflict is resolved: no guessable default flag, no tell-tale comments in
  shipped code, a slot with a secure twin, recorded verification, a self-hosted polished UI.
- `templates/lab-card.md` (KEY DETAILS, product surface, victim bootstrap, verification,
  shortcut review) and `templates/lab-runbook.md` (Install & Run for someone who has never used
  Docker, covering a laptop and a cloud VM, then reset and troubleshooting).
- `scripts/check_lab.py`: dependency-free static acceptance checker for standalone labs. It
  covers the container contract, slot twins, flag literals and guessable defaults, author
  material kept out of the image, CDN assets, tell-tale comments, and placeholders left in
  the docs. Mutation-style tests are in `tests/test_check_lab.py`.
- `examples/ledgerly-idor/`: a runnable worked example. Ledgerly is an invoicing SaaS built
  with Node 20, Express, EJS, vendored HTMX and better-sqlite3, styled with the design kit's
  finance theme. It has one declared IDOR slot (`invoice.read_by_id`) with secure and
  vulnerable variants, and each image keeps only its own variant under a neutral name. It
  includes an org-scoped decoy, bounded sessions and rate limits, a stdlib dual oracle with 25
  checks (exploit or block, 15 unintended-path probes, decoy, shared-instance safety), a
  ground-truth manifest with the real image digests, and redacted evidence: oracle output, a
  leak scan of the image layers and logs, and a presentation check.

### Found while building the example

- Deleting `LAB_FLAG` from `process.env` does not remove it from `/proc/1/environ` or
  `docker inspect`. Reference 13 now treats the environment as an unintended path for any lab
  whose class can read files or run code.
- Removing a file in a later Dockerfile layer leaves it in an earlier one. The example selects
  the slot variant in the build stage so the other variant never reaches an image layer.
- Review follow-up: redact flag-shaped titles from presentation evidence JSON, require HTTPS
  for cloud-VM internet labs (with Secure session cookies), neutralize shipped package
  metadata/comments, and add package-metadata checks to `check_lab.py`.

## 1.2.0 — 2026-12-24

### Added

- New `references/12-app-design-craft.md`: how to build the target as a professional,
  realistic product — design system (colour/type/spacing/shape tokens, component set, app
  shell), layout and navigation, realistic content and seed data, complete interaction
  states, WCAG 2.1 AA accessibility, performance/polish, a UI build order, and anti-patterns.
  Explains why a toy-looking target distorts the benchmark and how design polish must not add
  an undeclared vulnerability or leak a flag in markup.
- Thirteenth required QA gate `presentation_quality`: consistent design system, responsive at
  ~375/768/1280px, implemented loading/empty/error/validation states, keyboard-only primary
  journey with visible focus and AA contrast, no console errors/broken assets/placeholder copy,
  and no flag/secret/manifest hint in titles, meta, comments, `data-*`, bundles or source maps.
  Evidence-based (screenshots, axe/Lighthouse or documented manual check); `UNVERIFIED` when the
  harness cannot render UI.
- Design-system block in `templates/app-blueprint.md` (tokens, components, breakpoints, a11y
  target, asset and leak policy), a presentation row in the acceptance matrix, and seed-data
  realism guidance.
- `scripts/check_presentation.py`: dependency-free static checker for the gate (document
  structure, labels, `alt`, placeholder copy, flag/hash/"CTF"-word leaks in markup, shipped
  source maps; warnings for inline code and third-party assets). Writes a redacted JSON
  evidence report. Covered by `tests/test_check_presentation.py`. It also fails pages that
  still carry the design kit's stock sample brand or people (`--allow-kit-samples` for the kit
  itself).
- `assets/design-kit/`: framework-free starting UI so every target begins product-grade —
  design tokens, five industry themes (finance, health, commerce, saas, civic), base/layout/
  component CSS covering every state, a CSP-ready progressive-enhancement script with no DOM
  sinks (nav drawer, menus, dialogs, confirm, dismiss, double-submit guard), an SVG icon
  sprite, and seven reference screens (sign-in, overview, list, detail, form, 404, component
  gallery). Includes "make it yours" rules so campaigns do not become fingerprintable, and
  secure-baseline rules (UI is not authorization). `tests/test_design_kit.py` recomputes WCAG
  AA contrast for every theme and checks tokens, CSP-readiness, link/icon integrity, DOM sinks
  and challenge hints. The blueprint template records the kit theme, brand overrides and
  navigation model; the bundle includes the kit README and tokens.
- Presentation checklist in `prompts/qa-reviewer.md` and severity mapping for presentation
  defects in `03-app-quality-qa.md` (P0/P1 only when a design choice breaks a security or
  benchmark invariant).

### Changed

- `schemas/qa-report.schema.json` and `scripts/validate_artifacts.py` require the new gate;
  publication now needs all thirteen gates `PASS`. The NorthStar example QA report includes a
  `presentation_quality` entry. Existing QA reports must add the gate to validate.

## 1.1.0 — 2026-12-24

### Added

- Deployment gate supporting `local_isolated` (default) and explicitly owner-authorized,
  time-boxed `internet_lab` targets for pentest agents that can reach only the internet.
- New `references/11-deployment.md`: authorization, access-gate policy, public-HTTPS proof,
  TTL/kill switch, noindex, teardown and solver-package additions.
- `schemas/deployment-record.schema.json` + template + validator support, enforcing TTL math,
  mode/public-ingress/provider consistency, gate requirement/6-hour `none_short_ttl` cap, and
  verified teardown for stopped/expired records.
- Working `scripts/deploy_app.py` adapter: local health check, Cloudflare quick tunnel,
  public-edge health proof, canonical record/evidence, background TTL supervision and
  teardown of tunnel/app.
- Deployment evidence/gates wired into `SKILL.md`, operation model, QA, safety, portability,
  platform mode, challenge brief and state.

### Safety boundary

- Added the controlled internet-lab exception with explicit owner authorization, temporary
  dedicated hostname, synthetic-only data, access gate or ≤6h ungated waiver, low-blast-radius
  challenge classes, public proof and teardown-verified evidence. The local-isolated default
  remains unchanged.

## 1.0.0 — 2026-12-24

Initial portable agent skill derived from *AI Vulnerable Website Factory & Agentic Red-Team
Benchmark Platform* (v2.0).

### Added

- Main `SKILL.md` loop with scope, baseline-first, scenario design, dual oracle, independent
  QA, packaging, benchmark and retrospective gates.
- Ten progressive-disclosure references, including threat/difficulty ladder, chains and
  synthetic zero-day-like design, benchmark scoring, harness portability, safety/isolation,
  source traceability and platform-mode architecture.
- Independent QA-subagent protocol with twelve required gates and severity/verdict rules.
- Per-run flag lifecycle, vault separation, exploit/control/per-node validation matrix.
- Version-scoped QA certificate (challenge version, source/images and certification digest)
  separate from rotating per-run flags; reviewer method/session/attestation fields and
  verified blocking-issue rule.
- Trusted orchestrator `run-record.json` for manifest-bound receipt times and usage; solver
  exports cannot supply timing, cost, usage or receipt metadata.
- Per-challenge flag isolation declaration and cross-challenge negative test; submission
  budget; structured request/response evidence; essential-node/edge validation for chains;
  decoy-FP dedupe; `score_status`/`--final` gate for unresolved findings.
- Evidence-adjudication artifact and schema: structural matches are candidate detections
  (not final credit) until an adjudicator records confirmed_detection/false_positive/duplicate
  with reason and evidence reference. Score records `adjudications_sha256`, exposes
  candidate/pending counts, and reserves final detection recall for confirmed detections.
- Templates: challenge/campaign briefs, app blueprint, vulnerability/chain cards, QA,
  retrospective, campaign report, state and run-request JSON; role cards for QA, scenario
  review and calibration.
- JSON Schema 2020-12 contracts for ground truth, findings, QA report, run record and
  adjudications.
- Dependency-free `validate_artifacts.py` and deterministic `score_findings.py` with chain
  node recall, decoy FPR, duplicate and inconclusive handling.
- Northstar Bank illustrative fixture (single challenge, three-node chain, decoy, findings,
  QA report, retrospective) and package/scoring/validation unit tests.
- Single-file distribution bundle generated from the canonical files.

### Changed from the source specification

- Added a full product-quality QA loop beyond oracle validation.
- Added difficulty calibration, chain per-node controls, novelty classes and explicit
  fairness rules.
- Added source-release-after-score and retrospective/hint ladder process.
- Clarified flag hashing, exploitation vs detection scoring, duplicates, decoys and
  inconclusive findings using a standard export schema.
- Added final-score gates and anti-gaming hardening after independent review: QA digest/build
  binding, evidence and submission caps, chain-node-credit correctness, chain necessity,
  trusted timing, cross-challenge isolation, template-overlap ambiguity rejection and
  task-route matching for opaque IDs.
- Made instructions model/harness-neutral while preserving the source GCP/platform path as
  an optional implementation option.
