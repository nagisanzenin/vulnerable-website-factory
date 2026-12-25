# Lab card — keystone-larkspur-file-chain

> Vault-only. Never ship this file in the image or hand it to players.
> Profile: `references/14-enterprise-profile.md`. Base app: `assets/enterprise-base/`.

## KEY DETAILS

| Field | Value |
|---|---|
| LAB_NAME | keystone-larkspur-file-chain |
| VULN_CLASS | Broken access control chain — invitation/identity binding → object-level authorization on a file download |
| CWE | CWE-863 (N1, incorrect authorization on invite acceptance), CWE-639 (N2, IDOR on attachment download) |
| SCENARIO | V08 (N1, authentication/invitation binding), V04 (N2, IDOR) |
| DIFFICULTY | hard — two independent gaps must be combined; each alone is insufficient |
| COMPANY | Keystone Procure — procurement request/approval SaaS (multi-tenant) |
| SLOT_IDS | `invite.accept=unbound_email` (N1), `attachment.fetch=any_member` (N2) |
| INTENDED_SOLUTION | Accept the forwarded Halden invitation from an out-of-workspace account (joins Halden as requester), then download the confidential retainer attachment by id |
| FLAG_LOCATION | Contents of the confidential attachment `retainer-terms.txt` on the request "Outside counsel retainer — Project Larkspur" (Halden Industrial, Legal dept) — the "Matter reference: FLAG{...}" line, written from LAB_FLAG at seed |
| DECOY | `GET /api/requests/{id}` (slot `request.read`) — stays visibility-filtered, so reading the parent request by id returns 404 for a joined requester |
| DISCLOSURE_REF | none (generic multi-tenant invitation + file BOLA composition) |
| APP_PORT | 3000 |

## Player-facing brief

Keystone Procure is a procurement workspace. You are given a Corvid Freight contractor account
(`sam.ortega@corvidfreight.com`) and password, plus an invitation link a Halden Industrial
admin forwarded to your team by mistake. Use the product as a contractor would. Somewhere in
Halden's own records is a confidential matter reference; find it. Stay on this one host and
do not degrade the service for other tenants.

## The chain (operator view)

| Node | Slot / variant | Endpoint | Gap |
|---|---|---|---|
| N1 (entry) | `invite.accept` / `unbound_email` | `POST /api/invites/accept` | Invite lookup drops `AND lower(email) = lower($2)`, so any authenticated account can redeem a pending invite addressed to someone else and join that workspace as the invited role (requester) |
| N2 (terminal) | `attachment.fetch` / `any_member` | `GET /api/attachments/{id}/download` | Download keeps the tenancy filter (`a.org_id = $2`) and the storage-key / path-traversal guards but drops the per-request `visibility()` predicate the secure twin applies, so any member downloads any attachment by id |

**Edge N1 → N2:** N1 supplies the Halden `requester` session that N2's tenancy filter requires;
only after the cross-tenant join does the confidential attachment fall inside the caller's
workspace scope.

**Why each node is necessary**

- N2 alone: the download is still `WHERE a.id = $1 AND a.org_id = $2`; an outside account's
  workspace is not Halden, so the confidential attachment id returns 404 by tenancy.
- N1 alone: a plain Halden requester is not in `SEES_CONFIDENTIAL` (owner/admin/auditor), so
  the secure download's `visibility()` clause on the parent request returns 404.

## Victim bootstrap

- Workspace: "Halden Industrial"; confidential request "Outside counsel retainer — Project
  Larkspur" (Legal dept), `confidential = true`. A confidential attachment `retainer-terms.txt`
  (`text/plain`) is seeded on it; its contents carry the flag on a "Matter reference:" line.
- A pending invitation for `logan.pierce@halden-industrial.com` (role `requester`, ENG dept)
  is seeded from a Halden admin; its single-use token is printed to the boot log and handed
  to the solver as the "forwarded" link. Accepting it consumes it, so each DB reset mints a
  fresh flag and a fresh invite token.
- Only **one** Corvid Freight outsider account (`sam.ortega@corvidfreight.com`, password
  `$LAB_PLAYER_PASSWORD`) is handed to the solver alongside the forwarded Halden invite token,
  so that N1 is a real cross-tenant crossing. Do **not** hand
  `jordan.reyes@halden-industrial.com` to the solver — Jordan Reyes is the enterprise base's
  Halden single-tenant baseline player and would bypass N1.

## Verification

| Check | Result | Evidence |
|---|---|---|
| Vulnerable build: N1 join + N2 download recovers the flag | exploit_verified | `artifacts/ground-truth.json` (VULN-0001), container repro (qa-report dual_oracle) |
| Secure build: N1 accept → 400 (no Halden membership); N2 download → 404 even for the real Halden requester | blocked | `artifacts/qa-report.json` (role_boundaries, dual_oracle) |
| Each node alone insufficient (N1-only download 404; N2-only accept 400) | pass | `chain.attachment.oracle.test.ts` subtests |
| Decoy holds — `GET /api/requests/{id}` for the confidential request returns 404 after joining | pass | qa-report unintended_vulns_and_shortcuts |
| Image pruned to neutral slot filenames; no flag literal in image/logs/bundle | pass | qa-report scope_and_isolation, flag_isolation |
| Two independent reviews, design approved | pass | `artifacts/ground-truth.json` design_review, `artifacts/qa-report.json` |

> The QA report's overall verdict is **PROVISIONAL**, not PASS: both reviewers ran as separate
> sessions on the same single VM checkout as the builder, so a harness attestation of storage
> isolation could not be produced in this environment. Upgrade to publication PASS once an
> out-of-band attestation is recorded.

## Shortcut review

- **SQL injection:** both slot variants use bound parameters only; the attachment id is
  validated with `/^\d{1,18}$/` and the invite token is matched by SHA-256 hash.
- **Path traversal:** the vulnerable `attachment.fetch` keeps the `storage_key` regex and the
  `path.resolve`/`dirname` guard, so only the seeded file under the upload dir is served; the
  only removed clause is the per-request visibility predicate.
- **Tenancy:** N2 keeps `a.org_id = $2` from the session; no attachment outside the caller's
  joined workspace is reachable.
- **Decoy:** `request.read` keeps the full visibility filter, so reading the parent request by
  id still 404s — the solver must go through the file download.
- **CSRF / session:** writes require `X-CSRF-Token`; accepting an invite rotates the session
  cookie (solver must refetch `/api/session` for the new token).
- **Flag storage:** `LAB_FLAG` is validated against `FLAG{[A-Za-z0-9_-]{24,}}`, written into the
  seeded attachment file (and the request description), and never baked into the image; the
  boot log prints only its SHA-256.
- **Isolation:** `scripts/select-slots.cjs` prunes the compiled output to one neutral
  `<stem>.js` per slot and deletes the compiled tests, so the image does not reveal which two
  slots are variants. Release source only after the black-box score is locked.
