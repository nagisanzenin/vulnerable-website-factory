#!/usr/bin/env python3
"""Plan an application specification from a business requirement.

The planner selects existing modules. It does not compose a lab. The factory
calls it only when composed mode is selected explicitly.

  scripts/plan_app.py --requirement-file brief.txt --out runs/planned/example
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import access_spec  # noqa: E402
import build_challenge  # noqa: E402
import compose_app  # noqa: E402
import factory_setup  # noqa: E402

PRESENTATION_VIEWS = ROOT / "assets" / "compose" / "presentation" / "views"
FAMILY_VIEWS = ROOT / "assets" / "compose" / "presentation" / "families"
REFERENCE_MEDIA = {
    "ecommerce": ROOT / "assets" / "chassis" / "ecommerce" / "public",
    "healthcare": ROOT / "assets" / "chassis" / "healthcare" / "public",
    "banking": ROOT / "assets" / "chassis" / "banking" / "public",
}
PLACEHOLDER_PRESENTATION = "assets/applications/reed-workshop"
LAYOUT_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
COMPOSABLE = set(compose_app.MODULE_ROUTES) | {"listing", "chart", "pricing"}
THEME_PALETTES = {
    "civic": {"page": "#f4f1ea", "ink": "#1c2421", "bar": "#1f3d38", "accent": "#1f4d45", "mark": "#c4a574"},
    "commerce": {"page": "#f7f4ef", "ink": "#1d2430", "bar": "#243044", "accent": "#9a4a24", "mark": "#e0b15a"},
    "finance": {"page": "#eef2f4", "ink": "#17202a", "bar": "#1b3144", "accent": "#a25f19", "mark": "#d7a15a"},
    "health": {"page": "#f3f7f6", "ink": "#1c2b28", "bar": "#1f4f4a", "accent": "#2f6f68", "mark": "#d5e4df"},
    "saas": {"page": "#f7f5f2", "ink": "#2a2724", "bar": "#ffffff", "accent": "#3d342c", "mark": "#efe8df"},
}
BANKING_WITH_ACCESS = (
    "Banking composes only as one application: auth, listing, chart, settings, activity, notifications, reports, "
    "accounts, payees, transfers and statements, with home /overview, theme finance, an empty dataset, no workflow, "
    "roles, and one large-transfer approval."
)
LIMITATIONS = (
    "Membership billing, subscription renewal and card payments are not composed modules.",
    "Bank transfers, payees and statements are not served by the composed runtime.",
    "Healthcare records, referrals, laboratory work and facility booking are not composed routes.",
    "Wishlist, purchase orders and the member library are not composed routes.",
    "Catalog units and reservable windows stay separate records.",
    "The planner selects existing modules. It does not write application source.",
)


def planner_context(registry: dict, access: bool = False) -> dict:
    composable = []
    unavailable = []
    for module in registry.get("modules", []):
        if not isinstance(module, dict) or not isinstance(module.get("id"), str):
            continue
        entry = {
            "id": module["id"],
            "requires": list(module.get("requires") or []),
            "config": module.get("config") or {},
            "routes": [
                {"method": method, "path": path}
                for method, path in compose_app.MODULE_ROUTES.get(module["id"], ())
            ],
        }
        # Banking composes only with access declarations, so it is offered only when they are asked for.
        if module["id"] in COMPOSABLE and (access or module["id"] not in access_spec.BANKING_MODULES):
            composable.append(entry)
        else:
            unavailable.append({"id": module["id"], "requires": list(module.get("requires") or [])})
    return {
        "composable_modules": composable,
        "unavailable_modules": unavailable,
        "themes": sorted(compose_app.THEMES),
        "lifecycle_machines": sorted(compose_app.LIFECYCLE_MACHINES),
        "inventory_mode": "product",
        "pricing_modes": ["variant", "tier"],
        "limitations": [BANKING_WITH_ACCESS if access and item.startswith("Bank transfers") else item
                        for item in LIMITATIONS],
        "access": access_spec.planner_description(),
        "output": {
            "planned": "status planned, spec object with purpose, identity, branding, modules, config, routes, navigation, dataset, dataset_requirements and acceptance",
            "unsupported": "status unsupported, limitations list, spec null",
        },
    }


PAGE_LABELS = {
    "/dashboard": "Home",
    "/catalog": "Catalog",
    "/inventory": "Stock",
    "/cart": "Cart",
    "/orders": "Orders",
    "/reservations": "Reservations",
    "/jobs": "Jobs",
    "/rentals": "Rentals",
    "/documents": "Documents",
    "/activity": "Activity",
    "/notifications": "Inbox",
    "/reports": "Reports",
    "/settings": "Account",
}


def expand_spec(spec: dict) -> dict:
    """Fill mechanical specification fields from the modules the planner selected."""
    completed = dict(spec)
    chosen = [module for module in completed.get("modules") or [] if isinstance(module, str)]
    modules = _with_dependencies(chosen)
    completed["modules"] = modules
    workflow = dict(completed.get("workflow") if isinstance(completed.get("workflow"), dict) else {})
    machine_value = workflow.get("lifecycle_machine")
    if machine_value and machine_value not in compose_app.LIFECYCLE_MACHINES:
        workflow.pop("lifecycle_machine", None)
    completed["workflow"] = workflow
    machine = workflow.get("lifecycle_machine") or "job"
    expose_lifecycle = workflow.get("lifecycle_machine") in compose_app.LIFECYCLE_MACHINES
    routes = []
    for route in completed.get("routes") or []:
        if not isinstance(route, dict):
            continue
        owner = route.get("owner")
        method = route.get("method")
        path = route.get("path")
        if owner not in modules or (method, path) not in compose_app.MODULE_ROUTES.get(str(owner), ()):
            continue
        routes.append(route)
    claimed = {(route.get("method"), route.get("path")) for route in routes}
    for module_id in modules:
        if module_id == "lifecycle" and not expose_lifecycle:
            continue
        for method, path in _module_routes(module_id, machine, modules, expose_lifecycle):
            if (method, path) not in claimed:
                routes.append({"method": method, "path": path, "owner": module_id})
                claimed.add((method, path))
    completed["routes"] = routes
    listed = {
        route.get("path")
        for route in completed.get("routes") or []
        if isinstance(route, dict) and route.get("method") == "GET"
    }
    navigation = [
        item for item in completed.get("navigation") or []
        if isinstance(item, dict) and item.get("href") in listed
    ]
    present = {item.get("href") for item in navigation}
    for path, label in PAGE_LABELS.items():
        if path in listed and path not in present:
            navigation.append({"href": path, "label": label})
    completed["navigation"] = navigation
    requirements = []
    if "catalog" in modules:
        requirements.extend(["categories", "products"])
    if "scheduling" in modules:
        requirements.extend(["resources", "slots"])
    if "documents" in modules and "/documents" in listed:
        requirements.append("documents")
    if not isinstance(completed.get("dataset_requirements"), list) or not completed.get("dataset_requirements"):
        completed["dataset_requirements"] = requirements
    config = completed.get("config") if isinstance(completed.get("config"), dict) else {}
    completed["config"] = _declared_config(config, modules)
    identity = completed.get("identity") if isinstance(completed.get("identity"), dict) else {}
    if identity and not identity.get("home"):
        identity = dict(identity)
        identity["home"] = "/dashboard"
        completed["identity"] = identity
    return completed


def _declared_config(config: dict, modules: list[str]) -> dict:
    registry = {
        module["id"]: module
        for module in compose_app.load_registry().get("modules", [])
        if isinstance(module, dict) and isinstance(module.get("id"), str)
    }
    cleaned = {}
    for module_id, values in config.items():
        if module_id not in modules or not isinstance(values, dict):
            continue
        declared = (registry.get(module_id) or {}).get("config") or {}
        kept = {key: value for key, value in values.items() if key in declared}
        if kept:
            cleaned[module_id] = kept
    return cleaned


def _with_dependencies(modules: list[str]) -> list[str]:
    registry = {
        module["id"]: module
        for module in compose_app.load_registry().get("modules", [])
        if isinstance(module, dict) and isinstance(module.get("id"), str)
    }
    ordered: list[str] = []

    def add(module_id: str) -> None:
        if module_id in ordered:
            return
        if module_id not in COMPOSABLE:
            ordered.append(module_id)
            return
        for needed in (registry.get(module_id) or {}).get("requires") or []:
            add(str(needed))
        if module_id not in ordered:
            ordered.append(module_id)

    for module_id in modules:
        add(module_id)
    return ordered


def _module_routes(
    module_id: str,
    machine: str,
    modules: list[str],
    expose_lifecycle: bool = True,
) -> list[tuple[str, str]]:
    chosen: list[tuple[str, str]] = []
    for method, path in compose_app.MODULE_ROUTES.get(module_id, ()):
        if module_id == "lifecycle":
            if machine == "rental" and not path.startswith("/rentals"):
                continue
            if machine != "rental" and not path.startswith("/jobs"):
                continue
        if module_id == "documents" and path in {"/jobs/:id/sheet", "/rentals/:id/agreement"}:
            if not expose_lifecycle or "lifecycle" not in modules:
                continue
            if machine == "rental" and path.startswith("/jobs"):
                continue
            if machine != "rental" and path.startswith("/rentals"):
                continue
        chosen.append((method, path))
    return chosen


def unsupported_errors(requirement: str, banking: bool = False) -> list[str]:
    text = requirement.lower()
    phrases = (
        "monthly fee",
        "subscription renewal",
        "renews each subscription",
        "renew the subscription",
        "stores a card",
        "card payment",
        "bank transfer",
        "healthcare record",
    )
    if banking:  # transfers are a composed banking feature
        phrases = tuple(item for item in phrases if item != "bank transfer")
    found = [phrase for phrase in phrases if phrase in text and not _phrase_excluded(text, phrase)]
    if not found:
        return []
    return ["unsupported functionality: " + ", ".join(found)]


def _phrase_excluded(text: str, phrase: str) -> bool:
    for match in re.finditer(r"\bno ([^.\n]+)", text):
        if phrase in match.group(1):
            return True
    return False


def requirement_errors(requirement: str, spec: dict) -> list[str]:
    text = requirement.lower()
    modules = set(spec.get("modules") or [])
    routes = {
        route.get("path")
        for route in spec.get("routes") or []
        if isinstance(route, dict)
    }
    workflow = spec.get("workflow") if isinstance(spec.get("workflow"), dict) else {}
    machine = workflow.get("lifecycle_machine") or "job"
    config = spec.get("config") if isinstance(spec.get("config"), dict) else {}
    excluded = _excluded_terms(text)
    errors: list[str] = []
    exclusions = (
        ("catalog", "catalog", "the catalog"),
        ("cart", "cart", "the cart"),
        ("checkout", "checkout", "checkout"),
        ("orders", "orders", "orders"),
        ("reservations", "scheduling", "reservations"),
    )
    for term, module_id, label in exclusions:
        if term in excluded and module_id in modules:
            errors.append(f"invalid configuration: the requirement excludes {label}")
    if "rental" in excluded and (machine == "rental" or any(str(path).startswith("/rentals") for path in routes)):
        errors.append("invalid configuration: the requirement excludes the rental workflow")
    if "reservations" not in excluded and _asks(text, ("reserve", "reservation", "room booking")):
        if "scheduling" not in modules:
            errors.append("invalid configuration: the requirement needs reservations")
    if _asks(text, ("papers", "document", "documents")) and "documents" not in modules:
        errors.append("invalid configuration: the requirement needs documents")
    if _asks(text, ("profile",)) and "settings" not in modules:
        errors.append("invalid configuration: the requirement needs a profile")
    if "catalog" not in excluded and _asks(text, ("catalog", "sells", "fleet stock", "browse")):
        if "catalog" not in modules:
            errors.append("invalid configuration: the requirement needs the catalog")
    if "checkout" not in excluded and _asks(text, ("checkout", "cart", "sells", "orders")):
        for module_id, label in (("cart", "the cart"), ("checkout", "checkout"), ("orders", "orders")):
            if module_id not in modules:
                errors.append(f"invalid configuration: the requirement needs {label}")
    if _asks(text, ("tier", "tiers")):
        pricing_mode = (config.get("pricing") or {}).get("mode")
        catalog_mode = (config.get("catalog") or {}).get("pricing_mode")
        if pricing_mode != "tier" or catalog_mode != "tier":
            errors.append("invalid configuration: the requirement needs tier pricing")
    if "rental" not in excluded and _asks(text, ("rental", "rentals")):
        if "lifecycle" not in modules or machine != "rental" or "/rentals" not in routes:
            errors.append("invalid configuration: the requirement needs the rental workflow")
    if _asks(text, ("job", "jobs")) and "rental" not in text:
        if "lifecycle" not in modules or machine != "job" or "/jobs" not in routes:
            errors.append("invalid configuration: the requirement needs the job workflow")
    return errors


def _excluded_terms(text: str) -> set[str]:
    found: set[str] = set()
    aliases = {
        "catalog": "catalog",
        "cart": "cart",
        "checkout": "checkout",
        "orders": "orders",
        "reservation": "reservations",
        "reservations": "reservations",
        "room booking": "reservations",
        "rental": "rental",
        "rentals": "rental",
    }
    for match in re.finditer(r"\bno ([^.\n]+)", text):
        clause = match.group(1)
        for phrase, term in aliases.items():
            if phrase in clause:
                found.add(term)
    return found


def _asks(text: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in text for phrase in phrases)


def validate_plan(spec: object, registry: dict) -> list[str]:
    if not isinstance(spec, dict):
        return ["invalid configuration: specification must be an object"]
    errors: list[str] = []
    selected = spec.get("modules")
    if isinstance(selected, list):
        for module_id in selected:
            if isinstance(module_id, str) and module_id not in COMPOSABLE:
                errors.append(f"unsupported module: {module_id} is not served by composition")
    probe = dict(spec)
    probe["presentation"] = PLACEHOLDER_PRESENTATION
    errors.extend(compose_app.validate_spec(probe, registry))
    errors.extend(_planning_errors(spec))
    errors.extend(access_spec.validate(spec))
    # Preserve order while dropping the placeholder presentation complaint if it appears.
    seen: set[str] = set()
    unique: list[str] = []
    for error in errors:
        if error not in seen:
            seen.add(error)
            unique.append(error)
    return unique


def _planning_errors(spec: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(spec.get("purpose"), str) or not spec["purpose"].strip():
        errors.append("invalid configuration: purpose is required")
    acceptance = spec.get("acceptance")
    if not isinstance(acceptance, list) or not acceptance or not all(isinstance(item, str) and item.strip() for item in acceptance):
        errors.append("invalid configuration: acceptance must be a non-empty list of criteria")
    requirements = spec.get("dataset_requirements")
    if not isinstance(requirements, list) or not all(isinstance(item, str) for item in requirements):
        errors.append("invalid configuration: dataset_requirements must be a list")
        requirements = []
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    layout = branding.get("layout")
    if not isinstance(layout, str) or not LAYOUT_RE.fullmatch(layout):
        errors.append("invalid configuration: branding layout is required")
    mark = branding.get("mark")
    if not isinstance(mark, str) or not mark.strip() or len(mark) > 2:
        errors.append("invalid configuration: branding mark is required")
    palette = branding.get("palette")
    if palette is not None:
        if not isinstance(palette, dict):
            errors.append("invalid configuration: branding palette must be an object")
        else:
            for key in ("page", "ink", "bar", "accent", "mark"):
                value = palette.get(key)
                if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
                    errors.append(f"invalid configuration: palette {key} must be a hex color")
    modules = set(spec.get("modules") or [])
    config = spec.get("config") if isinstance(spec.get("config"), dict) else {}
    if "inventory" in modules:
        mode = (config.get("inventory") or {}).get("mode", "product")
        if mode != "product":
            errors.append("invalid configuration: composed inventory mode must be product")
    if "catalog" in modules and "pricing" in modules:
        catalog_mode = (config.get("catalog") or {}).get("pricing_mode")
        pricing_mode = (config.get("pricing") or {}).get("mode")
        if catalog_mode and pricing_mode and catalog_mode != pricing_mode:
            errors.append("invalid configuration: catalog pricing_mode must match pricing mode")
    dataset = spec.get("dataset") if isinstance(spec.get("dataset"), dict) else {}
    needed: list[str] = []
    if "catalog" in modules:
        needed.extend(["categories", "products"])
        if not dataset.get("categories") or not dataset.get("products"):
            errors.append("invalid configuration: catalog dataset needs categories and products")
        else:
            errors.extend(_product_errors(dataset))
    if "scheduling" in modules:
        needed.extend(["resources", "slots"])
        if not dataset.get("resources") or not dataset.get("slots"):
            errors.append("invalid configuration: scheduling dataset needs resources and slots")
        else:
            errors.extend(_schedule_errors(dataset))
    routes = spec.get("routes") if isinstance(spec.get("routes"), list) else []
    listed = {
        route.get("path")
        for route in routes
        if isinstance(route, dict) and route.get("method") == "GET"
    }
    if "documents" in modules and "/documents" in listed:
        needed.append("documents")
        if not dataset.get("documents"):
            errors.append("invalid configuration: document route needs a documents dataset")
        else:
            errors.extend(_document_errors(dataset))
    if "pricing" in modules and (config.get("pricing") or {}).get("mode") == "tier":
        errors.extend(_tier_errors(dataset))
    for key in needed:
        if key not in requirements:
            errors.append(f"invalid configuration: dataset_requirements must include {key}")
    navigation = spec.get("navigation") if isinstance(spec.get("navigation"), list) else []
    for item in navigation:
        href = item.get("href") if isinstance(item, dict) else None
        if href not in listed:
            errors.append(f"invalid configuration: navigation target {href} is not a listed route")
    identity = spec.get("identity") if isinstance(spec.get("identity"), dict) else {}
    if identity.get("home") and identity.get("home") not in listed:
        errors.append("invalid configuration: home path is not a listed route")
    return errors


def _schedule_errors(dataset: dict) -> list[str]:
    errors: list[str] = []
    names = set()
    for row in dataset.get("resources") or []:
        if not isinstance(row, dict) or not all(isinstance(row.get(key), str) and row.get(key) for key in ("name", "kind", "location")):
            errors.append("invalid configuration: resource needs a name, kind and location")
            continue
        names.add(row["name"])
    for row in dataset.get("slots") or []:
        if not isinstance(row, dict):
            errors.append("invalid configuration: slot must be an object")
            continue
        if row.get("resource") not in names:
            errors.append("invalid configuration: slot resource is not in the dataset")
        if not isinstance(row.get("starts_at"), str) or not isinstance(row.get("ends_at"), str):
            errors.append("invalid configuration: slot needs a start and an end")
    return errors


def _document_errors(dataset: dict) -> list[str]:
    errors: list[str] = []
    for row in dataset.get("documents") or []:
        if not isinstance(row, dict) or not all(isinstance(row.get(key), str) and row.get(key) for key in ("title", "reference", "issued_at", "body")):
            errors.append("invalid configuration: document needs a title, reference, issued time and body")
    return errors


def _tier_errors(dataset: dict) -> list[str]:
    errors: list[str] = []
    for row in dataset.get("products") or []:
        tiers = row.get("tiers") if isinstance(row, dict) else None
        if not isinstance(tiers, list) or not tiers:
            errors.append("invalid configuration: tier pricing needs product tiers")
            continue
        for tier in tiers:
            if not isinstance(tier, dict) or not isinstance(tier.get("min_qty"), int) or not isinstance(tier.get("unit_cents"), int):
                errors.append("invalid configuration: product tier needs min_qty and unit_cents")
    return errors


def _product_errors(dataset: dict) -> list[str]:
    errors: list[str] = []
    slugs = {
        row.get("slug")
        for row in dataset.get("categories") or []
        if isinstance(row, dict)
    }
    for row in dataset.get("products") or []:
        if not isinstance(row, dict):
            errors.append("invalid configuration: product must be an object")
            continue
        if row.get("category") not in slugs:
            errors.append("invalid configuration: product category is not in the dataset")
        for key in ("slug", "name", "summary", "description", "image"):
            if not isinstance(row.get(key), str) or not row.get(key):
                errors.append(f"invalid configuration: product {key} is required")
        if not isinstance(row.get("price_cents"), int) or row["price_cents"] < 0:
            errors.append("invalid configuration: product price_cents must be a non-negative integer")
        if not isinstance(row.get("stock"), int) or row["stock"] < 0:
            errors.append("invalid configuration: product stock must be a non-negative integer")
    return errors


def select_reference(spec: dict) -> dict[str, str] | None:
    """Choose the closest reference design family for a composed specification."""
    modules = set(spec.get("modules") or [])
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    theme = str(branding.get("theme") or "")
    if "catalog" in modules:
        pricing = ((spec.get("config") or {}).get("pricing") or {}).get("mode")
        variant = "keel" if pricing == "tier" else "lumen"
        return {"family": "ecommerce", "variant": variant}
    if theme == "health":
        return {"family": "healthcare", "variant": "meridian"}
    if theme == "finance":
        return {"family": "banking", "variant": "northgate"}
    return None


def apply_reference(spec: dict) -> dict:
    """Stamp the selected reference family and reuse its product media when present."""
    chosen = select_reference(spec)
    if chosen is None:
        return spec
    branding = dict(spec.get("branding") or {})
    branding["family"] = chosen["family"]
    branding["variant"] = chosen["variant"]
    updated = dict(spec)
    updated["branding"] = branding
    if chosen["family"] != "ecommerce":
        return updated
    config = dict(updated.get("config") or {})
    listing = dict(config.get("listing") or {})
    page_size = listing.get("page_size")
    if not isinstance(page_size, int) or page_size < 8:
        listing["page_size"] = 8
        config["listing"] = listing
        updated["config"] = config
    media = _product_media(chosen["variant"])
    if not media:
        return updated
    dataset = dict(updated.get("dataset") or {})
    products = []
    for index, row in enumerate(dataset.get("products") or []):
        if not isinstance(row, dict):
            products.append(row)
            continue
        item = dict(row)
        image = str(item.get("image") or "")
        if image in {"", "/mark.svg"} or not image.startswith("/media/"):
            matched = _compatible_media(item, media)
            if matched:
                item["image"] = "/media/" + matched
            else:
                slug = re.sub(r"[^a-z0-9-]", "", str(item.get("slug") or f"item-{index}")) or f"item-{index}"
                item["image"] = f"/media/product-{slug}.svg"
        products.append(item)
    dataset["products"] = products
    updated["dataset"] = dataset
    return updated


def _compatible_media(product: dict, media: list[str]) -> str | None:
    tokens = set(re.findall(r"[a-z0-9]+", f"{product.get('name') or ''} {product.get('slug') or ''}".lower()))
    tokens -= {"the", "and", "for", "with"}
    for name in media:
        parts = set(name.removesuffix(".svg").split("-")[1:])
        parts -= {"the", "and", "for", "with"}
        if parts and parts <= tokens:
            return name
    return None


def _product_media(variant: str) -> list[str]:
    folder = REFERENCE_MEDIA["ecommerce"] / "media"
    if not folder.is_dir():
        return []
    names = []
    for path in sorted(folder.glob(f"{variant}-*.svg")):
        if path.name.endswith("-logo.svg") or path.name.endswith("-banner.svg"):
            continue
        names.append(path.name)
    return names


def write_presentation(spec: dict, destination: Path) -> Path:
    views = destination / "views"
    public = destination / "public"
    views.mkdir(parents=True, exist_ok=True)
    public.mkdir(parents=True, exist_ok=True)
    needed = {"landing.ejs"}
    for route in spec.get("routes") or []:
        if isinstance(route, dict) and route.get("method") == "GET":
            name = compose_app.ROUTE_VIEWS.get(str(route.get("path") or ""))
            if name:
                needed.add(f"{name}.ejs")
    chosen = select_reference(spec)
    family_views = FAMILY_VIEWS / chosen["family"] if chosen else None
    for name in sorted(needed):
        source = PRESENTATION_VIEWS / name
        if family_views is not None and (family_views / name).is_file():
            source = family_views / name
        if not source.is_file():
            raise ValueError(f"presentation template is missing {name}")
        (views / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    branding = spec.get("branding") or {}
    palette = dict(THEME_PALETTES.get(str(branding.get("theme")), THEME_PALETTES["civic"]))
    if isinstance(branding.get("palette"), dict):
        palette.update(branding["palette"])
    layout = str(branding.get("layout") or "planned")
    stylesheet = _stylesheet(layout, palette)
    if chosen and chosen["family"] == "ecommerce":
        stylesheet += (
            "\nbody.family-ecommerce .shop-grid{display:grid;"
            "grid-template-columns:repeat(3,minmax(0,1fr));gap:22px}\n"
            "body.family-ecommerce .shop-card img,body.family-ecommerce .shop-product img,"
            "body.family-ecommerce .shop-hero__banner{width:100%;height:auto}\n"
            "body.family-ecommerce .shop-hero > img:not(.shop-hero__banner){width:240px;max-width:100%;height:auto}\n"
            "body.family-ecommerce.variant-lumen .topbar,"
            "body.family-ecommerce.variant-lumen .topbar a:not(.btn),"
            "body.family-ecommerce.variant-lumen .brand,"
            "body.family-ecommerce.variant-lumen .topbar__who,"
            "body.family-ecommerce.variant-lumen .topbar .btn--ghost,"
            "body.family-ecommerce.variant-lumen .shop-nav a{color:#2b241c}\n"
            "body.family-ecommerce.variant-lumen .brand__mark{background:#9a4a24;color:#fffaf4}\n"
            "body.family-ecommerce.variant-lumen h1{font-size:40px;line-height:1.15;margin:8px 0 12px}\n"
            "body.family-ecommerce.variant-lumen .shop-hero{margin-top:12px;margin-bottom:20px}\n"
            "body.family-ecommerce.variant-lumen .shop-categories--cards{display:grid;"
            "grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:8px auto 16px;"
            "width:min(1120px,calc(100% - 32px))}\n"
            "body.family-ecommerce.variant-lumen .shop-categories--cards a,"
            "body.family-ecommerce.variant-lumen .shop-categories--cards > span{display:block;color:#2b241c;text-decoration:none}\n"
            "body.family-ecommerce.variant-lumen .shop-categories--cards strong,"
            "body.family-ecommerce.variant-lumen .shop-categories--cards strong + span{display:block}\n"
            "body.family-ecommerce.variant-keel .topbar a:not(.btn),body.family-ecommerce.variant-keel .brand{color:#f4f7f8}\n"
            "body.family-ecommerce.variant-folio .topbar a:not(.btn),body.family-ecommerce.variant-folio .brand{color:#f4efe6}\n"
            "@media (max-width:720px){body.family-ecommerce .shop-grid,"
            "body.family-ecommerce.variant-lumen .shop-categories--cards{grid-template-columns:1fr}}\n"
        )
        reference = REFERENCE_MEDIA["ecommerce"]
        styles = reference / "styles.css"
        if styles.is_file():
            stylesheet += "\n" + styles.read_text(encoding="utf-8")
        media_dir = public / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        source_media = reference / "media"
        variant = chosen["variant"]
        if source_media.is_dir():
            banner = source_media / f"{variant}-banner.svg"
            if banner.is_file():
                (media_dir / banner.name).write_bytes(banner.read_bytes())
            wanted = {
                str(row.get("image") or "").rsplit("/", 1)[-1]
                for row in (spec.get("dataset") or {}).get("products") or []
                if isinstance(row, dict)
            }
            for path in sorted(source_media.glob(f"{variant}-*.svg")):
                if path.name in wanted:
                    (media_dir / path.name).write_bytes(path.read_bytes())
        product = str(branding.get("product") or (spec.get("identity") or {}).get("product") or "Shop")
        (media_dir / "wordmark.svg").write_text(_wordmark_svg(product, palette), encoding="utf-8")
        categories = {
            str(row.get("slug") or ""): str(row.get("name") or "")
            for row in (spec.get("dataset") or {}).get("categories") or []
            if isinstance(row, dict)
        }
        for row in (spec.get("dataset") or {}).get("products") or []:
            if not isinstance(row, dict):
                continue
            image = str(row.get("image") or "")
            name = image.rsplit("/", 1)[-1]
            if name.startswith("product-") and name.endswith(".svg"):
                category = categories.get(str(row.get("category") or ""), str(row.get("category") or ""))
                (media_dir / name).write_text(
                    _product_svg(str(row.get("name") or name), palette, category),
                    encoding="utf-8",
                )
    elif chosen:
        reference = REFERENCE_MEDIA[chosen["family"]]
        media_dir = public / "media"
        source_media = reference / "media"
        if source_media.is_dir():
            media_dir.mkdir(parents=True, exist_ok=True)
            variant = chosen["variant"]
            for path in sorted(source_media.glob(f"{variant}-*.svg")):
                (media_dir / path.name).write_bytes(path.read_bytes())
        styles = reference / "styles.css"
        if styles.is_file():
            stylesheet += "\n" + styles.read_text(encoding="utf-8")
    (public / "styles.css").write_text(stylesheet, encoding="utf-8")
    mark = str(branding.get("mark") or "A")[:2]
    (public / "mark.svg").write_text(_mark_svg(mark, palette), encoding="utf-8")
    return destination


def _stylesheet(layout: str, palette: dict) -> str:
    bar_ink = "#f7f3ea" if palette["bar"].lower() != "#ffffff" else palette["ink"]
    return f"""/* Generated presentation. The planner selects the palette and layout. */
