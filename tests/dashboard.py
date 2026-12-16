"""Exercise the production Pages build in Chromium. See README for setup."""
import os
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

DIST = Path(__file__).resolve().parents[1] / "dist"
FEED = "https://storage.googleapis.com/rendalen-weather/rendalen/data.json"
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)


class Pages(SimpleHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith("/rendalen/"):
            return self.send_error(404)
        self.path = self.path.removeprefix("/rendalen")
        super().do_GET()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIST, **kwargs)


def sample(value, age):
    return {"latest": value, "latestAt": (NOW - timedelta(seconds=age)).isoformat()}


def check_dashboard(browser, url):
    page = browser.new_page(viewport={"width": 375, "height": 812}, timezone_id="Europe/Oslo")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.clock.install(time=NOW - timedelta(minutes=1))
    page.clock.pause_at(NOW)
    history = [{"timestamp": NOW.isoformat(), "value": -11}]
    feed = {"updatedAt": NOW.isoformat(), "sensors": {
        "ute": {
            "ute_temperature": {"latest": 4, "latestAt": None, "history": history},
            "ute_humidity": sample(65, 1799),
            "module_windstrength": sample(22, 1801),
            "module_windangle": sample(12, -60),
            "ute_battery_percent": None,
        },
        "stua": {"stua_temperature": sample(0, 1800)},
    }}

    def route_request(route):
        if route.request.url == FEED:
            if feed is None:
                return route.fulfill(status=503)
            return route.fulfill(json=feed)
        if urlsplit(route.request.url).hostname == "127.0.0.1":
            return route.continue_()
        route.abort()

    page.route("**/*", route_request)
    page.goto(url)
    cards = page.locator(".sensor-card__temp")
    expect(cards).to_have_text(["—", "—", "0°C"])
    expect(page.locator(".sensor-card__sync").first).to_have_text("Måletid ukjent")
    expect(page.locator(".sensor-card__wind")).to_have_count(0)
    expect(page.locator(".sensor-card__humidity")).to_have_text("65% RH")
    expect(page.locator(".metric-chip__value")).to_have_text(["65%", "—", "—", "—", "—", "—"])
    expect(page.locator(".stats-table__high").first).to_have_text("-11°")
    expect(page.get_by_role("status")).to_contain_text("30 minuttene")
    page.clock.fast_forward(1)
    expect(cards).to_have_text(["—", "—", "—"])
    page.clock.fast_forward(1000)
    expect(page.locator(".sensor-card__humidity")).to_have_count(0)
    expect(page.locator(".metric-chip__value").first).to_have_text("—")

    # A failed refresh cannot revive a sample or clear history. A new good one recovers.
    feed = None
    page.clock.fast_forward(300_000)
    expect(page.get_by_role("status")).to_contain_text("Kunne ikke hente")
    expect(page.locator(".stats-table__high").first).to_have_text("-11°")
    feed = {"updatedAt": NOW.isoformat(), "sensors": {
        "ute": None, "stua": {"stua_temperature": sample(-7.4, 60), "stua_co2": sample(398, 60)},
    }}
    page.clock.fast_forward(300_000)
    expect(cards).to_have_text(["—", "—", "-7.4°C"])
    expect(page.get_by_role("status")).not_to_contain_text("Kunne ikke hente")
    page.get_by_role("button", name="Stua").click()
    expect(page.locator(".metric-chip__value").first).to_have_text("398 ppm")
    assert not errors, errors
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.close()


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Pages) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        try:
            check_dashboard(browser, f"http://127.0.0.1:{server.server_port}/rendalen/")
            print("Production dashboard checks passed")
        finally:
            browser.close()
            server.shutdown()
