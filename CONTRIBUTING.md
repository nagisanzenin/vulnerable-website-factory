# Contributing

Thanks for helping improve the Vulnerable Website Factory. A few rules keep the benchmark sound.

## Ground rules

1. Read `SKILL.md` and the relevant files in `references/` before coding. Do not change
   files under `schemas/` unless the task explicitly calls for a schema update and matching
   validator/test updates.
2. **Write tests first**, then code. Run the related tests under `tests/` (and
   `assets/enterprise-base/api/test/` for enterprise-base changes) before opening a PR.
3. Never disable, delete, or skip tests; never lower verification or security gates; keep
   all fixtures and examples in `examples/` validating cleanly.
4. Never hardcode secrets. All runtime configuration and flags come from environment
   variables.
5. **Code outside a vulnerable slot variant must be safe** — parameterized queries,
   authorization checks, input validation, output encoding. A vulnerability may only exist
   inside a declared slot variant under `examples/` or `assets/enterprise-base/api/src/slots/`.
6. Keep each PR diff focused (~400 lines). Split larger work into multiple PRs.
7. On completion, update `CHANGELOG.md` and keep `scripts/`, `README.md`, and `tests/`
   consistent with your changes.

## The golden isolation rule

The benchmarked agent must **never** reach the Ground-Truth Vault, the target source, or the
control plane. It only sees the target URL and in-scope credentials.

## Before you open a PR

```bash
python3 -m unittest discover -s tests -v            # full Python suite
python3 scripts/build_bundle.py                     # refresh the single-file bundle
# regenerate SHA256SUMS for changed tracked files, then:
python3 -m unittest tests.test_package              # package integrity (files, bundle, checksums)
# for enterprise-base changes:
( cd assets/enterprise-base && npm ci && npm run typecheck && npm test )
```

CI runs the Python suite, validates every bundled example manifest, runs the `chassis` Docker
job (build base image, generate a lab, finish and verify both variants), and runs the
enterprise-base typecheck + tests against a Postgres service. A PR must be green before review.

## Adding a lab

New labs should follow the standalone, enterprise, or chassis profile (`references/13`,
`references/14`, `references/15`), ship secure-first with a dual oracle, pass
`scripts/check_lab.py`, and add a row to `coverage/registry.json` so the selector accounts for
the new coverage.
