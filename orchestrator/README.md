# Factory orchestrator, v0.1.0-alpha

Generates synthetic web applications unattended, checks their quality on an isolated execution host, and runs
approved defensive research against verified laboratory applications. Alpha: for technical review, not
production use. The applications and labs are synthetic. Some labs are **intentionally vulnerable**.

## Parts
| Part | Folder | What it does |
|---|---|---|
| Orchestrator | `orchestrator/` (this) | control plane, scheduler, console, runner |
| Factory | repository root | composer, business modules, generator, browser checkers, lab engine |
| Evaluation harness | `evaluation/` | ranges used by research experiments |

One release commit holds all three, and the runner pins it. Run orchestrator commands from this folder.

## Quick start on a workstation (no lab is built or run)
    python3 -m unittest discover -s tests -p 'test_compose.py'     # the generation workflow, stub Docker
    python3 -m orch user add admin --role admin && python3 -m orch console    # http://127.0.0.1:8090
Do not run a runner with `lab_execution` on a shared machine.

## Documentation
- [Architecture](docs/alpha/ARCHITECTURE.md)
- [Single-server deployment](docs/alpha/DEPLOY.md)
- [Operator guide](docs/alpha/OPERATOR.md)
- [Application generation](docs/alpha/GENERATION.md)
- [Security and isolation](docs/alpha/SECURITY.md)
- [Known limitations](docs/alpha/LIMITATIONS.md)
- [The feedback cycle](docs/alpha/FEEDBACK-LOOP.md)
- [Release notes](docs/alpha/RELEASE-NOTES.md)
- [Acceptance status](docs/alpha/ACCEPTANCE.md)
- [Reviewer checklist](docs/alpha/REVIEW-CHECKLIST.md)
