# Screenshot baseline

`northgate/` holds every screen of the reference standard-tier application (V04, easy, seed 7,
secure build) at 1280 and 390 pixels wide. All data in them is synthetic.

    python scripts/check_reference_portal.py                     # compare, 2% pixel tolerance
    python scripts/check_reference_portal.py --update-baseline   # after an intended visual change

Times and addresses are masked. Text rendering depends on the machine's fonts and browser build
(made with playwright 1.66.1 headless Chromium on Debian-like Linux); regenerate rather than raise
the tolerance on another platform, and review the image diff before committing.
The comparison checks the application, not an agent-built challenge, so it is not part of the
per-challenge gate.
