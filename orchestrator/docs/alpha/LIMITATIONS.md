# Known limitations

- **Generic applications are not yet proven at run time.** Every blueprint shape passes the factory's static
  validation and composes. Only the banking application has passed the browser gate on real hardware. Some
  generic shapes may be quarantined on first run.
- **Variety is finite**: 353 configurations. Banking has one. Healthcare records, billing, referrals,
  laboratory work, wishlists and purchase orders are not composable and are not substituted with mocks.
- Product names and data come from small built-in lists.
- Screenshots are kept but not compared.
- Evidence and generated folders grow on the execution host and are not pruned.
- The control plane tracks the newest 500 runner artifacts. Older applications show `unconfirmed`.
- One runner, one job at a time.
- Open from earlier milestones: the M1.1 acceptance findings and an independent security review.
- The evaluation harness uses scripted evaluators only. No result here describes an AI agent, and single-seed
  comparisons are not statistical evidence.
- Self-improvement is fixed rules that pick the next experiment. No code, detector or application is rewritten.
- Build the chassis and tester images from a checkout made under umask 022. The chassis image copies files with
  the modes the checkout has, so a private umask would likely make them unreadable to the application's user
  (read from the Dockerfile, not tested).
- Redaction and leak checks match a flag in plain form, not encodings of it. Anyone with Docker access on the
  execution host can read a container's environment.
- Portal mail is simulated in the application: on a shared computer, the browser that created an account can
  request and open its reset link for 8 hours.
- Anyone who has an account's password can keep relocking its second factor. A password reset ends this.
- The range tools mock an evaluator and legitimate users; added latency on real hosts has not been measured.
- A single-server install does not give the runner its own machine; `runner-check` reports it.
