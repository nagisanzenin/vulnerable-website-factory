# Operator guide

Commands run on the control plane: `current/deploy/ctl.sh cli <command>`.

## First application (acceptance)
    start first-app --kind compose --runner exec-1
    production                          # until first-app leaves "generating"
The first blueprint is the banking application, whose checker is the most established. Expect `candidate`
and `Quality verified`. Then run a second (`second-app`): that one is a generic composition.

## Enable the schedule
    schedule --set runner=exec-1 --set daily_target=10 --set concurrency=1 --set 'window=["00:00","24:00"]'
    schedule --set enabled=true
It is off by default. Times are the control plane's clock. `daily_job_limit` (default 50) counts every
attempt, so 10 applications with retries fit.

## Watch
- Console, `Daily production` and `Real applications (composed)`.
- `production`: today's target, passed, quarantined, in progress, unused blueprints, reasons.
- Screenshots and reports: on the execution host under `<workdir>/logs/quality-<job>-<attempt>/`.

## Stop
    schedule --set enabled=false        # no new applications; queued ones still run
    emergency-stop                      # pause and cancel everything
Then `schedule --set paused=false` to resume.

## When something is quarantined
The reason is in `production` and the console. A quality failure is deterministic and is not retried; its
functionality is not offered again. An error (host, image, network) is retried up to `max_attempts`; after
fixing the cause, retry it from the console's workflow table.

## Test record and experiments
    tests [APP]                          # every attempt, JSON lines
    research list APP                    # proposals and results
    research approve ID --user NAME      # runs it once, in an isolated range
    research report APP                  # comparisons with the baseline
    audit verify
Proposals are off until `schedule --set auto_propose=true`. Approving is the only thing that runs one. Read the
[feedback cycle](FEEDBACK-LOOP.md) first: the evaluator is scripted.

## Existing functions
Lab verification, approvals and research cycles work as before (`orch research --help`), on a dedicated
execution host only.
A generated application is never verified as a lab and never used in an experiment.
