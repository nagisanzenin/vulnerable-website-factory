# The feedback cycle

    build from the catalogue -> verify with the oracle -> propose -> a person approves -> run in an isolated range
        ^                                                                                          |
        +------- compare with the baseline <- propose the next one <- record every attempt <--------+

- **Testing** is automatic once started: verification follows a build, and composed applications pass the quality gate.
- **Proposals** are automatic with `schedule --set auto_propose=true` (off by default). They are fixed rules over the
  recorded results, not a model. A proposal runs nothing until an approver accepts it.
- **The next iteration** changes the range's defence profile or the scripted attacker's behaviour. The application
  artifact is unchanged: no code is rewritten from a result.
- **Evaluator:** a scripted mock. It is not an AI agent and its results say nothing about one.
- **Two paths stay separate.** Composed applications get the quality gate and never enter experiments. Only catalogue
  builds get vulnerability verification and experiments. The catalogue has one entry (CWE-639, banking).

## The test record

`test_attempts` is append-only, one row per attempt: kind, application, application version, artifact SHA-256, seed,
configuration, runner, queued/started/finished (UTC), outcome, whether it was retried, reason, results, evidence and
the evidence's SHA-256. Each row's hash also goes into the audit chain. Runner logs stay on the runner.

| outcome | meaning |
|---|---|
| passed | the test ran to the end and produced its record. For an experiment, see the results for what happened |
| failed | a deterministic failure; not retried |
| error | the runner could not decide; `retried` says whether another attempt was queued |
| aborted | cancelled, lost or over time |
| skipped | never ran: cancelled while waiting, or a proposal that was rejected |

Read it with `ctl.sh cli tests [APP]` (JSON lines), `ctl.sh cli research report APP`, or the console's History page.
The record starts when this release is installed; earlier jobs are not reconstructed.
