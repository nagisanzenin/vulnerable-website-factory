# Composed banking application: composition and runtime verification

## What composition does

`plan_app.py --access` then `compose_app.py` turn a specification into the Northgate banking
application: the sources in `assets/chassis/banking` plus the portal foundation in `assets/portal`.
`src/portal/access.json` is written from the specification's roles; every portal route names one
permission and is refused with 404 to a role that does not hold it. The output is the secure
application only: no challenge slot, vulnerable build or oracle.

The specification is one fixed shape. It needs all eleven Northgate modules, home `/overview`, theme
`finance`, an empty dataset, no workflow, `roles`, and one `large-transfer` approval whose approver is
the only role holding `transfers.decide`. Its identity supplies the product name; its palette, layout,
navigation and presentation folder are not used (navigation follows permissions). `administration`,
`authentication` and `audit` are validated but select nothing. The customer role is named `owner`. The
$10,000 threshold and the sample data are fixed.

`tests/fixtures/banking/northgate.response.json` is a planner response **written by hand**; no model
produced it.

## Runtime verification

Only on a dedicated execution host: it builds and runs application containers. The orchestrator's quality
gate (`orchestrator/orch/quality_gate.py`) builds the application with no network, starts it with no
network, proves the isolation and then runs `check_portal.py --ui` inside it. See
`orchestrator/docs/alpha/`.

## Isolation

| Container | Network | Limits |
|---|---|---|
| Application | `--network none`, nothing published | read-only root, no capabilities, 512 MB, 1 CPU, 128 processes |
| Tester (browser, oracle) | the application's own namespace, loopback only | read-only root, no capabilities, 1.5 GB, 2 CPUs, 512 processes |
| Image builds | `--network none` | none |

Before any gate, a probe inside that namespace tries the internet, the Docker gateway and the host's
addresses. Any answer, or any network route, stops the run. No container gets the Docker socket or a
host folder other than the work copy (read-only), the run's secrets (read-only) and its evidence folder.

## Known gaps in the gate

`check_portal.py` expects `officer@northgate.example` and `admin@northgate.example` and looks for
Northgate's internal markers, so it applies to this specification only, not to a renamed product or
other role names. It does not cover a third staff role.
