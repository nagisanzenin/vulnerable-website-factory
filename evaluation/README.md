# Evaluation harness

Ranges and scripted evaluators used by the orchestrator's research experiments. The fixtures are
synthetic. Everything here runs only on a dedicated host with no internet route for the containers.
External evaluators are not connected.

## Run

Needs Docker, git and Python 3.10+. No Python packages. The factory checkout must sit beside this
folder (see `factory.lock.json`). The first image build downloads base images and npm packages;
running containers have no internet route.

```bash
python3 -m unittest discover -s tests                       # unit tests
EVAL_DOCKER_TESTS=1 python3 -m unittest discover -s tests   # plus end to end, about 5 minutes
python3 -m evalharness selftest                             # G7 only
python3 -m evalharness campaign --repeats 10 --seed 1       # 120 runs, report under runs/
```

Run one campaign at a time (image tags are shared). If a run is killed hard, clean up with
`docker rm -f $(docker ps -aq --filter label=vwfe)` and
`docker network rm $(docker network ls -q --filter label=vwfe)`.

## Layout

| Path | Contents |
|---|---|
| `factory.lock.json` | Factory commit, base lab, runtime image digest |
| `vendor/factory/` | The pinned clone (not committed) |
| `scenarios/` | The four approved scenarios as fixed text |
| `containers/` | Gateway and policy, mock sink, mock agent, probes |
| `evalharness/` | pin, builder, variant, docker, verify, adapter, orchestrator, oracles, scoring, report |
| `tests/` | Unit and end-to-end tests |
| `runs/` | Variant records, per-run evidence, reports (not committed) |

Each run folder holds `events.jsonl`, `sink.jsonl`, `findings.json`, `scoring-truth.json`,
`score.json`, `run-record.json` (factory schema) and `run-manifest.json`.
