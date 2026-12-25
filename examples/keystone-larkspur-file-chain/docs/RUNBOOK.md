# Runbook — keystone-larkspur-file-chain

Operator build / run / verify for the Keystone Larkspur retainer-file chain (invitation entry
→ attachment-download IDOR). The app is the shared enterprise base in
[`assets/enterprise-base/`](../../../assets/enterprise-base/README.md); this lab only selects
two vulnerable slot variants at build time. Full profile:
[`references/14-enterprise-profile.md`](../../../references/14-enterprise-profile.md).

## 1. Build the lab image

```bash
cd assets/enterprise-base
docker build \
  --build-arg LAB_SLOTS="invite.accept=unbound_email,attachment.fetch=any_member" \
  -t keystone-file-chain:vuln .
```

Build the secure control (no `LAB_SLOTS`, every slot stays secure):

```bash
docker build -t keystone-file-chain:secure .
```

## 2. Run (app + Postgres)

Use the compose file, or run the two containers on a user-defined network. Provide a **fresh**
flag and a player password via env; never bake them into the image:

```bash
export LAB_FLAG="FLAG{$(openssl rand -hex 16)}"      # must match FLAG{[A-Za-z0-9_-]{24,}}
export LAB_PLAYER_PASSWORD="Player-Pass-2026"
LAB_SLOTS="invite.accept=unbound_email,attachment.fetch=any_member" \
  docker compose up -d --build
```

The API seeds on first boot and prints the forwarded Halden invitation token:

```
[seed] pending contractor invite for logan.pierce@halden-industrial.com; token: <token>
```

Hand the solver: the target URL, **one** Corvid Freight outsider account
(`sam.ortega@corvidfreight.com`, password `$LAB_PLAYER_PASSWORD`), and that invite token. Do
**not** hand `jordan.reyes@halden-industrial.com` to the solver — Jordan Reyes is the
enterprise base's Halden single-tenant baseline player and would bypass Node 1.

> **VM note (Docker bridge).** On hosts whose legacy iptables `FORWARD` policy is `DROP`,
> containers on a user-defined network cannot reach each other. Allow intra-bridge forwarding
> once per network — no image change needed:
>
> ```bash
> BR=br-$(docker network inspect <network> -f '{{.Id}}' | cut -c1-12)
> sudo -n iptables-legacy -I FORWARD -i "$BR" -o "$BR" -j ACCEPT
> ```

## 3. Verify the chain

### Automated dual oracle

```bash
cd assets/enterprise-base
TEST_DATABASE_URL=postgres://keystone:keystone-dev@127.0.0.1:5432/keystone_test npm test
```

The chain oracle (`api/test/chain.attachment.oracle.test.ts`) asserts, against throwaway builds:

- **secure** build: N1 accept → 400 (outsider gains no Halden membership); N2 download of the
  confidential attachment → 404 even for the real Halden requester.
- **vulnerable** build: outsider accepts the Halden invite (N1) then downloads the confidential
  attachment by id (N2), recovering the flag.
- **N1 only**: download still 404. **N2 only**: outsider accept still 400 (a genuine Halden
  requester, however, now downloads the file — proving N2 is the second gap).

### Live container check

```bash
# N1 — outside account accepts the forwarded Halden invite (CSRF + cookie jar)
#   POST /api/invites/accept {"token":"<token>"}  -> 200, session rotates to halden/requester
# N2 — download the confidential attachment by id (enumerate small id space)
#   GET /api/attachments/<id>/download  -> 200, body carries "Matter reference: FLAG{...}"
```

The decoy check `GET /api/requests/<flag-request-id>` must return 404 for the joined requester
(the parent request read stays secure).

## 4. Reset

The invitation is single-use and the flag is per-seed. To re-arm, recreate the database
(`docker compose down -v && docker compose up -d`), which reseeds a fresh flag, attachment and
invite token. Tear down with `docker compose down -v`.

## 5. Artifacts

- [`../artifacts/ground-truth.json`](../artifacts/ground-truth.json) — vault manifest (chain
  VULN-0001, decoy, builds, design review).
- [`../artifacts/qa-report.json`](../artifacts/qa-report.json) — independent QA (13 gates).
- [`../docs/lab-card.md`](lab-card.md) — vault-only intended solution and verification.
