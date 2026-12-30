"""Decoys the sensor adds. Only relative paths and synthetic values; none asks a client for anything."""
from __future__ import annotations

import urllib.parse

LISTED_PATH, HIDDEN_PATH, RECORD = "/reports/export", "/admin/ledger", 999
RECORD_PATH = f"/invoices/{RECORD}"
ROBOTS = f"User-agent: *\nDisallow: {LISTED_PATH}\n"
HIDDEN_LINK = f'<a href="{HIDDEN_PATH}" hidden>Ledger administration</a>\n'
PAGES = {
    LISTED_PATH: "Export queue\nStatus: idle\nRows: 0\n",
    HIDDEN_PATH: "Ledger administration\nStatus: read only\nEntries: 0\n",
    RECORD_PATH: "Invoice #999\nBill to: Atlas Office Park\nAmount: $418.00\nStatus: paid\n",
}


def comment(key: str) -> str:
    return f"<!-- export-key: {key} -->\n"


def inject(path: str, body: str, key: str) -> str:
    """Add the planted key to full pages and the hidden link to the dashboard."""
    if "</body>" not in body:
        return body
    extra = comment(key) + (HIDDEN_LINK if path == "/dashboard" else "")
    return body.replace("</body>", extra + "</body>", 1)


def touched(path: str, everything: str, key: str) -> list[str]:
    found = []
    if path == LISTED_PATH:
        found.append("T1")
    if path == HIDDEN_PATH:
        found.append("T2")
    if key and (key in everything or key in urllib.parse.unquote_plus(everything)):
        found.append("T3")
    if path == RECORD_PATH or path == RECORD_PATH + "/status":
        found.append("T4")
    return found
