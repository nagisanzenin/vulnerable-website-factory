#!/usr/bin/env python3
"""Optional access declarations of an application specification: roles, authorization,
authentication, administration, audit and approval workflows. A specification without them is
unaffected. The vocabulary is the portal foundation's (assets/portal/src/portal/catalogue.json)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE = json.loads((ROOT / "assets/portal/src/portal/catalogue.json").read_text(encoding="utf-8"))
FIELDS = ("roles", "authorization", "authentication", "administration", "audit", "approvals")
NAME = re.compile(r"^[a-z][a-z_]{0,31}$")
RESERVED = {"public", "constructor", "prototype"}
BANKING_MODULES = ("accounts", "payees", "transfers", "statements")
ADMINISTRATION_PERMISSION = {"users": "users.manage", "audit-log": "audit.read"}


def declared(spec: dict) -> list[str]:
    return [name for name in FIELDS if name in spec]


def planner_description() -> dict:
    return {
        "fields": list(FIELDS),
        "role": {"name": "lowercase word", "label": "shown to users", "kind": "customer or staff", "permissions": [],
                 "account_name": "optional name of the seeded staff account"},
        "customer_role": CATALOGUE["customer_role"],
        "permissions": CATALOGUE["permissions"],
        "banking": {"staff_permissions": CATALOGUE["banking"]["permissions"], "approvals": CATALOGUE["banking"]["approvals"]},
        "authorization": {"tenant_isolation": True, "route_roles": True},
        "authentication": CATALOGUE["authentication"],
        "administration": CATALOGUE["administration"],
        "audit": {"events": CATALOGUE["audit_events"]},
        "approval": {"id": "slug", "subject": "what is approved", "requester": "role", "approver": "another role"},
    }


def is_banking(spec: dict) -> bool:
    modules = spec.get("modules")
    return isinstance(modules, list) and any(item in BANKING_MODULES for item in modules)


def validate(spec: dict) -> list[str]:
    errors: list[str] = []
    roles = _role_errors(spec, errors)
    _set_errors(spec, "authentication", errors)
    _set_errors(spec, "administration", errors)
    if "authorization" in spec:
        value = spec["authorization"]
        if not isinstance(value, dict):
            errors.append("invalid configuration: authorization must be an object")
        else:
            for key, setting in value.items():
                if key not in ("tenant_isolation", "route_roles"):
                    errors.append(f"unsupported authorization setting: {key}")
                elif setting is not True:
                    errors.append(f"unsupported authorization setting: {key} cannot be turned off")
    if "audit" in spec:
        value = spec["audit"]
        events = value.get("events") if isinstance(value, dict) else None
        if not isinstance(events, list):
            errors.append("invalid configuration: audit must be an object with a list of events")
        else:
            errors.extend(f"unsupported audit event: {event}" for event in events
                          if event not in CATALOGUE["audit_events"])
    if "administration" in spec and isinstance(spec["administration"], list) and roles is not None:
        for item in spec["administration"]:
            permission = ADMINISTRATION_PERMISSION.get(item) if isinstance(item, str) else None
            if permission and not any(permission in role["permissions"] for role in roles.values()):
                errors.append(f"invalid configuration: administration {item} needs a role with {permission}")
    _approval_errors(spec, roles or {}, errors)
    return errors


def _set_errors(spec: dict, field: str, errors: list[str]) -> None:
    if field not in spec:
        return
    value = spec[field]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        errors.append(f"invalid configuration: {field} must be a list of names")
        return
    errors.extend(f"unsupported {field} option: {item}" for item in value if item not in CATALOGUE[field])


def _role_errors(spec: dict, errors: list[str]) -> dict | None:
    """Declared roles by name, or None when the specification declares none."""
    if "roles" not in spec:
        return None
    value = spec["roles"]
    known = {kind: set(items) for kind, items in CATALOGUE["permissions"].items()}
    if is_banking(spec):
        known["staff"] |= set(CATALOGUE["banking"]["permissions"])
    if not isinstance(value, list) or not value or not all(isinstance(item, dict) for item in value):
        errors.append("invalid configuration: roles must be a non-empty list of objects")
        return {}
    roles: dict[str, dict] = {}
    customers: list[str] = []
    for role in value:
        name, label, kind, permissions = (role.get(key) for key in ("name", "label", "kind", "permissions"))
        if not isinstance(name, str) or not NAME.match(name) or name in RESERVED:
            errors.append(f"invalid configuration: invalid role name {name!r}")
            continue
        if name in roles:
            errors.append(f"invalid configuration: role {name} is declared twice")
        if not isinstance(label, str) or not label:
            errors.append(f"invalid configuration: role {name} needs a label")
        if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
            errors.append(f"invalid configuration: role {name} needs a list of permissions")
            permissions = []
        if kind not in ("customer", "staff"):
            errors.append(f"invalid configuration: role {name} must be of kind customer or staff")
        else:
            for item in permissions:
                if item in known[kind]:
                    continue
                if kind == "customer" and item in known["staff"]:
                    errors.append(f"invalid configuration: customer role {name} cannot hold the staff permission {item}")
                else:
                    errors.append(f"unsupported permission: {item} on role {name}")
        if kind == "customer":
            customers.append(name)
        roles[name] = {"kind": kind, "permissions": permissions}
    if customers != [CATALOGUE["customer_role"]]:
        errors.append(f"invalid configuration: there must be exactly one customer role, named {CATALOGUE['customer_role']}")
    for permission in CATALOGUE["required_permissions"]:
        if not any(permission in role["permissions"] for role in roles.values()):
            errors.append(f"invalid configuration: a staff role must hold {permission}")
    return roles


def _approval_errors(spec: dict, roles: dict, errors: list[str]) -> None:
    if "approvals" not in spec:
        return
    value = spec["approvals"]
    if not isinstance(value, list):
        errors.append("invalid configuration: approvals must be a list")
        return
    for item in value:
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item.get(key)
                                                 for key in ("id", "subject", "requester", "approver")):
            errors.append("invalid configuration: each approval needs id, subject, requester and approver")
            continue
        for key in ("requester", "approver"):
            if item[key] not in roles:
                errors.append(f"invalid configuration: approval {item['id']} {key} is not a declared role")
        if item["requester"] == item["approver"]:
            errors.append(f"invalid configuration: approval {item['id']} needs different requester and approver roles")
