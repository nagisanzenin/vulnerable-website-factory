# Dashboard demo — synthetic campaign

This is **sample data** for `scripts/build_dashboard.py`. No agent was run, and none of the
apps exists. `generate_demo.py` derives three app manifests from the Northstar fixture
(banking, healthcare and e-commerce) and writes a campaign from a fixed seed:

- two versions of a fictional agent, `redteam-agent` 1.4.0 and 1.5.0, each attacking every app
  twice in blackbox mode;
- one `source_after_attempt` run, which the dashboard reports separately from blackbox;
- one run with an unreviewed structural finding, which stays `PROVISIONAL` and appears in the
  adjudication queue;
- one run excluded for an infrastructure failure, which is listed under exclusions and not
  counted.

None of the apps has a QA report, so the dashboard marks every run as exploratory. Flags are
dummy `FLAG{demo_…}` values, and image digests and evidence paths are placeholders.

From the skill directory:

```bash
python3 examples/dashboard-demo/generate_demo.py        # rewrite campaign/ (output is identical)
python3 scripts/build_dashboard.py --root examples/dashboard-demo/campaign --out /tmp/dashboard
```

Then open `/tmp/dashboard/index.html`. Use `--root examples` to also include the Northstar
fixture and the Ledgerly lab in the app inventory.

Each run directory follows the layout the dashboard expects for a real campaign:

```text
campaign/<agent>-<version>/<run-id>-<app>/
  ground-truth.json      manifest of the app build the run attacked
  findings.json          the solver's findings export
  run-record.json        trusted orchestrator record, with solver and optional exclusion
  adjudications.json     evidence decisions, when a finding needed one
```
