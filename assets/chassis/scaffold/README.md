# {{product}} — {{slug}}

> Author / vault material. This README, `docs/`, `oracle/` and `artifacts/` are excluded from
> the image by `.dockerignore` and are never given to players.

A {{class_id}} {{class_family}} lab ({{cwe}}, {{difficulty}}) on the chassis runtime: a
{{industry_label}} product, {{product}}, with exactly one declared weakness in slot
`{{slot_id}}` (`src/slots/{{slot_file}}.*.js`).

| File | Purpose |
|---|---|
| `src/app.js` | The product: brand, schema, seed (flag placement) and routes |
| `src/views/` | Pages; the chassis supplies sign-in, sign-up, error pages and the layout |
| `src/slots/{{slot_file}}.{secure,vulnerable}.js` | The slot's two variants; the image keeps only one |
| `oracle/oracle.py` | Dual oracle plus unintended-path probes (stdlib only) |
| `docs/lab-card.md` | KEY DETAILS (vault) |
| `docs/RUNBOOK.md` | Operator Install & Run |
| `artifacts/lab.json` | Generator metadata (class, industry, difficulty, slot, chassis version) |

## Verify it

```bash
python3 scripts/check_lab.py "{{lab_path}}"     # static gate
python3 scripts/verify_lab.py "{{lab_path}}"    # builds both variants, runs the dual oracle
```
