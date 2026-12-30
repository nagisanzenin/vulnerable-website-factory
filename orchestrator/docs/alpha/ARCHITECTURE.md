# Architecture

    control plane (small private host)                 execution host (its own VM)
    console on loopback ── SSH port forward ◄───────── runner (pulls jobs, listens on nothing)
    worker: scheduler, workflows, audit                pinned factory checkout  → composes, checks
    SQLite                                             Docker, no network       → builds, runs

- The control plane never runs a generated application and holds no Docker socket.
- The runner claims one job at a time, proves container isolation at start, and sweeps after every job.

## Real application generation
1. The scheduler picks a **blueprint** (functionality) that has never been used (`orch/blueprint.py`).
2. It registers the application as `generating` and queues one `compose` job.
3. The runner runs the factory's `scripts/generate_app.py`, which turns the blueprint into a specification,
   applies the planner's validation and composes the lab. No model or network is used.
4. The quality gate builds it offline, runs it with no network, proves the isolation, and runs the checker.
5. Pass: `candidate` with "Quality verified". Fail: `quarantined` with the reasons. Errors are retried,
   then quarantined.

## Three separate records
- **Quality**: the browser gate passed for these exact bytes.
- **Vulnerability**: an oracle verified a lab.
- **Research eligibility**: derived from vulnerability verification only. A generated application never
  becomes eligible.

These are different claims and none implies another. Two more, about the process itself:

- **Automated testing**: verification follows a build, composed applications pass the quality gate, and every
  attempt is recorded. A passing test says the run completed, not that a defense worked.
- **Rule-based self-improvement** (what exists): fixed rules propose the next experiment from recorded results,
  changing the defense profile or the scripted behaviour. A person approves it. See [the feedback cycle](FEEDBACK-LOOP.md).
- **AI-driven self-improvement** (future, not built): a model proposing or changing defenses or code. No model is
  called anywhere in this release.

Origin is recorded per application: `composed` (real), `lab`, `mock` or `registered`.
