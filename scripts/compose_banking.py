#!/usr/bin/env python3
"""Composition of the banking application: the existing Northgate banking sources and the shared portal
foundation, with access declared by the specification. It writes the secure application only, with no
challenge slot, vulnerable variant or oracle. Anything a specification asks for that these sources
would not do is refused."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import access_spec
import chassis
import module_registry
import new_lab

SEED = 1
HOME = "/overview"
PAGE_SIZE = 10
# The statement read of the secure build, inline instead of behind a challenge slot.
STATEMENT_READ = "return db.prepare('SELECT * FROM statements WHERE id = ? AND org_id = ?').get(id, orgId);"


def application_modules(registry: dict) -> list[str]:
    return next(item for item in registry["applications"] if item["id"] == "northgate")["modules"]


def errors(spec: dict, registry: dict | None = None) -> list[str]:
    registry = registry or module_registry.load_registry(module_registry.DEFAULT_REGISTRY)
    wanted = application_modules(registry)
    selected = spec.get("modules") or []
    found = [f"invalid configuration: the banking application needs the {name} module"
             for name in wanted if name not in selected]
    found += [f"unsupported module: banking composition cannot be combined with {name}"
              for name in selected if name not in wanted]
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    identity = spec.get("identity") if isinstance(spec.get("identity"), dict) else {}
    if branding.get("theme") != "finance":
        found.append("invalid configuration: banking composition uses the finance theme")
    if identity.get("home") != HOME:
        found.append(f"invalid configuration: the banking home page is {HOME}")
    if spec.get("dataset"):
        found.append("unsupported: banking composition uses its own sample data, so dataset must be empty")
    if spec.get("workflow"):
        found.append("unsupported: banking composition has no configurable workflow")
    if spec.get("config") not in (None, {}, {"listing": {}}, {"listing": {"page_size": PAGE_SIZE}}):
        found.append(f"unsupported: the only banking setting is listing page_size {PAGE_SIZE}")
    for name in ("roles", "approvals"):
        if name not in spec:
            found.append(f"invalid configuration: the banking application needs {name}")
    invalid = access_spec.validate(spec)
    if invalid or "roles" not in spec or "approvals" not in spec:
        return found + invalid
    return found + _access_errors(spec)


def _access_errors(spec: dict) -> list[str]:
    found: list[str] = []
    rules = access_spec.CATALOGUE["banking"]
    customer = access_spec.CATALOGUE["customer_role"]
    for role in spec["roles"]:
        name, permissions = role["name"], role["permissions"]
        if role["kind"] == "staff" and not permissions:
            found.append(f"invalid configuration: staff role {name} needs at least one permission")
        for held, needed in rules["requires"].items():
            if held in permissions and needed not in permissions:
                found.append(f"invalid configuration: role {name}: {held} needs {needed}")
        account = role.get("account_name", role["label"])
        if not isinstance(account, str) or not account.strip():
            found.append(f"invalid configuration: role {name} account_name must be text")
    approvals = spec["approvals"]
    unknown = [item["id"] for item in approvals if item["id"] not in rules["approvals"]]
    found += [f"unsupported approval: {name}" for name in unknown]
    if unknown or len(approvals) != 1:
        return found + ["invalid configuration: declare the large-transfer approval once"]
    approval = approvals[0]
    deciders = [role["name"] for role in spec["roles"] if "transfers.decide" in role["permissions"]]
    if approval["requester"] != customer:
        found.append(f"invalid configuration: the large-transfer requester must be {customer}")
    if approval["approver"] not in deciders:
        found.append(f"invalid configuration: approver {approval['approver']} must hold transfers.decide")
    if any(name != approval["approver"] for name in deciders):
        found.append("invalid configuration: only the approver may hold transfers.decide")
    return found


def portal_access(spec: dict) -> dict:
    """The declarations in the form the portal reads them (src/portal/access.json)."""
    product = spec["identity"]["product"]
    domain = _slug(product)
    staff = [role for role in spec["roles"] if role["kind"] == "staff"]
    return {
        "organisation": f"{product} Operations",
        "roles": [{key: role[key] for key in ("name", "label", "kind", "permissions")} for role in spec["roles"]],
        "staffAccounts": [{"email": f"{role['name']}@{domain}.example",
                           "name": role.get("account_name", role["label"]), "role": role["name"]} for role in staff],
    }


def _slug(product: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", product.lower()).strip("-") or "bank"


def write(spec: dict, out: Path, dockerfile) -> Path:
    """Write a validated specification's application into the empty or absent folder `out`."""
    product = spec["identity"]["product"]
    # Nothing that depends on where the artifact is written goes into its sources.
    ctx = new_lab.context("V04", "banking", "easy", _slug(product), "", product)
    new_lab.banking_context(ctx, "northgate", product)
    ctx["statement_read"] = STATEMENT_READ
    for top in ("src", "public"):
        for source in sorted((new_lab.BANKING / top).rglob("*")):
            if source.is_file():
                dest = out / top / source.relative_to(new_lab.BANKING / top)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(new_lab.render(source.read_text(encoding="utf-8"), ctx), encoding="utf-8")
    new_lab._apply_portal(out, {**ctx, "seed": str(SEED)})
    (out / "src" / "slots").mkdir(exist_ok=True)
    (out / "src" / "portal" / "access.json").write_text(json.dumps(portal_access(spec), indent=2) + "\n", encoding="utf-8")
    image = chassis.image_tag()
    (out / "Dockerfile").write_text(dockerfile(image), encoding="utf-8")
    shutil.copy2(new_lab.SCAFFOLD / ".dockerignore", out / ".dockerignore")
    (out / "artifacts").mkdir(exist_ok=True)
    record = {
        "generation": "composed", "family": "banking", "variant": "northgate", "product": product, "home": HOME,
        "modules": spec["modules"], "seed": SEED, "chassis_image": image, "source_sha256": new_lab.source_hash(out),
        "fidelity": {"home": HOME, "pages": [item["href"] for item in spec["navigation"]]},
        "access": {name: spec[name] for name in access_spec.declared(spec)},
    }
    (out / "artifacts" / "app-spec.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return out
