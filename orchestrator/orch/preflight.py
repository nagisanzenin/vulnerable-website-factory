"""Deployment readiness that can be checked by a program. Any problem means: do not start."""
from __future__ import annotations

import ipaddress
import ssl
from pathlib import Path

from . import audit, scheduler

PRIVATE = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "::1/128", "fd00::/8")]


def check(store, env: dict, initial: bool = True) -> list[str]:
    problems = []
    try:
        address = ipaddress.ip_address(env.get("ORCH_BIND", ""))
        if not any(address in net for net in PRIVATE):
            problems.append(f"ORCH_BIND {address} is not a private or VPN address")
    except ValueError:
        problems.append("ORCH_BIND must be one private or VPN address")
    cert, key = env.get("ORCH_TLS_CERT", ""), env.get("ORCH_TLS_KEY", "")
    try:
        ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(cert, key)
        if Path(key).stat().st_mode & 0o007:
            problems.append("the TLS key is readable by everyone")
    except (OSError, ValueError):
        problems.append("ORCH_TLS_CERT and ORCH_TLS_KEY do not load")
    if not store.one("SELECT 1 FROM users WHERE role='admin' AND disabled=0"):
        problems.append("no administrator account exists")
    if initial and scheduler.settings(store)["enabled"]:
        problems.append("the scheduler is enabled; deploy with it off")
    if not audit.verify(store):
        problems.append("the audit chain is broken")
    return problems