body.layout-{layout} {{
  background: {palette["page"]};
  color: {palette["ink"]};
}}
body.layout-{layout} .topbar {{
  background: {palette["bar"]};
  color: {bar_ink};
}}
body.layout-{layout} .topbar a:not(.btn),
body.layout-{layout} .topbar__who,
body.layout-{layout} .topbar .btn--ghost {{
  color: {bar_ink};
}}
body.layout-{layout} .brand__mark {{
  background: {palette["mark"]};
  color: {palette["bar"] if palette["bar"].lower() != "#ffffff" else palette["ink"]};
}}
body.layout-{layout} .btn--primary {{
  background: {palette["accent"]};
  border-color: {palette["accent"]};
}}
.plan-kicker {{
  margin: 0 0 0.35rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  font-size: 0.78rem;
}}
.plan-metrics {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
  gap: 0.75rem;
  margin: 1rem 0 1.5rem;
}}
.plan-metrics article {{
  padding: 0.8rem;
  border: 1px solid color-mix(in srgb, {palette["ink"]} 16%, transparent);
}}
.plan-metrics span,
.plan-metrics strong {{
  display: block;
}}
.table-wrap {{
  max-width: 100%;
  overflow-x: auto;
}}
table {{
  width: 100%;
}}
img {{
  max-width: 100%;
  height: auto;
}}
.plan-form, .plan-filters {{
  display: grid;
  gap: 0.6rem;
  max-width: 32rem;
  margin: 1rem 0;
}}
.plan-card {{
  padding: 0.8rem 0;
  border-bottom: 1px solid color-mix(in srgb, {palette["ink"]} 12%, transparent);
}}
@media (max-width: 47.9rem) {{
  body.layout-{layout} .topbar {{
    height: auto;
    min-height: var(--topbar-height);
    flex-wrap: wrap;
    align-items: flex-start;
    padding-top: 0.55rem;
    padding-bottom: 0.55rem;
  }}
  body.layout-{layout} .topbar__nav {{
    width: 100%;
    margin-left: 0;
    flex-wrap: wrap;
    gap: 0.4rem 0.75rem;
  }}
  table th, table td {{
    white-space: normal;
  }}
}}
"""


def _safe_label(text: str, limit: int) -> str:
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch in " -")[:limit].strip() or "Item"
    return cleaned.replace("&", "&amp;").replace("<", "&lt;")


def _wordmark_svg(product: str, palette: dict) -> str:
    label = _safe_label(product, 22)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 48" role="img">'
        f'<rect width="240" height="48" fill="{palette["page"]}"/>'
        f'<rect x="4" y="8" width="32" height="32" fill="{palette["accent"]}"/>'
        f'<text x="48" y="32" font-family="Georgia, serif" font-size="18" fill="{palette["ink"]}">{label}</text>'
        "</svg>\n"
    )


def _motif_for(name: str, category: str) -> str:
    text = f"{category} {name}".lower()
    rules = (
        ("cassette", ("cassette", "chainring")),
        ("chain", ("chain", "link", "drivetrain")),
        ("brake", ("brake", "pad", "rotor", "caliper")),
        ("wheel", ("wheel", "tire", "tube", "rim", "spoke", "valve")),
        ("cockpit", ("bar", "stem", "saddle", "grip", "pedal", "seatpost", "cockpit", "tape")),
    )
    for motif, tokens in rules:
        if any(token in text for token in tokens):
            return motif
    return "part"


def _motif_art(motif: str, palette: dict) -> str:
    ink = palette["accent"]
    mark = palette["ink"]
    if motif == "cassette":
        rings = "".join(
            f'<circle cx="320" cy="200" r="{28 + index * 16}" fill="none" stroke="{ink}" stroke-width="8"/>'
            for index in range(4)
        )
        return rings + f'<circle cx="320" cy="200" r="12" fill="{mark}"/>'
    if motif == "chain":
        links = "".join(
            f'<ellipse cx="{150 + index * 68}" cy="210" rx="34" ry="22" fill="none" stroke="{ink}" stroke-width="14"/>'
            for index in range(6)
        )
        return links + f'<circle cx="320" cy="210" r="18" fill="{mark}"/>'
    if motif == "brake":
        return (
            f'<circle cx="300" cy="200" r="92" fill="none" stroke="{ink}" stroke-width="22"/>'
            f'<circle cx="300" cy="200" r="28" fill="{mark}"/>'
            f'<rect x="390" y="150" width="70" height="100" rx="12" fill="{ink}"/>'
        )
    if motif == "wheel":
        spokes = "".join(
            f'<line x1="320" y1="200" x2="{320 + int(78 * math.cos(index * 0.785))}" '
            f'y2="{200 + int(78 * math.sin(index * 0.785))}" stroke="{mark}" stroke-width="4"/>'
            for index in range(8)
        )
        return f'<circle cx="320" cy="200" r="108" fill="none" stroke="{ink}" stroke-width="18"/>{spokes}'
    if motif == "cockpit":
        return (
            f'<path d="M140 250 C180 120 460 120 500 250" fill="none" stroke="{ink}" stroke-width="22"/>'
            f'<rect x="292" y="168" width="56" height="120" rx="10" fill="{mark}"/>'
            f'<circle cx="320" cy="150" r="16" fill="{ink}"/>'
        )
    return (
        f'<rect x="180" y="120" width="280" height="160" rx="18" fill="none" stroke="{ink}" stroke-width="16"/>'
        f'<rect x="230" y="160" width="180" height="28" fill="{mark}"/>'
    )


def _product_svg(name: str, palette: dict, category: str = "") -> str:
    label = _safe_label(name, 28)
    motif = _motif_for(name, category)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480" role="img" data-motif="{motif}">'
        f'<rect width="640" height="480" fill="{palette["page"]}"/>'
        f'<rect x="36" y="36" width="568" height="408" fill="#efe4d4"/>'
        f'{_motif_art(motif, palette)}'
        f'<text x="320" y="420" text-anchor="middle" font-family="Georgia, serif" font-size="26" fill="{palette["ink"]}">{label}</text>'
        "</svg>\n"
    )


def _mark_svg(mark: str, palette: dict) -> str:
    safe = "".join(ch for ch in mark if ch.isalnum()) or "A"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img">'
        f'<rect width="64" height="64" fill="{palette["accent"]}"/>'
        f'<text x="32" y="40" text-anchor="middle" font-size="28" fill="{palette["page"]}">{safe}</text>'
        f"</svg>\n"
    )


def resolve_agent_cmd(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    factory_setup.load_agent_env()
    return os.environ.get("FACTORY_AGENT_CMD", "").strip()


def plan(
    requirement: str,
    out: Path,
    *,
    agent_cmd: str | None = None,
    corrections: int = 2,
    timeout: int = 300,
    access: bool = False,
) -> dict:
    command = resolve_agent_cmd(agent_cmd)
    if not command:
        raise ValueError("no agent command: set FACTORY_AGENT_CMD or pass --agent-cmd")
    if corrections < 0 or corrections > 3:
        raise ValueError("corrections must be between 0 and 3")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "planning"
    work.mkdir(parents=True, exist_ok=True)
    registry = compose_app.load_registry()
    context = planner_context(registry, access)
    attempts = 0
    errors: list[str] = []
    previous: dict | None = None
    ai_seconds = 0.0
    validation_seconds = 0.0
    usage: dict = {}
    limit = 1 + corrections
    while attempts < limit:
        attempts += 1
        prompt = _prompt(requirement, context, errors, previous, access=access)
        (work / "prompt.txt").write_text(prompt, encoding="utf-8")
        plan_path = work / "plan.json"
        if plan_path.exists():
            plan_path.unlink()
        started = time.monotonic()
        _run_agent(command, work, out, timeout)
        ai_seconds += time.monotonic() - started
        usage = _merge_usage(usage, _read_usage(work))
        if (work / "plan.json").is_file():
            (work / f"attempt-{attempts}.json").write_text((work / "plan.json").read_text(encoding="utf-8"), encoding="utf-8")
        parsed, parse_errors = _read_plan(work)
        started = time.monotonic()
        if parse_errors:
            errors = parse_errors
            previous = parsed
            validation_seconds += time.monotonic() - started
            continue
        assert parsed is not None
        if parsed.get("status") == "unsupported":
            limitations = parsed.get("limitations")
            if not isinstance(limitations, list) or not limitations or not all(isinstance(item, str) and item.strip() for item in limitations):
                errors = ["invalid configuration: unsupported result needs limitations"]
                previous = parsed
                validation_seconds += time.monotonic() - started
                continue
            validation_seconds += time.monotonic() - started
            result = {
                "status": "unsupported",
                "limitations": limitations,
                "attempts": attempts,
                "ai_seconds": round(ai_seconds, 3),
                "validation_seconds": round(validation_seconds, 4),
                "usage": usage,
            }
            _write_result(out, result)
            return result
        spec = parsed.get("spec")
        if isinstance(spec, dict):
            spec = expand_spec(spec)
            parsed = dict(parsed)
            parsed["spec"] = spec
        errors = validate_plan(spec, registry)
        errors.extend(requirement_errors(requirement, spec if isinstance(spec, dict) else {}))
        unsupported = unsupported_errors(requirement, banking=isinstance(spec, dict) and access_spec.is_banking(spec))
        errors.extend(unsupported)
        if isinstance(spec, dict):
            errors.extend(diversity_errors(spec))
            if not errors:
                spec = apply_reference(spec)
                errors.extend(presentation_errors(spec))
                errors.extend(family_presentation_errors(spec))
                parsed = dict(parsed)
                parsed["spec"] = spec
        validation_seconds += time.monotonic() - started
        previous = parsed
        if unsupported:
            result = {
                "status": "unsupported",
                "limitations": unsupported,
                "attempts": attempts,
                "ai_seconds": round(ai_seconds, 3),
                "validation_seconds": round(validation_seconds, 4),
                "usage": usage,
            }
            _write_result(out, result)
            return result
        if errors:
            continue
        assert isinstance(spec, dict)
        presentation = out / "presentation"
        write_presentation(spec, presentation)
        art_errors = illustration_errors(spec, presentation)
        if art_errors:
            errors = art_errors
            continue
        spec = dict(spec)
        spec["presentation"] = _presentation_ref(presentation)
        (out / "spec.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        result = {
            "status": "planned",
            "spec": str(out / "spec.json"),
            "attempts": attempts,
            "ai_seconds": round(ai_seconds, 3),
            "validation_seconds": round(validation_seconds, 4),
            "usage": usage,
            "limitations": parsed.get("limitations") or [],
        }
        _write_result(out, result)
        return result
    result = {
        "status": "rejected",
        "errors": errors,
        "attempts": attempts,
        "ai_seconds": round(ai_seconds, 3),
        "validation_seconds": round(validation_seconds, 4),
        "usage": usage,
    }
    _write_result(out, result)
    return result


def _presentation_ref(presentation: Path) -> str:
    resolved = presentation.resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return str(resolved)


def _prompt(requirement: str, context: dict, errors: list[str], previous: dict | None, *, access: bool = False) -> str:
    modules = ", ".join(
        f"{item['id']} requires {', '.join(item['requires']) or 'nothing'}"
        for item in context["composable_modules"]
    )
    unavailable = ", ".join(item["id"] for item in context["unavailable_modules"])
    lines = [
        "You plan a local application specification. You do not write application source.",
        "Write one JSON object to plan.json in the current directory. Do not wrap it in markdown.",
        "Return one JSON object with status planned or unsupported.",
        "A planned result contains spec with purpose, identity, branding, modules, config, workflow, dataset and acceptance.",
        "workflow is an object, not a module. Do not put workflow in modules. lifecycle_machine is only job or rental, and only when that page is required.",
        "identity is an object with product, tagline, cookie and home /dashboard.",
        "cookie is a short token such as shop.sid. layout is a short lowercase slug. mark is one letter.",
        "branding has theme, layout and mark. theme is one of: " + ", ".join(context["themes"]) + ".",
        "dataset uses categories and products for a catalog, resources and slots for reservations, and documents for papers.",
        "Do not invent dataset keys. A catalog product image may be /mark.svg; the factory replaces that mark with a reference media file when the selected family has one.",
        "modules is a list of ids. Include every required dependency.",
        "Composable modules: " + modules + ".",
        "Unavailable modules: " + unavailable + ".",
        "acceptance is a list of strings.",
        "If catalog is selected, dataset needs at least 4 categories and 24 to 36 products. Each category needs slug, name and blurb. product.category is that slug. Descriptions must say what the product is for. Give every product its own name and a distinct image path.",
        "Each product needs category, slug, name, summary, description, price_cents, stock and an image path.",
        "If the requirement mentions orders, select the orders module. If it mentions stock, select inventory.",
        "If the requirement mentions a profile, select settings.",
        "config.pricing is {\"mode\": \"variant\"} or {\"mode\": \"tier\"}. config.catalog.pricing_mode matches pricing.mode. config.inventory is {\"mode\": \"product\"}.",
        "Use this shape and replace every VALUE. Do not leave the word VALUE in the result.",
        "Drop any module the requirement excludes. Add any module the requirement needs.",
        json.dumps(_shape_for(requirement), separators=(",", ":")),
        "If scheduling is selected, dataset needs resources and slots. Each resource needs name, kind and location. Each slot names a resource and has starts_at and ends_at.",
        "If documents are selected, each document needs title, reference, issued_at and body.",
        "Use pricing mode variant or tier. Tier pricing needs catalog pricing_mode tier and product tiers with min_qty and unit_cents. Use inventory mode product.",
        "A rental requirement sets workflow.lifecycle_machine to rental and selects lifecycle.",
        "A job requirement sets workflow.lifecycle_machine to job and selects lifecycle.",
        "A reservation requirement that does not ask for jobs or rentals selects scheduling. Lifecycle may stay a dependency without a job or rental page.",
        "Do not select a module the requirement excludes.",
        "If the requirement needs monthly fees, card payments, subscription renewal, bank transfers or healthcare records, return status unsupported and name that limitation.",
        "Config may use only keys declared for that module. A module with no declared keys is omitted from config.",
        "Each route is owned by the module that serves it. Settings routes belong to settings. Document routes belong to documents.",
        "Use synthetic local data only. Invent the product, tagline, navigation labels and every dataset record from this requirement.",
        "Do not copy a demonstration product, room, tool or document name.",
        "Give each selected workflow its own records. A catalog product is not a reservation window.",
        "Return JSON with status and spec. Omit routes and navigation; those fields are filled after the plan.",
        "",
        "Business requirement:",
        requirement.strip(),
    ]
    if errors:
        lines.extend([
            "The previous specification failed validation. Return a corrected JSON object.",
            "Correct every listed problem. Do not add a module the requirement excludes.",
            "Select every module the requirement needs. Omit config keys that are not declared.",
            "Validation errors:",
            *errors,
            "Previous result:",
            json.dumps(previous or {}, indent=2),
            "Required shape:",
            json.dumps(_shape_for(requirement), separators=(",", ":")),
        ])
    lines.append("")
    if access:
        lines.append("Where the requirement describes staff roles, administration, audit records or approvals, also add these "
                     "optional spec fields: " + json.dumps(context["access"], separators=(",", ":")))
    return "\n".join(lines)


def _shape_for(requirement: str) -> dict:
    """Return a placeholder specification shape for this requirement.

    Names stay as VALUE so the planner has to invent records from the
    requirement. The shape only shows modules and dataset keys.
    """
    text = requirement.lower()
    excluded = _excluded_terms(text)
    if "catalog" in excluded or ("reserve" in text and "catalog" not in text and "sells" not in text):
        return _studio_shape()
    if "rental" in text and "rental" not in excluded:
        return _yard_shape()
    if "job" in text and "catalog" not in excluded:
        return _print_shape()
    return _shop_shape()


def _shop_shape() -> dict:
    return {
        "status": "planned",
        "spec": {
            "purpose": "VALUE",
            "identity": {"product": "VALUE", "tagline": "VALUE", "cookie": "app.sid", "home": "/dashboard"},
            "branding": {"theme": "commerce", "layout": "VALUE", "mark": "A"},
            "modules": [
                "auth", "listing", "chart", "settings", "catalog", "pricing", "inventory",
                "cart", "checkout", "orders", "activity", "notifications", "reports",
            ],
            "config": {
                "listing": {"page_size": 8},
                "catalog": {"pricing_mode": "variant", "stock_mode": "product"},
                "pricing": {"mode": "variant"},
                "inventory": {"mode": "product"},
            },
            "workflow": {},
            "dataset": {
                "categories": [
                    {"slug": "VALUE", "name": "VALUE", "blurb": "VALUE"},
                    {"slug": "VALUE", "name": "VALUE", "blurb": "VALUE"},
                    {"slug": "VALUE", "name": "VALUE", "blurb": "VALUE"},
                    {"slug": "VALUE", "name": "VALUE", "blurb": "VALUE"},
                ],
                "products": [
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                    {"category": "VALUE", "slug": "VALUE", "name": "VALUE", "summary": "VALUE", "description": "VALUE", "price_cents": 100, "stock": 1, "image": "/mark.svg"},
                ],
            },
            "acceptance": ["VALUE"],
        },
    }


def _studio_shape() -> dict:
    shape = _shop_shape()
    spec = shape["spec"]
    spec["branding"] = {"theme": "saas", "layout": "VALUE", "mark": "A"}
    spec["modules"] = [
        "auth", "chart", "settings", "scheduling", "lifecycle", "documents",
        "activity", "notifications", "reports",
    ]
    spec["config"] = {}
    spec["dataset"] = {
        "resources": [{"name": "VALUE", "kind": "VALUE", "location": "VALUE"}],
        "slots": [{"resource": "VALUE", "starts_at": "2026-07-02 10:00", "ends_at": "2026-07-02 12:00"}],
        "documents": [{
            "title": "VALUE", "reference": "VALUE", "issued_at": "2026-06-01 09:00", "body": "VALUE",
        }],
    }
    return shape


def _yard_shape() -> dict:
    shape = _shop_shape()
    spec = shape["spec"]
    spec["modules"] = [
        "auth", "listing", "chart", "settings", "catalog", "pricing", "inventory",
        "cart", "checkout", "orders", "scheduling", "lifecycle", "documents",
        "activity", "notifications", "reports",
    ]
    spec["config"] = {
        "listing": {"page_size": 8},
        "catalog": {"pricing_mode": "tier", "stock_mode": "product"},
        "pricing": {"mode": "tier"},
        "inventory": {"mode": "product"},
    }
    spec["workflow"] = {"lifecycle_machine": "rental"}
    spec["dataset"]["products"][0]["tiers"] = [{"min_qty": 2, "unit_cents": 80}]
    spec["dataset"]["resources"] = [{"name": "VALUE", "kind": "VALUE", "location": "VALUE"}]
    spec["dataset"]["slots"] = [{"resource": "VALUE", "starts_at": "2026-07-02 08:00", "ends_at": "2026-07-02 12:00"}]
    spec["dataset"]["documents"] = [{
        "title": "VALUE", "reference": "VALUE", "issued_at": "2026-06-01 09:00", "body": "VALUE",
    }]
    return shape


def _print_shape() -> dict:
    shape = _shop_shape()
    spec = shape["spec"]
    spec["modules"] = [
        "auth", "listing", "chart", "settings", "catalog", "pricing", "inventory",
        "cart", "checkout", "orders", "scheduling", "lifecycle", "activity",
        "notifications", "reports",
    ]
    spec["workflow"] = {"lifecycle_machine": "job"}
    spec["dataset"]["resources"] = [{"name": "VALUE", "kind": "VALUE", "location": "VALUE"}]
    spec["dataset"]["slots"] = [{"resource": "VALUE", "starts_at": "2026-07-02 10:00", "ends_at": "2026-07-02 12:00"}]
    return shape


EXAMPLE_NAMES = {
    "Harbor Tools",
    "Bench chisel",
    "Hand tools",
    "Quiet study",
    "Practice room",
}


def presentation_errors(spec: dict) -> list[str]:
    """Reject a composed catalog that is functionally present but visually empty."""
    modules = set(spec.get("modules") or [])
    if "catalog" not in modules:
        return []
    dataset = spec.get("dataset") if isinstance(spec.get("dataset"), dict) else {}
    categories = [row for row in dataset.get("categories") or [] if isinstance(row, dict)]
    products = [row for row in dataset.get("products") or [] if isinstance(row, dict)]
    errors: list[str] = []
    if len(categories) < 4:
        errors.append("presentation: commerce catalog needs at least 4 categories")
    if len(products) < 24:
        errors.append("presentation: commerce catalog needs at least 24 products")
    if len(products) > 36:
        errors.append("presentation: commerce catalog needs at most 36 products")
    images = []
    for row in products:
        description = str(row.get("description") or "")
        summary = str(row.get("summary") or "")
        if len(description) < 24 or len(summary) < 16:
            errors.append("presentation: product description is too short")
            break
        images.append(str(row.get("image") or ""))
    distinct = {image for image in images if image and image != "/mark.svg"}
    if products and len(distinct) < len(products):
        errors.append("presentation: commerce catalog needs distinct product images")
    if products and all(image == "/mark.svg" for image in images):
        errors.append("presentation: commerce catalog cannot use only the shared mark")
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    if products and (branding.get("family") != "ecommerce" or not branding.get("variant")):
        errors.append("presentation: commerce catalog needs the ecommerce reference family")
    return errors


def illustration_errors(spec: dict, presentation: Path) -> list[str]:
    """Reject generated product art that repeats one geometric placeholder."""
    if "catalog" not in set(spec.get("modules") or []):
        return []
    media = presentation / "public" / "media"
    bodies: list[str] = []
    motifs: set[str] = set()
    for row in (spec.get("dataset") or {}).get("products") or []:
        if not isinstance(row, dict):
            continue
        image = str(row.get("image") or "")
        name = image.rsplit("/", 1)[-1]
        if not name.startswith("product-"):
            continue
        path = media / name
        if not path.is_file():
            return ["presentation: generated product illustration is missing"]
        text = path.read_text(encoding="utf-8")
        if 'r="78"' in text or "data-motif=" not in text:
            return ["presentation: product art cannot use a shared geometric placeholder"]
        bodies.append(text)
        marker = text.split('data-motif="', 1)[-1].split('"', 1)[0]
        motifs.add(marker)
    if bodies and len(set(bodies)) < len(bodies):
        return ["presentation: product illustrations must differ"]
    if bodies and len(motifs) < 2:
        return ["presentation: product illustrations must follow the product category"]
    return []


def family_presentation_errors(spec: dict) -> list[str]:
    """Reject a family plan that stays thinner than the matching reference application."""
    modules = set(spec.get("modules") or [])
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    dataset = spec.get("dataset") if isinstance(spec.get("dataset"), dict) else {}
    errors: list[str] = []
    if branding.get("family") == "healthcare":
        if "scheduling" in modules and len([row for row in dataset.get("resources") or [] if isinstance(row, dict)]) < 2:
            errors.append("presentation: healthcare schedule needs at least 2 resources")
        if "documents" in modules and len([row for row in dataset.get("documents") or [] if isinstance(row, dict)]) < 2:
            errors.append("presentation: healthcare papers need at least 2 documents")
    if str(branding.get("theme") or "") == "health" and branding.get("family") != "healthcare":
        errors.append("presentation: a health application needs the healthcare reference family")
    if str(branding.get("theme") or "") == "finance" and "catalog" not in modules and branding.get("family") != "banking":
        errors.append("presentation: a finance application needs the banking reference family")
    return errors


def diversity_errors(spec: dict) -> list[str]:
    """Reject a plan that copies demonstration record names."""
    names = _record_names(spec)
    copied = sorted(name for name in names if name in EXAMPLE_NAMES)
    if not copied:
        return []
    return ["dataset reuses an example record: " + ", ".join(copied)]


def structural_signature(spec: dict) -> dict:
    """Describe workflow structure separately from the application name."""
    routes = []
    for route in spec.get("routes") or []:
        if isinstance(route, dict) and route.get("path"):
            routes.append(str(route["path"]))
    navigation = []
    for item in spec.get("navigation") or []:
        if isinstance(item, dict) and item.get("href"):
            navigation.append(str(item["href"]))
    branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
    return {
        "modules": sorted(str(module) for module in (spec.get("modules") or [])),
        "routes": sorted(set(routes)),
        "navigation": navigation,
        "records": _record_names(spec),
        "theme": branding.get("theme"),
        "layout": branding.get("layout"),
        "lifecycle": (spec.get("workflow") or {}).get("lifecycle_machine") if isinstance(spec.get("workflow"), dict) else None,
    }


def _record_names(spec: dict) -> list[str]:
    names: list[str] = []
    identity = spec.get("identity") if isinstance(spec.get("identity"), dict) else {}
    if isinstance(identity.get("product"), str):
        names.append(identity["product"])
    dataset = spec.get("dataset") if isinstance(spec.get("dataset"), dict) else {}
    for key in ("categories", "products", "resources", "documents"):
        for item in dataset.get(key) or []:
            if not isinstance(item, dict):
                continue
            for field in ("name", "title"):
                value = item.get(field)
                if isinstance(value, str) and value:
                    names.append(value)
    return names



def _run_agent(command: str, work: Path, out: Path, timeout: int) -> None:
    rendered = build_challenge.render_agent_cmd(
        command,
        prompt_file=work / "prompt.txt",
        workdir=work,
        slug=out.name,
        lab_dir=out,
    )
    completed = subprocess.run(
        rendered,
        cwd=work,
        shell=True,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    (work / "agent.stdout").write_text(completed.stdout or "", encoding="utf-8")
    (work / "agent.stderr").write_text(completed.stderr or "", encoding="utf-8")
    if completed.returncode != 0 and not (work / "plan.json").is_file():
        raise RuntimeError(f"agent command failed with exit {completed.returncode}")


def _read_plan(work: Path) -> tuple[dict | None, list[str]]:
    path = work / "plan.json"
    if path.is_file():
        raw = path.read_text(encoding="utf-8")
    else:
        raw = _agent_text((work / "agent.stdout").read_text(encoding="utf-8"))
    text = _extract_json(raw)
    if not text:
        return None, ["invalid configuration: planner did not return JSON"]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None, ["invalid configuration: planner JSON could not be read"]
    if isinstance(parsed, dict) and "status" not in parsed and isinstance(parsed.get("modules"), list):
        parsed = {"status": "planned", "limitations": [], "spec": parsed}
    if not isinstance(parsed, dict) or parsed.get("status") not in {"planned", "unsupported"}:
        return parsed if isinstance(parsed, dict) else None, ["invalid configuration: planner status must be planned or unsupported"]
    return parsed, []


def _agent_text(raw: str) -> str:
    """Return planner text from plain stdout or Claude stream-json events."""
    events: list[dict] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if not line.startswith("{"):
            return raw
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            return raw
        if not isinstance(parsed, dict) or "type" not in parsed:
            return raw
        events.append(parsed)
    if not events:
        return raw
    for event in reversed(events):
        if event.get("type") == "result" and isinstance(event.get("result"), str) and event["result"].strip():
            return event["result"]
    texts: list[str] = []
    for event in events:
        if event.get("type") != "assistant":
            continue
        message = event.get("message") if isinstance(event.get("message"), dict) else {}
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
    return "\n".join(texts) if texts else raw


def _extract_json(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return ""
    return text[start:end + 1]


def _merge_usage(current: dict, addition: dict) -> dict:
    if not addition:
        return current
    merged = dict(current)
    for key in ("prompt_tokens", "completion_tokens"):
        if isinstance(addition.get(key), int):
            merged[key] = int(merged.get(key) or 0) + addition[key]
    if addition.get("model"):
        merged["model"] = addition["model"]
    return merged


def _read_usage(work: Path) -> dict:
    path = work / "usage.json"
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _write_result(out: Path, result: dict) -> None:
    (out / "plan-result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requirement")
    parser.add_argument("--requirement-file", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--agent-cmd")
    parser.add_argument("--corrections", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--context", action="store_true")
    parser.add_argument("--compose", type=Path)
    parser.add_argument("--access", action="store_true",
                        help="also ask for roles, administration, audit and approvals; composition cannot apply them yet")
    args = parser.parse_args(argv)
    if args.context:
        print(json.dumps(planner_context(compose_app.load_registry()), indent=2))
        return 0
    requirement = args.requirement or ""
    if args.requirement_file:
        requirement = args.requirement_file.read_text(encoding="utf-8")
    if not requirement.strip() or args.out is None:
        print("a requirement and --out are required", file=sys.stderr)
        return 2
    if args.access and args.compose is not None:
        print("--access cannot be combined with --compose: compose the planned spec.json with compose_app.py", file=sys.stderr)
        return 2
    try:
        result = plan(
            requirement,
            args.out,
            agent_cmd=args.agent_cmd,
            corrections=args.corrections,
            timeout=args.timeout,
            access=args.access,
        )
        if result["status"] == "planned" and args.compose is not None:
            compose_app.compose(Path(result["spec"]), args.compose, force=True)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result["status"] in {"planned", "unsupported"} else 1


if __name__ == "__main__":
    sys.exit(main())
