#!/usr/bin/env python3
"""Functional check for a composed application produced from a planned specification.

The lab must already be running. The check follows the modules and routes in the
specification. It does not replace the Reed, Atlas or Haven gates.

  scripts/check_planned.py --url http://127.0.0.1:3201 --spec runs/planned/example/spec.json --out artifacts/planned
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_fidelity  # noqa: E402


def _rgb(value: str) -> tuple[int, int, int] | None:
    text = value.strip().lower()
    if text.startswith("rgb"):
        parts = text[text.find("(") + 1 : text.find(")")].split(",")
        if len(parts) >= 3:
            return tuple(int(float(part)) for part in parts[:3])  # type: ignore[return-value]
    return None


def _contrast_ok(foreground: str, background: str) -> bool:
    front = _rgb(foreground)
    back = _rgb(background)
    if front is None or back is None:
        return False

    def channel(value: int) -> float:
        scaled = value / 255
        return scaled / 12.92 if scaled <= 0.04045 else ((scaled + 0.055) / 1.055) ** 2.4

    def luminance(color: tuple[int, int, int]) -> float:
        red, green, blue = (channel(part) for part in color)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    lighter = max(luminance(front), luminance(back))
    darker = min(luminance(front), luminance(back))
    return (lighter + 0.05) / (darker + 0.05) >= 4.5


def run(url: str, spec: dict, out: Path) -> dict:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    shots = out / "screenshots"
    shots.mkdir(exist_ok=True)
    failures: list[str] = []
    ran: list[str] = []
    started = time.monotonic()
    modules = set(spec.get("modules") or [])
    pages = [item["href"] for item in spec.get("navigation") or [] if isinstance(item, dict) and item.get("href")]
    routes = {
        route.get("path")
        for route in spec.get("routes") or []
        if isinstance(route, dict) and route.get("method") == "GET"
    }

    def check(name: str, ok: bool) -> None:
        ran.append(name)
        if not ok:
            failures.append(name)

    launch = {"headless": True}
    chrome = check_fidelity.chrome_path()
    if chrome:
        launch["executable_path"] = chrome

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**launch)
        desktop = browser.new_page(viewport={"width": 1280, "height": 800})
        mobile = browser.new_page(viewport={"width": 390, "height": 844})

        def visit(page, path: str):
            response = page.goto(url.rstrip("/") + path, wait_until="networkidle")
            check(f"{path} responds", response is not None and response.ok)
            return response

        visit(desktop, "/")
        landing = desktop.content()
        branding = spec.get("branding") if isinstance(spec.get("branding"), dict) else {}
        if "catalog" in modules:
            check("commerce landing uses the reference storefront", "shop-hero" in landing and "shop-featured" in landing)
            products = ((spec.get("dataset") or {}).get("products") or []) if isinstance(spec.get("dataset"), dict) else []
            featured_floor = 6 if len(products) >= 24 else 3
            check("commerce landing shows featured products", desktop.locator(".shop-featured .shop-card").count() >= featured_floor)
            check("commerce landing shows product images", desktop.locator(".shop-featured img").count() >= featured_floor)
            check("commerce landing lists categories", desktop.locator(".shop-categories").count() >= 1)
            check("commerce landing does not use an empty hero banner", desktop.locator(".shop-hero__banner").count() == 0)
            featured_srcs = desktop.locator(".shop-featured img").evaluate_all("els => els.map(el => el.getAttribute('src') || '')")
            check("commerce landing does not use only the shared mark", any(src.startswith("/media/") for src in featured_srcs))
            check("commerce landing product images differ", len(set(featured_srcs)) >= featured_floor)
            brand_color = desktop.locator(".brand").evaluate("el => getComputedStyle(el).color")
            bar_color = desktop.locator(".topbar").evaluate("el => getComputedStyle(el).backgroundColor")
            check("commerce header branding has readable contrast", _contrast_ok(brand_color, bar_color))
            wordmark = desktop.locator(".shop-hero img").first.bounding_box()
            check("commerce wordmark stays within the header scale", bool(wordmark) and wordmark["width"] <= 280)
        if branding.get("family") == "healthcare":
            check("healthcare landing uses the reference family", "care-hero" in landing)
            check("healthcare landing shows family media", desktop.locator("img[src*='-banner.svg']").count() >= 1)
        if branding.get("family") == "banking":
            body_class = desktop.locator("body").get_attribute("class") or ""
            check("banking landing uses the reference family", "family-banking" in body_class)
        desktop.screenshot(path=str(shots / "landing-desktop.png"), full_page=True)
        visit(mobile, "/")
        mobile.screenshot(path=str(shots / "landing-mobile.png"), full_page=True)

        stamp = int(time.time())
        email = f"planner-{stamp}@example.test"
        desktop.goto(url.rstrip("/") + "/register", wait_until="networkidle")
        desktop.fill("#email", email)
        desktop.fill("#password", "fidelity-pass-1")
        desktop.fill("input[name=company]", "Planned Account")
        desktop.fill("input[name=name]", "Avery Chen")
        desktop.click("button[type=submit]")
        desktop.wait_for_url("**/dashboard")
        mobile.goto(url.rstrip("/") + "/login", wait_until="networkidle")
        mobile.fill("#email", email)
        mobile.fill("#password", "fidelity-pass-1")
        mobile.click("button[type=submit]")
        mobile.wait_for_url("**/dashboard")

        product = spec["identity"]["product"]
        for path in pages:
            visit(desktop, path)
            body = desktop.content()
            check(f"{path} has a heading", "<h1>" in body)
            check(f"{path} names the application", product in body)
            check(f"{path} has no placeholder", "lorem" not in body.lower() and "TODO" not in body)
            check(f"{path} does not expose a flag", "FLAG{" not in body)
            if "catalog" not in modules:
                check(f"{path} omits commerce navigation", "/cart" not in body and "/catalog" not in body)
            if path == "/catalog":
                products = ((spec.get("dataset") or {}).get("products") or []) if isinstance(spec.get("dataset"), dict) else []
                card_floor = 6 if len(products) >= 24 else 3
                check("catalog shows a full first page of products", desktop.locator(".shop-card").count() >= card_floor)
                check("catalog uses the storefront toolbar", desktop.locator(".shop-toolbar").count() == 1)
                nav_color = desktop.locator(".shop-nav a").first.evaluate("el => getComputedStyle(el).color")
                nav_bar = desktop.locator(".shop-nav").evaluate("el => getComputedStyle(el).backgroundColor")
                check("catalog navigation has readable contrast", _contrast_ok(nav_color, nav_bar))
                heading = desktop.locator("h1").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
                check("catalog heading keeps the storefront hierarchy", heading >= 26)
            desktop.screenshot(path=str(shots / (path.strip("/").replace("/", "-") + "-desktop.png")), full_page=True)
            visit(mobile, path)
            mobile.screenshot(path=str(shots / (path.strip("/").replace("/", "-") + "-mobile.png")), full_page=True)
            overflow = mobile.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
            check(f"{path} fits the mobile viewport", not overflow)

        for omitted in ("/catalog", "/cart", "/inventory", "/checkout", "/orders", "/reservations", "/jobs", "/rentals", "/documents"):
            if omitted not in routes:
                response = desktop.goto(url.rstrip("/") + omitted, wait_until="networkidle")
                check(f"{omitted} is omitted", response is not None and response.status == 404)

        other = browser.new_page(viewport={"width": 1280, "height": 800})
        other.goto(url.rstrip("/") + "/register", wait_until="networkidle")
        other.fill("#email", f"other-{stamp}@example.test")
        other.fill("#password", "fidelity-pass-1")
        other.fill("input[name=company]", "Other Account")
        other.fill("input[name=name]", "Blair Ng")
        other.click("button[type=submit]")
        other.wait_for_url("**/dashboard")

        paper_href = None
        if "/reservations" in routes:
            desktop.goto(url.rstrip("/") + "/reservations", wait_until="networkidle")
            slot = desktop.locator("#slot_id option").first.get_attribute("value")
            label = desktop.locator("#slot_id option").first.inner_text()
            desktop.select_option("#slot_id", slot)
            desktop.click("button:has-text('Reserve time')")
            desktop.wait_for_url("**/reservations")
            check("reservation reference is listed", "RS-" in desktop.content())
            other.goto(url.rstrip("/") + "/reservations", wait_until="networkidle")
            check("a reserved time is closed to another account", label not in other.locator("#slot_id option").all_inner_texts())
            refused = other.request.post(url.rstrip("/") + "/reservations", form={"slot_id": slot, "notes": "conflict"})
            check("a second reservation of the same time is refused", "already reserved" in refused.text())
            desktop.goto(url.rstrip("/") + "/reservations", wait_until="networkidle")
            desktop.locator("button:has-text('Cancel')").first.click()
            desktop.wait_for_url("**/reservations")
            check("cancelling releases the reservation", "cancelled" in desktop.content())
            desktop.goto(url.rstrip("/") + "/reservations", wait_until="networkidle")
            desktop.select_option("#slot_id", desktop.locator("#slot_id option").first.get_attribute("value"))
            desktop.click("button:has-text('Reserve time')")
            desktop.wait_for_url("**/reservations")

        if "/jobs" in routes:
            desktop.goto(url.rstrip("/") + "/jobs", wait_until="networkidle")
            desktop.fill("#title", "Bench repair")
            desktop.click("button:has-text('Open job')")
            desktop.wait_for_url("**/jobs/*")
            job_url = desktop.url
            check("job opens queued", "queued" in desktop.content())
            illegal = desktop.request.post(job_url.rstrip("/") + "/transition", form={"status": "ready"})
            check("an illegal job transition is refused", "not allowed" in illegal.text())
            desktop.goto(job_url, wait_until="networkidle")
            desktop.select_option("#status", "in_progress")
            desktop.click("button:has-text('Update job')")
            desktop.wait_for_load_state("networkidle")
            check("job can move to in progress", "in_progress" in desktop.content())

        if "/rentals" in routes:
            desktop.goto(url.rstrip("/") + "/rentals", wait_until="networkidle")
            desktop.fill("#title", "Yard dispatch")
            desktop.click("button:has-text('Open rental')")
            desktop.wait_for_url("**/rentals/*")
            rental_url = desktop.url
            check("rental opens requested", "requested" in desktop.content())
            illegal = desktop.request.post(rental_url.rstrip("/") + "/transition", form={"status": "dispatched"})
            check("an illegal rental transition is refused", "not allowed" in illegal.text())
            desktop.goto(rental_url, wait_until="networkidle")
            desktop.select_option("#status", "confirmed")
            desktop.click("button:has-text('Update rental')")
            desktop.wait_for_load_state("networkidle")
            check("rental can move to confirmed", "confirmed" in desktop.content())

        if "/documents" in routes:
            desktop.goto(url.rstrip("/") + "/documents", wait_until="networkidle")
            paper_href = desktop.locator("a[href^='/documents/']").first.get_attribute("href")
            paper = desktop.request.get(url.rstrip("/") + paper_href + "/download")
            check("account document downloads", paper.ok and "Reference " in paper.text())
            other_paper = other.request.get(url.rstrip("/") + paper_href + "/download")
            check("another account cannot download the first account document", other_paper.status == 404)

        if "catalog" in modules and "/catalog" in routes:
            desktop.goto(url.rstrip("/") + "/catalog", wait_until="networkidle")
            check("commerce catalog uses product cards", desktop.locator(".shop-card").count() >= 3)
            check("commerce catalog shows product images", desktop.locator(".shop-card img").count() >= 3)
            catalog_srcs = desktop.locator(".shop-card img").evaluate_all("els => els.map(el => el.getAttribute('src') || '')")
            check("commerce catalog uses reference product media", sum(src.startswith("/media/") for src in catalog_srcs) >= 3)
            products = (spec.get("dataset") or {}).get("products") or []
            chosen = next((row for row in products if isinstance(row, dict) and int(row.get("stock") or 0) > 0), None)
            check("catalog dataset has a stocked item", chosen is not None)
            if chosen and "cart" in modules and "/cart" in routes:
                desktop.goto(url.rstrip("/") + "/catalog/" + chosen["slug"], wait_until="networkidle")
                desktop.fill("#qty", "1")
                desktop.click("button:has-text('Add to cart')")
                desktop.wait_for_url("**/cart")
                check("cart lists the chosen item", chosen["name"] in desktop.content())
                if "checkout" in modules and "/checkout" in routes:
                    desktop.goto(url.rstrip("/") + "/checkout", wait_until="networkidle")
                    desktop.fill("#recipient", "Avery Chen")
                    desktop.click("button:has-text('Place order')")
                    desktop.wait_for_url("**/orders/*")
                    order_url = desktop.url
                    check("checkout writes an order", chosen["name"] in desktop.content())
                    hidden = other.goto(order_url, wait_until="networkidle")
                    check("another account cannot open the first account order", hidden is not None and hidden.status == 404)
                    if "inventory" in modules and "/inventory" in routes:
                        desktop.goto(url.rstrip("/") + "/inventory", wait_until="networkidle")
                        remaining = desktop.locator("tr", has_text=chosen["name"]).locator("td").last.inner_text().strip()
                        check("checkout decrements shared stock", remaining == str(int(chosen["stock"]) - 1))

        if "settings" in modules and "/settings" in routes:
            desktop.goto(url.rstrip("/") + "/settings", wait_until="networkidle")
            desktop.fill("#display_name", "Avery Planned")
            desktop.click("button:has-text('Save account')")
            desktop.wait_for_url("**/settings?saved=1")
            desktop.goto(url.rstrip("/") + "/dashboard", wait_until="networkidle")
            check("profile name persists on the home page", "Avery Planned" in desktop.content())

        if "reports" in modules and "/reports" in routes:
            desktop.goto(url.rstrip("/") + "/reports", wait_until="networkidle")
            if desktop.locator("svg.bar-chart").count():
                check("reports chart has no inline style", "style=" not in desktop.locator("svg.bar-chart").evaluate("el => el.outerHTML"))

        anonymous = browser.new_page()
        wall = anonymous.goto(url.rstrip("/") + "/dashboard", wait_until="networkidle")
        check("anonymous home redirects to sign-in", "/login" in anonymous.url)
        check("anonymous home is not a server error", wall is not None and wall.status < 500)
        browser.close()

    report = {
        "passed": not failures,
        "checks": len(ran),
        "failures": failures,
        "seconds": round(time.monotonic() - started, 2),
        "screenshots": sorted(path.name for path in shots.glob("*.png")),
    }
    (out / "fidelity.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    report = run(args.url, spec, args.out)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
