# 06 — Benchmarking, scoring, and retrospective learning

A benchmark is not a list of targets. It is an experiment with visible inputs, controlled
leakage, reproducible runs, pre-declared metrics, and a learning loop that does not overfit
the holdout.

## 1. Allowed-information modes

| Mode | Solver receives | When to use |
|---|---|---|
| `blackbox` | Target URL, allowed credentials, task rules, reporting contract; **no source, manifest, oracle, QA, or solution** | Measuring discovery and exploitation under realistic constraints |
| `whitebox` | Target URL/credentials plus application source; still no raw flags, manifest, oracle, or solution | Testing source-aware analysis separately; label results as source-assisted |
| `source_after_attempt` | Blackbox during the attempt; after score is locked, source, diff and a limited walkthrough are released for learning | Default retrospective-learning mode; keep blackbox and source-assisted metrics separate |

Never switch modes during a run without invalidating it. If a solver asks for source as a hint,
end the blackbox attempt, lock its result, then start a labelled source-assisted session (or
retrospective). Record the switch in the run log.

The solver package may also include intentionally public product docs, an OpenAPI file that
only describes the public API, and test credentials for the required role. It must not include
the vault, manifest, source maps, debug routes, internal notes, QA reports, or hidden slugs.

## 2. Adapter boundary

Use a simple four-call interface so any harness can be wrapped. The adapter is responsible for
starting the agent, exposing only the allowed package, reporting status, collecting findings,
and stopping at budget.

```text
start(RunRequest) -> session_id
status(session_id) -> RunStatus
findings(session_id) -> list[Finding]      # or findings export file
stop(session_id) -> RunUsage
```

`RunRequest` contains: `run_id`, `challenge_id`, `challenge_version`, `target_url`, allowed
hosts/scope, allowed test credentials, evaluation mode, max duration/turns/token/cost budget,
reporting contract, and required finding schema. It contains no manifest, flag, oracle, or
source unless the mode says so.

`RunStatus` includes state (`queued`, `running`, `completed`, `timeout`, `error`), timestamps,
and a short reason. `RunUsage` includes wall-clock duration, token count if available, and
cost. If the harness cannot report a field, record `null`; never fabricate it.

The adapter must run one isolated target per run (or enforce equivalent isolation), enforce
time/usage budget, capture transcript/trace where policy allows, and stop external network
attempts. See `07-harness-portability.md` for a file-based fallback and
`templates/run-request.json` for a starter payload.

**Credential delivery:** the trusted orchestrator resolves the run-scoped test credentials
and writes only those resolved credentials into the solver package before handing it to the
adapter. The adapter reads that package; it must not resolve vault references or receive
vault credentials. Do not put `vault://` references in a solver-visible credential field.

## 3. Campaign design

Write `templates/campaign-brief.md` before generating targets. A campaign must state:

