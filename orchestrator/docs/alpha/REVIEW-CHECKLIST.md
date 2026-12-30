# Reviewer checklist

- [ ] Read `ARCHITECTURE.md`, `SECURITY.md`, `LIMITATIONS.md` and `ACCEPTANCE.md`.
- [ ] Decide on the either-indicator planted-account rule (`evaluation/defense/m2/README.md`).
- [ ] `test_compose.py` passes on your machine (stub Docker, nothing runs).
- [ ] `orch/blueprint.py`, `orch/runner.py` (`compose`), `orch/runnerapi.py`, `orch/quality_gate.py`.
- [ ] Factory: `scripts/generate_app.py`, `scripts/check_generated.py`.
- [ ] On a dedicated VM: one banking and one generic application reach "Quality verified" or are
      quarantined with a reason you can act on.
- [ ] Mock and composed records are distinguishable in the console.
- [ ] The console is reachable only through the port forward.
- [ ] One existing research or lab verification flow still works.
- [ ] No secrets, client details or server details in what you received.
