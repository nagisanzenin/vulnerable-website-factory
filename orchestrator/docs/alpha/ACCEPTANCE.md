# Acceptance status

**Release candidate 2 is not accepted.** It waits for review, CI and the host checks marked outstanding below.

**Real-host acceptance is incomplete.**

## Demonstrated on deployed hosts, on release candidate 1
Reported by the operator; the records are private and were not part of this review. The distributed feedback loop
worked end to end with the **scripted** evaluator: tests were recorded, a follow-up experiment was proposed, a person
approved it, it ran, and it was compared with its baseline. This shows that the workflow functions. It is **not**
evidence that any defense is effective, and it says nothing about an AI agent.

An earlier experiment failed because the runner ran with umask 077. It stays in the record as failed. The cause
was taken to be unreadable files in the experiment's build context.

## Changed since release candidate 1
One code change: the range tools image now sets its own file modes (`orch/experiment.py`), with a test under
umask 077. **This fix has not been run on a real host**, so the demonstration above does not validate it. Repeat
one experiment with the runner under umask 077 before accepting this release.

## Outstanding
| Item | Status |
|---|---|
| PostgreSQL integration tests | see the pull request's checks; not run on a deployed host |
| Container builds and composed-application quality gates on real hosts | no evidence recorded |
| Real backup and restore validation | no evidence recorded |
| One experiment on a real runner under umask 077 | not run |
| Cancelling a running job on a real host | no evidence recorded |
| Browser checks: sign-out, recovery, lockout, recovery codes | no evidence recorded |
| Final evidence collection with checksums | no evidence recorded |
| Applying a restore to a throwaway copy with real Docker | no evidence recorded |
| Banking and generic application through the quality gate on this code | no evidence recorded |
| Every application shape building with no network | no evidence recorded |
| Added-latency measurement (target: p95 under 50 ms) | not run |
| Independent security review of the changes | requested with this pull request |
| Planted-account rule (either indicator counts) | provisional, awaiting reviewer |
| 15-minute account lockout | provisionally accepted |

Automated test results belong to the pull request's checks, not to this file.
