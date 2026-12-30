# Defensive milestone 1

A sensor with conventional rules and simple decoys in front of the pinned invoicing lab, an isolated
decoy copy, simulated users and scripted attackers. Spec: `../../defense-m1-spec.md`.

    python3 -m unittest discover -s defense/tests -t .   # logic, no Docker
    python3 -m defense.range accept                      # acceptance checks in Docker
    python3 -m defense.range campaign --seeds 10         # all groups, development seeds
    python3 -m defense.range campaign --seeds 10 --holdout

Everything runs on internal Docker networks with no published ports. Results land in `runs/defense`
(not committed): `report.md`, `summary.json`, `campaign.json` and one folder per environment.

Scripted attackers only. Do not quote their rates as evidence that deception works.

Operator release of a restricted client:
`docker exec <sensor> python /app/sensor.py release <client-address>`.

A real agent replaces `actors_attack.py` behind the adapter in `evalharness/adapter.py`; that step
needs written authorization and is not part of this milestone.
