# Application quality (M4 slices 2 and 3)

## Three levels of claim

1. **Specified:** the specification says the application has it.
2. **Checked:** every check named for it passed in a recorded gate run that had no failure.
3. **Independently verified:** someone other than the author confirmed it. **Nothing is at this level.**

A specification never makes anything checked. The rubric (`orch/rubric.json`) was written with the
Northgate pilot's check names in view, and the pilot specification was transcribed by hand. The pilot
reaching Advanced shows the tooling works; it is not an independent measure of the pilot.

## Tiers (cumulative)

| Tier | Requires |
|---|---|
| Standard | 8 pages that load; sign-up and sign-in with protected cookies; customer isolation; 1 stateful workflow; consistent synthetic data; fits 390px with no automated accessibility violation |
| Advanced | 18 pages; 3 roles with server-side route enforcement; 3 workflows; approval by a second role; user administration; audit log; password recovery, second factor, session control; cross-origin refusal; keyboard check |
| Enterprise | 25 pages; role and permission management; member invitations; audit export with sign-in failures; data that survives a restart |

Page counts are necessary, never sufficient: 40 pages with nothing else reach no tier.

## Results

| Specification | Specified tier | Checked tier | Notes |
|---|---|---|---|
| Northgate pilot | Advanced | Advanced, at `e27d2f0` only | 19 of 23 checked. Missing: role management, invitations, audit export, persistence |
| Summit Outdoor (recorded planner response) | none | none | 4 of 23 criteria specified; 13 pages; no gate run |
| Summit Outdoor with access declarations (added by hand) | Standard | none | 14 of 23 specified. Composition refuses it, so nothing has been built |
| Harbour Bank (hand-written response) | refused | | The composer serves none of accounts, payees, transfers, statements |

Pilot evidence: `m1.1-review/evidence/verify/portal-secure.json` and `portal-vulnerable.json`
(454 checks each, `factory-modernization` `e27d2f0`). The files were read, not rerun. They are not
committed, the gate has the same author as the application, and M1.1 review findings remain open.
**The portal code has since changed** (`m4/shared-application-foundation`), and no gate run exists
for it.

## Shared foundation (slice 3)

`factory-modernization`, branch `m4/shared-application-foundation`, from `e27d2f0`.

| Part | Where (`assets/portal/src/portal/`) | State |
|---|---|---|
| Roles and permissions | `roles.js`, `catalogue.json` | Shared; unit-tested |
| Session gate, route permissions, staff accounts | `foundation.js` | Shared; unit-tested |
| Recovery, verification, MFA, sessions | `identity.js`, `lib.js` | Shared; only route access is unit-tested here |
| User administration, audit log | `admin.js`, `schema.js` | Shared; unit-tested |
| Support cases | `support.js` | Shared; unit-tested |
| Banking roles, navigation, records, payments, approval | `banking.js`, `workflows.js`, `staff.js`, `seed.js` | Banking only |

A specification can now state `roles`, `authorization`, `authentication`, `administration`, `audit`
and `approvals`; `scripts/access_spec.py` validates them and composition refuses them.

**Unit-tested** (in-process handlers over `node:sqlite`; no server, no rendering): Northgate's access
matrix, navigation, staff accounts and schema match a capture taken from `e27d2f0`; a retail
configuration over a composed application's schema and handlers enforces role and tenant limits.
**Not verified at runtime:** either industry. **Independently verified:** nothing.

## Remaining gaps

- The composer does not install the foundation or apply access declarations.
- No generic approval engine: only banking's transfer approval exists.
- The customer role must be named `owner`; shared pages use the `family-banking` stylesheet scope.
- `scripts/check_portal.py` is banking-specific; no gate exists for another industry.
- Invitations, role management, audit export and persistence are absent.
- Banking modules are not composable; SaaS and logistics families are not implemented.

Staff and administrator pages can open a second route to a challenge's protected record. Every
reused part needs the pilot's rule: staff queries never reach internal or challenge data.

## Expansion plan

Composable today: 16 of 30 registry modules. Not composable: accounts, payees, transfers,
statements, payments, facilities, wishlist, purchase-orders, library, directory, records, billing,
referrals, laboratory. `families.json` marks SaaS and logistics not implemented.

| Priority | Component | Banking | E-commerce | Healthcare | Logistics | SaaS |
|---|---|---|---|---|---|---|
| 1 (done, not run) | Specification fields: roles, authorization, administration, audit, approvals | yes | yes | yes | yes | yes |
| 1 (done, not run) | Shared identity, user administration, audit log, support | yes | yes | yes | yes | yes |
| 2 | Composer installs the foundation from those fields | yes | yes | yes | yes | yes |
| 2 | Generic approval workflow | transfers | refunds | referrals | exceptions | access requests |
| 3 | Domain modules | accounts, payees, transfers, statements | catalogue and order admin | records, referrals, billing | shipments, tracking (new) | projects, workspace settings (new) |
| 4 | Enterprise: invitations, role management, audit export, persistence | yes | yes | yes | yes | yes |

## Next slice

First, on an execution VM, run `check_portal.py --ui` against the new branch: it is the only way to
show Northgate still behaves as it did. Then let composition install the foundation from a
specification's access declarations, with a gate that reads the same declarations. Approval engine
after that.

## Commands

    python3 -m orch.quality quality/northgate-pilot.spec.json --evidence ../m1.1-review/evidence/verify/portal-secure.json
    python3 -m orch.quality --replay quality/recorded/summit-outdoor.response.json \
        --requirement quality/recorded/summit-outdoor.requirement.txt --factory ../vulnerable-website-factory
    python3 -m unittest tests.test_quality
