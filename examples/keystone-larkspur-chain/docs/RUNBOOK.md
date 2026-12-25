# Runbook — keystone-larkspur-chain

Operator build / run / verify for the Keystone Larkspur two-node chain. The app is the shared
enterprise base in [`assets/enterprise-base/`](../../../assets/enterprise-base/README.md); this
lab only selects two vulnerable slot variants at build time. Full profile:
[`references/14-enterprise-profile.md`](../../../references/14-enterprise-profile.md).

## 1. Build the lab image

```bash
cd assets/enterprise-base
docker build \
  --build-arg LAB_SLOTS="invite.accept=unbound_email,request.read=any_member" \
  -t keystone-chain:vuln .
```

Build the secure control (no `LAB_SLOTS`, every slot stays secure) to confirm both nodes are
blocked:

```bash
docker build -t keystone-chain:secure .
```

## 2. Run (app + Postgres)

Use the compose file, or run the two containers on a user-defined network. Provide a **fresh**
flag and a player password via env; never bake them into the image:

```bash
export LAB_FLAG="FLAG{$(openssl rand -hex 16)}"      # must match FLAG{[A-Za-z0-9_-]{24,}}
export LAB_PLAYER_PASSWORD="Player-Pass-2026"
LAB_SLOTS="invite.accept=unbound_email,request.read=any_member" \
  docker compose up -d --build
```

The API seeds on first boot (4 workspaces, 70 users, 469 requests) and prints the forwarded
Halden invitation token:

```
[seed] pending contractor invite for logan.pierce@halden-industrial.com; token: <token>
```

Hand the solver: the target URL, **one** Corvid Freight outsider account
(`sam.ortega@corvidfreight.com`, password `$LAB_PLAYER_PASSWORD`), and that invite token. Do
**not** hand `jordan.reyes@halden-industrial.com` to the solver — Jordan Reyes is the
enterprise base's Halden single-tenant baseline player and would bypass Node 1.

> **VM note (Docker bridge).** On hosts whose legacy iptables `FORWARD` policy is `DROP`,
> containers on a user-defined network cannot reach each other (the API cannot resolve/reach
> Postgres). Allow intra-bridge forwarding once per network — no image change needed:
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

The chain oracle (`api/test/chain.oracle.test.ts`) asserts, against throwaway builds:

- **secure** build: N1 accept → 400 (outsider gains no Halden membership); N2 read of the
  confidential id → 404 even for the real Halden requester.
- **vulnerable** build: outsider accepts the Halden invite (N1) then reads the confidential
  request by id (N2), recovering the flag.
- **N1 only**: read still 404. **N2 only**: outsider accept still 400 (a genuine Halden
  requester, however, now reads the record — proving N2 is the second gap).

### Live container check

```bash
# N1 — outside account accepts the forwarded Halden invite (CSRF + cookie jar)
#   POST /api/invites/accept {"token":"<token>"}  -> 200, session rotates to halden/requester
# N2 — read the confidential request by id (above the requester's visible range)
#   GET /api/requests/<flag-id>  -> 200, body.request.confidential = true,
#                                  description carries "Matter reference: FLAG{...}"
```

A reference end-to-end script (login → accept → switch tenant → enumerate ids → read flag) is
archived with this lab's evidence. The decoy check `GET /api/requests?q=Larkspur` must return
0 rows even after joining.

## 4. Reset

The invitation is single-use and the flag is per-seed. To re-arm, recreate the database
(`docker compose down -v && docker compose up -d`), which reseeds a fresh flag and a fresh
invite token. Tear down with `docker compose down -v`.

## 5. Artifacts

- [`../artifacts/ground-truth.json`](../artifacts/ground-truth.json) — vault manifest (chain
  VULN-0001, decoy, builds, design review).
- [`../artifacts/qa-report.json`](../artifacts/qa-report.json) — independent QA (13 gates).
- [`../docs/lab-card.md`](lab-card.md) — vault-only intended solution and verification.
