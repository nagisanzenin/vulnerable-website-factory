# Chassis labs (fast path)

A chassis lab is a single-container lab on the pre-built `vwf-chassis` image
(`assets/chassis`). The runtime, dependencies, sign-up/sign-in, sessions, security headers,
error pages, design-kit themes, Dockerfile, runbook and the generic half of the oracle are
already done. `scripts/new_lab.py` generates the product. The builder's job is the part that
makes the lab worth having: **the vulnerability, its exploit, and the product's design**.

The orchestrator (`scripts/build_challenge.py`) uses this path for every non-expert cell. Expert
chains still use the enterprise base (`14-enterprise-profile.md`).

## What you are given

```
<lab>/
  Dockerfile, .dockerignore, .gitignore   # finished; do not edit
  src/app.js                              # brand, schema, seed, routes — edit freely
  src/views/*.ejs                         # landing, dashboard, record, record-panel — override or add
  src/slots/<slot>.secure.js              # the safe implementation (stub or working)
  public/styles.css                       # product-specific styles on top of the theme
  oracle/oracle.py                        # generic checks done; exploit() is yours
  docs/lab-card.md, docs/RUNBOOK.md, README.md
  artifacts/lab.json                      # class, industry, slot, route, reserved id
```

The seed puts the flag in one record of an internal organisation (id 1000, the
`reserved_id` in `artifacts/lab.json`). Players sign up into their own organisation. A
legitimate player must never see that record.

## The app contract (`src/app.js`)

`module.exports = { brand, cookieName, home, nav, registration, schema, seed, routes }`

- `brand`: `{ product, tagline, theme }`, where theme is one of `finance`, `commerce`, `health`, `saas`, `civic`.
- `schema`: SQL run once at boot. The chassis already provides `orgs(id, name, internal)` and
  `users(id, org_id, email, name, role, pw_hash, pw_salt)`.
- `seed({ db, flag, createOrg, createUser, hashPassword })`: runs once with the run's flag.
  The flag must end up only where the declared weakness can reach it.
- `routes(router, { db, slots, requireAuth, rateLimit, limits, money, notFound, createOrg, createUser })`:
  - `req.session.user` is `{ id, orgId, email, name, company, role }`.
  - `limits.MAX_ROWS_PER_ORG` bounds per-tenant growth.
  - `rateLimit({ windowMs, max })` returns per-IP middleware that answers 429 once the limit is exceeded.
- Lab views override chassis views with the same name. The shared partials are
  `partials/head` and `partials/foot`.
- Dependencies available via `require`: express, ejs, better-sqlite3, express-session, htmx.org and
  multer (multipart uploads). The image has no network access at build time, so add nothing else.
- The CSP header is
  `default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'`:
  no inline scripts or styles, and no external hosts. Put styles in `public/styles.css` and use
  HTMX attributes for interactivity.
- Runtime hardening & flag isolation:
  - `/chassis/lib/boot.sh` transfers `LAB_FLAG` to Node over file descriptor 3 and unsets it from
    the process environment before `exec`ing Node, so `/proc/self/environ` never exposes the flag
    even on file-read or command-injection labs.
  - `/lab/src` and `/lab/public` are owned by `root` and read-only to the `node` user at runtime,
    so the app cannot modify its own code or public static files.
  - Writable upload storage lives outside `/lab/src` and `/lab/public` at `/tmp/lab-uploads`
    (exposed to the app as `LAB_UPLOAD_DIR`). Store uploaded files there and serve them only as
    downloads (`Content-Disposition: attachment`), never execute them.
  - `V05` (SSRF), `V07` (command injection), and `V09` (unrestricted file upload) are `local_only`:
    keep them strictly local, target only internal mocks, never reach a real external host, and do
    not open a public tunnel without explicit override.

## Slots: where the weakness lives

- `src/slots/<slot>.secure.js` and `src/slots/<slot>.vulnerable.js` export the **same function
  signature**. The Docker build keeps one (`ARG LAB_VARIANT`) under the neutral name
  `<slot>.js`, and the app reaches it as `slots.<camelCase>` (`record-read` → `slots.recordRead`).
- Only the vulnerable variant may be unsafe. Everything else stays safe: parameterised
  queries, org scoping on every read and write, input validation, output encoding.
- No comment, name, or string in shipped files may hint at the weakness (`scripts/check_lab.py`
  flags tell-tale comments and package metadata containing words like "vulnerable", "exploit",
  "IDOR", "BOLA", "CTF", "victim", "backdoor", "intended solution", "the bug", or "insecure on
  purpose", as well as any flag literal anywhere).

## Design quality

The generated product is a clean, themed starting point. To make it believable:
- Rewrite the landing copy, the feature cards and the dashboard for the specific story.
- Add at least one more realistic page or panel that the weakness lives in or near. For example, a
  search box for SQL injection, a comment thread for XSS, a link-preview card for SSRF, or an
  export/download for path traversal.
- Keep it accessible: labels on inputs, real buttons, readable contrast.

## Done means

1. `python3 scripts/check_lab.py <lab>` passes. This needs the vulnerable variant, the lab card's
   `<FILL_...>` fields filled, and no hints or flag literals.
2. `python3 scripts/verify_lab.py <lab>` passes. It builds both variants. The oracle must recover the
   flag from the vulnerable build and get nothing from the secure build, and no log may
   contain the flag.

`exploit()` in `oracle/oracle.py` receives `(base_url, flag, expect, check)`. Use fresh
`Client(base_url)` players and `check(name, ok)` for each assertion:
- with `expect == "vulnerable"`, assert the flag is recovered;
- otherwise, assert the same requests recover nothing (use `leaks(flag, body)`).
