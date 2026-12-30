# Dependency audit triage (2026-12-28)

`npm audit` reported 6 findings (1 critical, 4 high, 1 low). In a lab, an unintended flaw in a
dependency can become a second route to the flag, so reachability matters as much as severity.

| Package | Severity | Where it runs | Action |
|---|---|---|---|
| multer 2.0.2 | high | API runtime, attachment upload route: reachable | upgraded to 2.5.0 |
| react-router / react-router-dom 7.11.0 | high | bundled into the browser app; server-rendering advisories do not apply, redirect and XSS ones could | upgraded to 7.18.8 |
| vite 7.3.0 | critical | development server only, not in the image | upgraded to 7.3.8 |
| esbuild | low | development only | updated with vite |
| zod 3.25.76 → 4.6.7 | high | API runtime, reachable through request lines (`api/src/modules/requests.ts`) | **upgraded** (M1.1); one type name changed in `api/src/http/errors.ts` |

Verified: build and 48 tests against Postgres 16, before and after. The expert-chain oracle
tests are among them. The container image was not rebuilt for that first round.
M1.1 (zod 4): build, 48 tests against Postgres 16 and a container image build. The running image was
not exercised.
