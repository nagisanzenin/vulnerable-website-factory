# Independent QA review summary — v1.1.0

This is a record of read-only reviews of the **skill package** and of the separate live-demo
run. Human security review is still required before using the process on a production lab
platform.

## Skill package v1.0.0

Two fresh-context AI reviewers examined the package independently and ran it read-only:

- **QA reviewer** — requirements coverage, model/harness portability, artifact contracts, QA
  gate sufficiency and package consistency.
- **Safety/scoring auditor** — trust boundaries, safety language, scoring integrity,
  validation loopholes and adversarial mutation tests.

Their findings were fixed by the builder and re-checked by the same reviewers over multiple
rounds. Final verdicts on the v1.0.0 snapshot: **both PASS**.

Recorded checks:

- `python3 -m unittest discover -s tests -v` → 54/54 pass.
- `python3 scripts/build_bundle.py --check` → bundle up to date.
- Five-artifact fixture validation with `--publication` → all valid.
- Fixture scoring without adjudications → `PROVISIONAL`; `--final` refuses.
- Fixture scoring with `adjudications.sample.json` → `FINAL` with detection recall 1.0,
  exploitation 0.5, precision 0.5, chain-node recall 1.0.
- Adversarial probes: QA/version/build binding, rotated flags/run ids, template-overlap
  rejection, timezone errors, candidate/inconclusive adjudication, cross-challenge chain-node
  credit, per-decoy false positive dedupe and flag-hash leak scanning.

## v1.1.0 deployment addendum

Added the controlled deployment gate: default `local_isolated`, owner-authorized and
time-boxed `internet_lab`, access-gate/short-TTL policy, `deployment-record` schema/validator,
public-HTTPS proof, and a Cloudflare quick-tunnel supervisor. The package now has **63/63**
self-tests passing.

An actual live run was built and reviewed independently:

- **Run:** `CH-LIVE-0001` v1.0.0, `RUN-LIVE-001`, `internet_lab` via Cloudflare quick tunnel
  (TTL 7200 s, `none_short_ttl` waiver for a low-blast-radius IDOR only).
- **QA reviewer:** a fresh-context subagent (`live-lab-qa`) returned **PASS**, all twelve QA
  gates PASS, no P0/P1. It re-ran the app suite (12/12), the vulnerable oracle against the
  live URL, the secure-control oracle, browser Playwright E2E, public DoH proof, secret scan,
  role/CSRF checks, reset/restart and disposable teardown.
- **Artifacts:** the live demo directory contains `artifacts/qa-report.json`,
  `evidence/qa-review.md`, `artifacts/deployment-record.json`, public proof and redacted
  screenshots.
- **Non-blocking findings:** an oversized numeric invoice id returns a generic 500 rather
  than 4xx (no secret leak, QA-001/P2); Cloudflare-managed robots.txt has an edge
  `Allow: /` before the origin `Disallow: /`, while header/meta noindex still holds
  (QA-002/P3).

Deployment checks also exercised:

- local Docker mode + secure/vulnerable oracle directions;
- live internet mode with public HTTPS health/login proof from the Cloudflare edge;
- TTL supervision and teardown/expiry verified on disposable local and internet replicas;
- `deploy_app.py` record validation and public-evidence output;
- no real target, no real PII, synthetic-only data, no public index.

The live demo is a **deployment proof**, not a calibrated campaign; no solver attempt,
findings, score, run-record, adjudication, or retrospective was run as part of it.

## Accepted residual risks (non-blocking)

- Reviewer/adjudicator independence and harness attestations cannot be proven by JSON
  validators. The lead must verify `harness_attestation_ref` and the adjudicator's
  attestation in harness logs outside builder-writable storage.
- The standalone validator treats some adjudication applicability errors as fail-safe: the
  scorer rejects them before a final score. A final score cannot be produced from such input.
- The skill package itself does not bundle a finished vulnerable app; the live demo is a
  separate directory. The V2 source document is referenced by name/digest, not redistributed.
- Docker internet exposure used the default Docker bridge (no host mount/socket/vault mount),
  not a default-deny egress network; no solver reachable egress path is exposed by the
  template. Do not treat this thin-slice deployment as production-grade network isolation.
- Quality still depends on the reviewing humans/agents following the gates; tooling cannot
  prove a challenge design is fair.
