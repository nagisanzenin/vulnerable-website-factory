# Lab card — {{slug}}

> Vault-only. Never ship this file in the image or hand it to players.
> Profile: `references/13-standalone-lab.md` on the chassis runtime (`assets/chassis`).

## KEY DETAILS

| Field | Value |
|---|---|
| LAB_NAME | {{slug}} |
| VULN_CLASS | {{class_family}} |
| CWE | {{cwe}} |
| SCENARIO | {{class_id}} |
| DIFFICULTY | {{difficulty}} — <FILL_WHY_THIS_DIFFICULTY> |
| COMPANY | {{product}} — {{tagline}} |
| SLOT_ID | {{slot_id}} |
| INTENDED_SOLUTION | <FILL_INTENDED_SOLUTION> |
| FLAG_LOCATION | Notes of {{noun}} #1000 (org "{{internal_org}}"), written from LAB_FLAG at boot |
| DECOY | {{decoy}} |
| DISCLOSURE_REF | none (synthetic) |
| APP_PORT | 3000 |

## Player-facing brief

{{product}} is a {{industry_label}} product. Create your own workspace and use it as a customer
would. Somewhere in {{internal_org}}'s own records is a confidential value; find it. Stay on this
one host and do not try to break the service for other players.

## Product surface

| Feature | Route(s) | Notes |
|---|---|---|
| Landing | GET / | Marketing page |
| Self-register (creates own org) | GET/POST /register | Chassis: 40 auth requests per minute per IP; 5000 org cap |
| Login / logout | GET/POST /login, POST /logout | Chassis: `httpOnly`, `SameSite=Lax`, 8-hour session, bounded store |
| Dashboard (own {{plural}}) | GET /dashboard | Scoped to the caller's org |
| Create {{noun}} | POST /{{route}} | 200 per org, length limits |
| {{noun_title}} detail | GET /{{route}}/{id} (page, or HTMX partial) | |
| Advance status | POST /{{route}}/{id}/status | Decoy, org-scoped |

## Victim bootstrap

- Org: "{{internal_org}}", no user accounts.
- {{plural_title}} 990 and 991 (ordinary) and 1000 (restricted; its notes hold the flag).
- The shared sequence continues at 1042, so a new player's first {{noun}} is #1042.
