# v0.1.0-alpha, release candidate 2

Status: see [Acceptance status](ACCEPTANCE.md). Not accepted yet.

## Fixed after review
- Scripts are committed executable. Partial updates no longer reset omitted fields.
- Backups are staged on the data volume; a restore applies completely or not at all.
- Generated applications pass the contrast and empty-header checks.
- Verification builds have no network. Stuck commands can be stopped. Lab execution is off unless configured.
- Flags, planted keys and tokens stay off command lines and out of logs.
- Defense proxies bound request and response sizes and apply rate limits in every enforcing condition.
- Portal: recovery, lockouts, mailbox access, password hashing and recovery codes are hardened.
- The range tools image is readable whatever the runner's umask is.
- Merged with upstream `main`, keeping its server, verifier and run-command hardening.

## Added
- Every test attempt is recorded append-only and chained into the audit log.
- Rule-based proposals for the next experiment, run only after a named approval.

## Behavior changes
- Mail in a generated portal is readable only while signed in. A signed-out browser sees only its own live
  reset link.
- Ten wrong second-factor or payee codes lock that check for the account for 15 minutes.
- Signed-out portal forms use a signed, expiring token instead of a session.
- The `vwf-chassis:2` image must be rebuilt: same tag, new content.

# v0.1.0-alpha

## New
- The scheduler generates real applications: compose, build, quality gate, register or quarantine.
- 353 distinct configurations, never repeated; configurable daily target (default off).
- A browser checker for generated non-banking applications.
- Service units for a persistent runner and its port forward.
- Real and mock records are labelled; a `production` command and console section.

## Changed
- The scheduler no longer creates mock workflows. It needs `runner` set.
- `deploy/validate.sh` starts one mock workflow by hand and leaves the schedule alone.

## Contents and pinning
One commit holds the factory (repository root), `orchestrator/` and `evaluation/`. The runner pins that
commit as both `verifier.commit` and `evaluation.commit`.

This is a reviewed snapshot. Internal working history, server-specific runbooks and recorded run evidence
are not published.

Also needed, not stored here: `python:3.12-slim`, `node:20-bookworm-slim`, and the tester image built in
`DEPLOY.md`.

## Verification
- Orchestrator tests pass with a stub Docker; tests that need Docker or unpublished history are skipped.
- Factory composition, generator, checker and package tests pass.
- Not yet run: the generation workflow on a real execution host. See `LIMITATIONS.md`.