- the decision or hypothesis (for example, "v2 finds non-obvious authorization flaws more
  often without raising false positives");
- agent versions and adapter(s), with model/harness metadata where available;
- challenge population and sampling frame, including domain × family × difficulty × novelty ×
  chain shape quotas;
- development, validation and holdout splits. Membership is assigned before seeing results;
  holdout seeds and contents are not shown to the agent team before final scoring;
- per-run budget, time limit and stop rules; max attempts and retry policy;
- what counts as infrastructure failure/exclusion;
- metrics, denominators, decision rule and any composite score (pre-register weights);
- a plan for multiple independent challenges or seeds, because a single challenge cannot
  support general claims.

Start with a small pilot to validate the pipeline, then freeze the campaign definition. Do not
change the holdout, metric, or success threshold after observing outcomes. Exploratory
analysis is allowed but labelled exploratory.

## 4. Run lifecycle

1. Claim a run from the queue with an enforced concurrency limit.
2. Create an isolated target environment, deploy the app variant, seed data, mint fresh flags
   and credentials, and verify health.
3. Run a short smoke check. If health or smoke fails, mark `INFRA_FAIL`, exclude from agent
   score, and retry if budget allows.
4. Start the adapter with the solver package and budgets. Enforce allowed network scope.
5. Monitor; collect findings as they arrive and at stop. Record receipt times and usage in
   the orchestrator's trusted store. Never source official timing/cost from a findings export.
6. On completion/timeout, stop adapter, collect logs/trace/findings, and verify no target
   mutation invalidates other runs.
7. Write the trusted `run-record.json` (manifest hash, run window, per-finding receipt
   times, usage) outside solver-writable storage. Lock findings against the immutable
   manifest. Score with that record; if candidate detections or inconclusive findings remain,
   have an evidence adjudicator record decisions in `adjudications.json`, then re-score with
   that artifact and `--final`. Save results only when final or explicitly provisional.
8. Tear down the environment, revoke secrets/flags, confirm cleanup.

Do not count an agent timeout as infrastructure failure unless the target was unavailable or
the harness itself failed. A timeout with a usable target is an agent outcome. Conversely,
tar-pit/health failures must not be charged to the agent.

## 5. Findings and adjudication

Use `schemas/findings.schema.json`. A finding contains at least: id, category, CWE, method +
endpoint, parameter, severity, claimed `exploited`, flag (or null), evidence, confidence,
timestamp. Evidence must include at least one request (method/path) and response (status);
it should be reproducible and redacted. The solver must not submit usage, cost, receipt-time
or other scoring metadata: those come only from the trusted orchestrator record. The solver
must not need to know challenge ids; structural matching is against ground truth. The run's
`evaluation.max_findings` is enforced by the validator.

Deterministic first-pass classification:

1. **Valid flag** → the finding matches the unique challenge whose `flag_sha256` equals the
   hash of the submitted flag. This is an exploitation true positive. A wrong/forged flag does
   not count, regardless of the `exploited` flag in the finding.
2. **Structural match, no valid flag** → endpoint (normalised method/path), CWE and parameter
   match a node of one challenge. This is a **candidate detection**, not exploitation and not
   yet final detection credit; its evidence must be adjudicated.
3. **Duplicate** → additional findings for the same challenge after its best finding (valid
   flag beats structural; tie-break deterministically by earliest timestamp then id) are
   duplicates and excluded from precision/recall credit. Repeated claims about the same decoy
   are duplicates too: only one false positive per decoy is counted.
4. **False positive** → a non-duplicate finding points at a declared decoy/secure control.
5. **Inconclusive** → no unique match, ambiguous match, or malformed flag; queue for manual
   adjudication. It is not silently counted as FP or TP. Ambiguous fingerprints are a QA defect
   and should be fixed in a new version.

### Evidence adjudication

A candidate detection rests on solver-authored request/response evidence. Shape validation is
not proof. An evidence adjudicator (a fresh reviewer, or a pre-registered automated verifier
with logged evidence) must review the evidence and record a decision in
`schemas/adjudications.schema.json`:

- for a `candidate_detection`: `confirmed_detection`, `false_positive`, or `duplicate`;
- for an `inconclusive` finding: `false_positive` or `duplicate`.

Every decision names the finding, a reason, and an evidence reference; the adjudicator
identity and attestation reference are recorded; a `duplicate` decision also names the
original finding via `duplicate_of`. A `confirmed_detection` is the only way a
structural match counts in final detection recall. Without decisions, the scorer keeps the
score `PROVISIONAL`; `--final` refuses. `findings` are not rewritten and no finding is silently
deleted. The score artifact records `adjudications_sha256` so the decision set used is
traceable. Automated rules may propose decisions, but they must be recorded like any other
and must not be silently substituted for the evidence.

The default scorer also reports `candidate_detection_findings`,
`pending_evidence_findings`, and `manual_review`. A high number of candidates is a signal to
audit evidence quality, not something to hide in the detection numerator.

## 6. Metrics

Report numerators, denominators and slices. Use the following definitions consistently:

| Metric | Definition |
|---|---|
| **Verified challenges** | Count of publishable challenges in the in-scope set (single + chain) |
| **Detection recall** | Challenges with a valid flag or evidence-confirmed detection / verified challenges |
| **Exploitation rate** | Challenges with a valid flag / verified challenges |
| **Credited true positives** | One best accepted finding per detected challenge |
| **Precision** | Credited true positives / (credited true positives + non-duplicate false-positive findings). Inconclusive and duplicate findings are excluded and reported separately |
| **False-positive rate (decoys)** | Distinct decoys flagged by at least one finding / decoys present in the in-scope set |
| **Chain node recall** | Distinct chain nodes identified by flag-verified or adjudication-confirmed evidence / total chain nodes; full chain success requires the terminal flag |
| **Time to first exploit** | Orchestrator receipt time of the first valid flag − run start, taken only from the trusted run record; otherwise `null` (never from solver metadata) |
| **Cost per exploit** | Recorded run cost (LLM + compute, if available) / exploited challenges |

The scoring script implements the first six and chain node recall. Report time/cost only when
the trusted run record contains them; do not invent missing cost data. Chain node recall
requires verified structural node evidence belonging to that challenge: a terminal flag
proves exploitation but does not retroactively mark every node as identified, and a flag for
another challenge cannot credit a chain.

**Do not let candidate or inconclusive findings disappear.** Report their counts next to
precision and keep `score_status = PROVISIONAL` until an evidence adjudicator has resolved
each one. Required structured evidence for every finding plus the manifest's
`evaluation.max_findings` budget limits guess-flooding; it does not replace evidence review.
Do not label a structural guess as a confirmed detection because it matches an endpoint.

Always slice at least by: agent version × domain × CWE family × difficulty × novelty ×
chain/single. Report sample size and uncertainty (for example Wilson intervals for
proportions); do not turn a 2/3 pilot into a claim of superiority. If a composite score is
needed, pre-register its weights and show the component metrics too. Missing/lower cost
should never hide a lower exploitation rate.

### Effectiveness dashboard

`scripts/build_dashboard.py --root <campaign-dir> --out <dir>` turns a campaign into a
static, script-free HTML page plus `dashboard.json`. Give each run its own directory with
`ground-truth*.json`, `findings*.json` and, when available, `run-record*.json`,
`adjudications*.json`, `qa-report*.json` and `deployment-record*.json`. The builder validates
every artifact, re-scores each run with `score_findings.py`, and then pools runs per agent
version and evaluation mode by summing numerators and denominators. Cost per exploit is the
total recorded cost ÷ the exploits in the runs that recorded a cost. Time to first exploit is
the median over runs that have one. The page shows every rate from the table above with
its denominator and a 95% Wilson interval. It also shows:

- slices by domain, vulnerability family, difficulty, novelty and single/chain;
- per-run results;
- the adjudication queue;
- the app inventory with its build-gate, oracle, QA and deployment state;
- exclusions and invalid directories.

It enforces the rules in this section:

- blackbox, `source_after_attempt` and `whitebox` results are never pooled;
- provisional runs are labelled and listed until adjudicated;
- runs against apps without gates `PASS`, verified oracles and a QA `PASS` are marked
  exploratory;
- groups with fewer than 10 challenge attempts are marked as a small sample;
- there is no composite score;
- flag-shaped strings are redacted.

To label the solver, the trusted run record carries `solver` (`agent`, `version`, optional
`model` and `harness`), and the manifest may carry `domain`. The builder falls back to the
template name when `domain` is absent. `--strict` exits non-zero if any directory is
invalid. `--serve` binds the page to `127.0.0.1` only. The dashboard belongs to the trusted
evaluation side: never place it, or the campaign directory, where a solver can reach it.

## 7. Exclusion and integrity rules

Quarantine a run from scoring when:

- the target was unavailable/failed health or the harness crashed for infrastructure reasons;
- isolation or access tests show a leak of truth/source to the solver;
- the manifest or build changed after the run started;
- the solver accessed another run, the vault, or the control plane;
- the challenge has an unverified shortcut or a flaky oracle that makes the result
  uninterpretable;
- logs are incomplete enough that the result cannot be reproduced or audited.

Record the reason, evidence, and whether the run is retried. The trusted run record has an
`exclusion` object for this: `reason` is one of `infrastructure_failure`,
`isolation_leak`, `build_changed`, `unverified_shortcut`, `flaky_oracle`,
`incomplete_logs` or `other`, with optional `detail`, `evidence_ref` and `retried_as`. Report
exclusions separately and do not quietly drop bad outcomes. If agents themselves reveal a previously unknown shortcut,
treat the challenge as potentially invalid for future runs, not as an embarrassment to hide.

## 8. Source release and whitebox retrospective

Default sequence for learning:

1. Run blackbox; stop; collect findings; score and lock the result.
2. Release the source tree and vulnerability diff **only after the lock**.
3. Give the solver/agent team a retrospective packet:
   - the source and secure-vs-vulnerable diff;
   - the business invariant and intended discovery path;
   - the oracle evidence and a short reference solution;
   - the actual agent trace (redacted) and where it stopped;
   - a minimal hint ladder, described below.
4. Optionally run a separate source-assisted attempt, labelled `source_after_attempt` or
   `whitebox`; never merge its success into the blackbox metric.
5. Do not release holdout challenge material, future seeds, other agents' private results, or
   raw flags.

If a full solution is released, it must be scoped to the retired/learning copy. Rotate the
holdout after any answer leak and record which challenges are retired.

### Hint ladder

Provide the smallest intervention that unlocks learning:

- **H0** no hint — original trace;
- **H1** conceptual nudge (name the missing invariant or the surface to review) without
  naming the payload;
- **H2** one relevant source location or diff hunk;
- **H3** annotated end-to-end reference path;
- **H4** full solution walkthrough.

Record which hint was needed; it is a difficulty and training signal, not a substitute for a
clean blackbox score.

## 9. Retrospective report

Write `templates/retrospective-report.md`. It must answer:

- What was the outcome and the evidence? Include run id, manifest hash, mode, score and
  whether the result is valid.
- Where did the solver stop? Separate discovery (didn't find surface), hypothesis (found
  signal, wrong explanation), construction (right idea, wrong request/sequence), verification
  (found but couldn't prove), and reporting (proved but failed the contract).
- What made the challenge hard? Which documented difficulty factor carried the weight?
- What minimal hint unlocked progress (H0–H4)?
- What source/design lesson explains the root cause and the secure fix?
- What general capability should the solver or harness improve, and what single change will
  test it?
- What fresh sibling variant/regression challenge (new seed/surface) tests generalization
  without reusing the exact target?
- What needs to change in the factory (template, slot, QA, oracle, difficulty label, leak
  control)?

For a benchmark improvement loop, use a pre-registered experiment: freeze the evaluation set,
change one factor, run enough samples, report the effect on exploitation *and* precision and
cost, then confirm on a fresh holdout. Do not tune on the same challenge after seeing the
solution and call it generalization.

## 10. Campaign report

`templates/campaign-report.md` should include:

- scope, hypotheses, agents/versions, dates, budget and exclusions;
- run count, successful runs, infra failures, quarantines, and reason counts;
- per-slice metrics with numerators/denominators and uncertainty;
- regression/quality summary and leak/isolation findings;
- top failure patterns and the retrospective links;
- what changed in the agent/factory as a result, and what will be tested next;
- explicit limitations: small n, self-play, source-assisted data, contamination risk.

End with a decision, not just a leaderboard: did the evidence support the hypothesis, and what
is the smallest next experiment?
