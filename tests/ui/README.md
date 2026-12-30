# Test-only UI dependencies

Used by `scripts/check_portal.py`. None of them is a production dependency or enters a lab image.

| Package | Version | Purpose | Licence |
|---|---|---|---|
| axe-core | 4.14.1 | accessibility rules run inside the test browser | MPL-2.0 |
| Pillow | 13.0.0 | pixel comparison of screenshots | MIT-CMU |
| playwright (already used by `check_fidelity.py`) | 1.66.1 | drives the test browser | Apache-2.0 |

Install: `npm ci --prefix tests/ui` and `python -m pip install -r requirements-test.txt`.
axe-core is used unmodified from `node_modules`; it is not copied into the repository.
