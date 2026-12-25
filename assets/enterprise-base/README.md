# Keystone Procure — enterprise base

A multi-tenant procurement and approvals platform (React SPA + TypeScript API + Postgres)
used as the starting point for enterprise-grade labs. It ships with every slot set to its
secure twin. The full authoring guide is
[`references/14-enterprise-profile.md`](../../references/14-enterprise-profile.md).

```bash
npm ci
npm run build                     # API to dist/api, SPA to dist/web
TEST_DATABASE_URL=postgres://user:pass@127.0.0.1:5432/disposable npm test

LAB_FLAG='FLAG{replace_with_24_or_more_chars}' LAB_PLAYER_PASSWORD='choose-one' \
  docker compose up -d --build    # http://127.0.0.1:8080
```

Player accounts (see `api/src/seed/challenge.ts`):
- `jordan.reyes@halden-industrial.com` — Halden Industrial baseline requester
- `sam.ortega@corvidfreight.com` — cross-tenant outsider (Corvid Freight) for chain labs

For front-end work, run the API (`npm run dev:api` with `DATABASE_URL` and `APP_PORT=3400`)
and `API_PORT=3400 npm run dev:web` for the Vite dev server with an `/api` proxy.
