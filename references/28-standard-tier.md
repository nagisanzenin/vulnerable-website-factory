# Standard tier (Northgate pilot)

`new_lab.py --tier standard` adds accounts, staff and administrator workflows to the Northgate
banking lab. The default (`classic`) output is unchanged. The tier lives in `assets/portal`, outside
the chassis, so the shared runtime image is the same for both.

## What it adds

- Customer: email confirmation, password recovery, password change, authenticator sign-in with
  recovery codes, session list, payee verification, support cases.
- Operations officer: approval queue, customers, payment freeze, support replies.
- Administrator: suspend and reactivate, reset two-step sign-in, change a staff role, audit log.

## Shared foundation and banking

`assets/portal/src/portal` is one foundation plus one industry. `foundation.js`, `roles.js`,
`identity.js`, `support.js`, `admin.js`, `lib.js` and `schema.js` are shared. `banking.js` (with
`workflows.js`, `staff.js`, `seed.js`) supplies Northgate's navigation, tables and business
routes, with roles and staff accounts in `access.json`; `index.js` joins the two. Each route names one permission; roles hold permissions.
`foundation.configured({organisation, roles, staff})` gives another industry the shared pages with no
business logic of its own.

Limits of a configuration: the customer role is named `owner` (chassis registration creates it);
shared pages reuse the stylesheet scope `family-banking`; the composer installs the foundation for the
banking application only (`29-composed-banking-verification.md`) and refuses access declarations
otherwise. Only unit tests have exercised a
non-banking configuration (`tests/test_foundation.py`); no lab of it has been built or served.

## Access declarations in a specification

Optional: `roles`, `authorization`, `authentication`, `administration`, `audit`, `approvals`.
`scripts/access_spec.py` validates them against `catalogue.json`. No approval engine exists outside
banking's transfer approval.

## Rules that protect ground truth

- Staff can open portal routes only; application and challenge routes answer 404 for them.
- Staff queries select customer organisations only, and no staff page reads statements.
- Every portal route declares a permission, resolved to roles at start. Portal forms carry a request token.
- The portal never touches `src/slots`. The build agent is told which routes are reserved.

## Operating it

`run-lab.sh` picks a new staff password at each start and prints it for the operator
(`officer@northgate.example`, `admin@northgate.example`). Without it the staff passwords are random
and unknown. Mail is simulated: `/mail` shows messages for the browser that registered.

## Verifying

    python3 scripts/verify_lab.py <lab>                      # dual oracle, as for any lab
    python3 scripts/check_fidelity.py --url ... --lab <lab>  # existing banking gate
    python scripts/check_portal.py <url> <out> --flag-file f --staff-file staff.env --ui

`build_challenge.py --tier standard` generates this tier, and its gate runs `check_portal.py --ui`
on both builds after the other gates; evidence is kept under `artifacts/evidence/portal/<variant>`, with functional,
accessibility and visual results listed separately; a missing browser or axe-core fails it. Stage times
go to `timing.json`. `check_reference_portal.py` compares the reference application with the
committed screenshots. See `tests/ui/README.md` for the test-only dependencies.

## Forms and cross-site requests

The shared runtime (`vwf-chassis:2`) refuses any state-changing request that a browser marks as coming
from another origin (`Sec-Fetch-Site`, else `Origin`, including `null`), on every route including
`/register`, `/login` and `/logout`. Portal forms also carry a request token; other forms rely on the
header check and the `SameSite=Lax` cookie. Requests with neither header are not from a browser and
are accepted. An old browser that omits `Origin` on a cross-site POST is not covered.

## Sign-in and sessions

Staff always need an authenticator code; `run-lab.sh` prints the key with the password at each start.
Customers may turn it on. Only the current 30-second code is accepted, once. A new session follows the
second factor; turning two-step sign-in on or off ends other sessions; ending a session needs the
password. Authenticator keys are encrypted in memory and recovery codes are stored with scrypt.

## Test fixtures and supported challenges

A supported challenge is built by an agent and passes every gate. `tests/fixtures/northgate_v04`
installs a hand-written flaw so the gates can be exercised without one; such a lab carries
`artifacts/TEST_FIXTURE`, is reported as a fixture and cannot be registered. No agent-built
standard-tier challenge has been verified yet.

## Deterministic clock: not implemented

Generation is deterministic for a seed. Runtime is not: SQLite `CURRENT_TIMESTAMP` in the
application schema, `Date.now()` for sessions, rate limits, token expiry and authenticator codes,
and random session and record tokens. A lab clock would need an offset honoured by both SQLite
defaults and JavaScript in the shared runtime, which changes the chassis image; authenticator codes
would then need the test browser on the same clock. Screenshots mask times instead. Recommended
with the next chassis version, if evaluations turn out to need replayable timestamps.

## Limits

- State lives as long as the container. A restart is a reset.
- Large-transfer rules apply from $10,000; smaller payments to unverified payees still work, so the
  existing flows are unchanged.
- No lab clock: new records carry the current time.
- Sign-in failures are handled by the chassis and are not in the sign-in history or audit log.
- A verify or recovery link and the mailbox are simulations, not a model of real mail security.
