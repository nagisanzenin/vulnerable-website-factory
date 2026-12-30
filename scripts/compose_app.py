#!/usr/bin/env python3
"""Compose a chassis lab from an application specification and the module registry.

The composer checks selected modules, dependencies, routes and configuration. It does not
choose an application and it is not called by one-click generation.

  scripts/compose_app.py --spec <spec.json> --out <lab-dir>
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import access_spec  # noqa: E402
import chassis  # noqa: E402
import compose_banking  # noqa: E402
import module_registry  # noqa: E402

COMPOSE = ROOT / "assets" / "compose"
SCAFFOLD = ROOT / "assets" / "chassis" / "scaffold"
THEMES = {"civic", "commerce", "finance", "health", "saas"}
ACTIVE_RESERVATION = ["reserved"]
LIFECYCLE_MACHINES = {"job", "rental"}

# Routes the generic runtime can serve. An application specification picks from this list.
MODULE_ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "auth": (("GET", "/dashboard"),),
    "accounts": (("GET", "/overview"), ("GET", "/accounts"), ("GET", "/accounts/:id")),
    "payees": (("GET", "/payees"), ("POST", "/payees")),
    "transfers": (("GET", "/transfers"), ("POST", "/transfers"), ("POST", "/transfers/:id/confirm")),
    "statements": (("GET", "/statements"), ("GET", "/statements/:id"), ("GET", "/statements/:id/download")),
    "catalog": (("GET", "/catalog"), ("GET", "/catalog/:slug")),
    "inventory": (("GET", "/inventory"),),
    "cart": (("GET", "/cart"), ("POST", "/cart"), ("POST", "/cart/:id/remove")),
    "checkout": (("GET", "/checkout"), ("POST", "/checkout")),
    "orders": (("GET", "/orders"), ("GET", "/orders/:id")),
    "scheduling": (
        ("GET", "/reservations"),
        ("POST", "/reservations"),
        ("POST", "/reservations/:id/cancel"),
    ),
    "lifecycle": (
        ("GET", "/jobs"),
        ("POST", "/jobs"),
        ("GET", "/jobs/:id"),
        ("POST", "/jobs/:id/transition"),
        ("GET", "/rentals"),
        ("POST", "/rentals"),
        ("GET", "/rentals/:id"),
        ("POST", "/rentals/:id/transition"),
    ),
    "documents": (
        ("GET", "/jobs/:id/sheet"),
        ("GET", "/rentals/:id/agreement"),
        ("GET", "/documents"),
        ("GET", "/documents/:id"),
        ("GET", "/documents/:id/download"),
    ),
    "activity": (("GET", "/activity"),),
    "notifications": (("GET", "/notifications"), ("POST", "/notifications/read")),
    "reports": (("GET", "/reports"),),
    "settings": (("GET", "/settings"), ("POST", "/settings")),
}

ROUTE_VIEWS: dict[str, str] = {
    "/dashboard": "dashboard",
    "/catalog": "catalog",
    "/catalog/:slug": "item",
    "/inventory": "inventory",
    "/cart": "cart",
    "/checkout": "checkout",
    "/orders": "orders",
    "/orders/:id": "order",
    "/reservations": "reservations",
    "/jobs": "jobs",
    "/jobs/:id": "job",
    "/rentals": "rentals",
    "/rentals/:id": "rental",
    "/documents": "documents",
    "/documents/:id": "document",
    "/activity": "activity",
    "/notifications": "notifications",
    "/reports": "reports",
    "/settings": "settings",
}


def load_registry(path: Path = module_registry.DEFAULT_REGISTRY) -> dict:
    return module_registry.load_registry(path)


def validate_spec(spec: dict, registry: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["invalid configuration: specification must be an object"]
    modules = {
        module["id"]: module
        for module in registry.get("modules", [])
        if isinstance(module, dict) and isinstance(module.get("id"), str)
    }
    selected = spec.get("modules")
    if not isinstance(selected, list) or not selected:
        return ["invalid configuration: modules must be a non-empty list"]
    chosen: list[dict] = []
    seen: set[str] = set()
    for module_id in selected:
        if module_id in seen:
            errors.append(f"invalid configuration: duplicate module {module_id}")
            continue
        seen.add(module_id)
        module = modules.get(module_id)
        if module is None:
            errors.append(f"unsupported module: {module_id}")
            continue
        chosen.append(module)
        for needed in module.get("requires") or []:
            if needed not in selected:
                errors.append(f"missing dependency: {module_id} requires {needed}")
    errors.extend(_config_errors(chosen, spec.get("config")))
    errors.extend(_route_errors(spec.get("routes"), set(selected)))
    errors.extend(_identity_errors(spec))
    errors.extend(_workflow_errors(spec))
    if access_spec.is_banking(spec):
        errors.extend(compose_banking.errors(spec, registry))
    return errors


def _workflow_errors(spec: dict) -> list[str]:
    workflow = spec.get("workflow")
    if workflow is None:
        return []
    if not isinstance(workflow, dict):
        return ["invalid configuration: workflow must be an object"]
    errors: list[str] = []
    machine = workflow.get("lifecycle_machine", "job")
    if machine not in LIFECYCLE_MACHINES:
        errors.append("invalid configuration: lifecycle machine is not supported")
    copy = workflow.get("copy")
    if copy is not None and not isinstance(copy, dict):
        errors.append("invalid configuration: workflow copy must be an object")
    return errors


def _config_errors(modules: list[dict], config: object) -> list[str]:
    raw = module_registry._config_errors(modules, config)
    return [error if error.startswith("invalid configuration") else f"invalid configuration: {error}" for error in raw]


def _route_errors(routes: object, selected: set[str]) -> list[str]:
    if not isinstance(routes, list) or not routes:
        return ["invalid configuration: routes must be a non-empty list"]
    errors: list[str] = []
    claimed: dict[tuple[str, str], str] = {}
    allowed = {
        (method, path)
        for module_id in selected
        for method, path in MODULE_ROUTES.get(module_id, ())
    }
    for route in routes:
        if not isinstance(route, dict):
            errors.append("invalid configuration: route must be an object")
            continue
        method = route.get("method")
        path = route.get("path")
        owner = route.get("owner")
        if method not in {"GET", "POST"} or not isinstance(path, str) or not path.startswith("/"):
            errors.append("invalid configuration: route needs GET or POST and a path")
            continue
        if owner not in selected:
            errors.append(f"invalid configuration: route owner {owner} is not selected")
            continue
        if (method, path) not in MODULE_ROUTES.get(str(owner), ()):
            errors.append(f"invalid configuration: {owner} does not serve {method} {path}")
            continue
        key = (str(method), str(path))
        previous = claimed.get(key)
        if previous:
            errors.append(f"conflicting route: {method} {path} is owned by {previous} and {owner}")
        else:
            claimed[key] = str(owner)
        if key not in allowed:
            errors.append(f"invalid configuration: {method} {path} is not available")
    return errors


def _identity_errors(spec: dict) -> list[str]:
    errors: list[str] = []
    identity = spec.get("identity")
    branding = spec.get("branding")
    if not isinstance(identity, dict) or not identity.get("product") or not identity.get("home"):
        errors.append("invalid configuration: identity needs a product and a home path")
    if not isinstance(branding, dict) or branding.get("theme") not in THEMES:
        errors.append("invalid configuration: branding theme is not a chassis theme")
    presentation = spec.get("presentation")
    if not isinstance(presentation, str) or not presentation:
        errors.append("invalid configuration: presentation path is required")
    elif not (ROOT / presentation).is_dir():
        errors.append("invalid configuration: presentation directory is missing")
    if not isinstance(spec.get("dataset"), dict):
        errors.append("invalid configuration: dataset must be an object")
    if not isinstance(spec.get("navigation"), list) or not spec.get("navigation"):
        errors.append("invalid configuration: navigation must be a non-empty list")
    return errors


def compose(spec_path: Path, out: Path, *, force: bool = False) -> Path:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    errors = validate_spec(spec, load_registry())
    banking = isinstance(spec, dict) and access_spec.is_banking(spec)
    # Refuse rather than build an application without the access rules its specification asks for.
    if not banking:
        errors.extend(f"unsupported: composition does not apply {name} yet" for name in access_spec.declared(spec))
    presentation = ROOT / str(spec.get("presentation") or "")
    if presentation.is_dir() and not banking:  # the banking application has its own views
        errors.extend(_view_errors(spec, presentation))
    if errors:
        raise ValueError("\n".join(errors))
    if out.exists() and any(out.iterdir()) and not force:
        raise FileExistsError(f"{out} already exists and is not empty")
    if out.exists() and force:
        shutil.rmtree(out)
    if banking:
        return compose_banking.write(spec, out, _dockerfile)
    views = presentation / "views"
    public = presentation / "public"
    (out / "src" / "views").mkdir(parents=True)
    (out / "src" / "slots").mkdir(parents=True)
    (out / "public").mkdir(parents=True)
    (out / "artifacts").mkdir(parents=True)
    shutil.copy2(COMPOSE / "app.js", out / "src" / "app.js")
    shutil.copy2(COMPOSE / "runtime.js", out / "src" / "compose-runtime.js")
    shutil.copy2(COMPOSE / "shared.js", out / "src" / "shared.js")
    (out / "src" / "composition.json").write_text(json.dumps(_runtime_spec(spec), indent=2) + "\n", encoding="utf-8")
    for src in sorted(views.rglob("*")):
        if src.is_file():
            dest = out / "src" / "views" / src.relative_to(views)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    if public.is_dir():
        for src in sorted(public.rglob("*")):
            if src.is_file():
                dest = out / "public" / src.relative_to(public)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
    image = chassis.image_tag()
    (out / "Dockerfile").write_text(_dockerfile(image), encoding="utf-8")
    shutil.copy2(SCAFFOLD / ".dockerignore", out / ".dockerignore")
    identity = spec["identity"]
    (out / "artifacts" / "app-spec.json").write_text(
        json.dumps(
            {
                "generation": "composed",
                "product": identity["product"],
                "home": identity["home"],
                "modules": spec["modules"],
                "fidelity": {"home": identity["home"], "pages": [item["href"] for item in spec["navigation"]]},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return out


def _view_errors(spec: dict, presentation: Path) -> list[str]:
    errors: list[str] = []
    views = presentation / "views"
    if "auth" in (spec.get("modules") or []) and not (views / "landing.ejs").is_file():
        errors.append("invalid configuration: presentation is missing landing.ejs")
    for route in spec.get("routes") or []:
        if not isinstance(route, dict) or route.get("method") != "GET":
            continue
        name = ROUTE_VIEWS.get(str(route.get("path") or ""))
        if name and not (views / f"{name}.ejs").is_file():
            errors.append(f"invalid configuration: presentation is missing {name}.ejs")
    if not (presentation / "public" / "styles.css").is_file():
        errors.append("invalid configuration: presentation is missing styles.css")
    return errors


def _runtime_spec(spec: dict) -> dict:
    return {
        "identity": spec["identity"],
        "branding": spec["branding"],
        "modules": spec["modules"],
        "config": spec.get("config") or {},
        "navigation": spec["navigation"],
        "dataset": spec["dataset"],
        "routes": spec["routes"],
        "workflow": spec.get("workflow") or {},
        "activeReservation": ACTIVE_RESERVATION,
    }


def _dockerfile(image: str) -> str:
    return f"""ARG CHASSIS_IMAGE={image}
FROM ${{CHASSIS_IMAGE}} AS build
# Composed applications have no vulnerability slots, so there is no variant to select.
WORKDIR /lab
COPY src ./src

FROM ${{CHASSIS_IMAGE}}
WORKDIR /lab
COPY --from=build /lab/src ./src
COPY public ./public
RUN rm -rf /chassis/bin && chmod -R a+rX,go-w /lab/src /lab/public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \\
  CMD node -e "require('http').get('http://127.0.0.1:'+process.env.APP_PORT+'/healthz',r=>process.exit(r.statusCode===200?0:1)).on('error',()=>process.exit(1))"
CMD ["/chassis/lib/boot.sh", "node", "/chassis/lib/server.js", "/lab/src/app.js"]
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        compose(args.spec, args.out, force=args.force)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"OK  {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
