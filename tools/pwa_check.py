"""Prove the calendar works offline: load it once over http, switch the browser offline, reload and read the page.

    python tools/pwa_check.py --shot docs/offline-calendar.png

Steps (headless Chromium through Playwright):
 1. serve a freshly built calendar folder on localhost and open it; poll until the service worker reports the files cached;
 2. switch the browser context to offline;
 3. reload the page, open the page in a new tab, and fetch schedule.json: all three must work;
 4. as a control, fetch a file that was never cached: that must fail, which shows the context really is offline
    (a never-visited page address is answered with the cached calendar by design, so it is not a fair control);
 5. optionally save a screenshot of the offline page.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import socketserver
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


class BrowserUnavailable(RuntimeError):
    pass


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(folder: Path):
    handler = functools.partial(_Quiet, directory=str(folder))
    server = socketserver.TCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def launch(playwright):
    errors = []
    for options in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as exc:  # the browser is not installed: try the next one
            errors.append(str(exc).splitlines()[0])
    raise BrowserUnavailable("no headless Chromium, Edge or Chrome could be started: " + "; ".join(errors))


def wait_until_cached(page, seconds: float = 8.0) -> str:
    """Poll in 250 ms steps; return what the page says. The caller reads the answer, nothing is assumed."""
    state = "none"
    for _ in range(int(seconds / 0.25)):
        state = page.evaluate("document.documentElement.dataset.offlineReady || 'pending'")
        if state != "pending":
            return state
        page.wait_for_timeout(250)
    return state


def run_check(folder: Path, shot: Path | None = None) -> dict:
    from playwright.sync_api import sync_playwright

    result: dict = {}
    server = serve(folder)
    base = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        with sync_playwright() as pw:
            browser = launch(pw)
            try:
                context = browser.new_context(viewport={"width": 1000, "height": 1100})
                page = context.new_page()
                page.goto(base)
                result["offline_ready_flag"] = wait_until_cached(page)
                result["online_title"] = page.title()
                result["cached"] = page.evaluate("caches.keys().then(async k => (await (await caches.open(k[0])).keys()).map(r => new URL(r.url).pathname))")
                context.set_offline(True)
                result["navigator_online"] = page.evaluate("navigator.onLine")
                page.reload()
                result["reload_title"] = page.title()
                result["reload_trip_sections"] = page.locator("section.trip").count()
                result["reload_calendar_cells"] = page.locator(".day[data-date]").count()
                result["reload_hotels"] = page.locator("p.lay").count()
                second = context.new_page()
                second.goto(base)
                result["new_tab_has_calendar"] = second.locator(".day[data-date]").count()
                second.close()
                result["json_offline"] = page.evaluate("fetch('schedule.json').then(r => r.json()).then(j => j.trips.length)")
                result["control_unvisited_file"] = page.evaluate(
                    "fetch('never-visited.json').then(r => 'answered: ' + r.status, e => 'failed as it should: ' + e.message)")
                page.goto(base)
                if shot:
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot), full_page=False)
                    result["screenshot"] = str(shot)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
    return result


def main() -> int:
    from stubmatch.pwa import build_pwa
    from stubmatch.records import schedule_to_dict
    from stubmatch.schedule import parse_schedule

    parser = argparse.ArgumentParser()
    parser.add_argument("--shot", type=Path)
    args = parser.parse_args()
    record = schedule_to_dict(parse_schedule((ROOT / "data" / "schedule.txt").read_text(encoding="utf-8")))
    with tempfile.TemporaryDirectory(prefix="stubmatch-pwa-") as tmp:
        build_pwa(record, tmp)
        result = run_check(Path(tmp), args.shot)
    for key, value in result.items():
        print(f"{key}: {value}")
    ok = (result["offline_ready_flag"] == "1" and result["reload_trip_sections"] == len(record["trips"])
          and result["json_offline"] == len(record["trips"]) and result["control_unvisited_file"].startswith("failed")
          and result["navigator_online"] is False)
    print("OFFLINE CHECK:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
