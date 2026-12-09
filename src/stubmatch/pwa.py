"""An offline calendar: a static page, web manifest and service worker built from the schedule record.

`build_pwa(record, out_dir)` writes six small files (index.html, schedule.json, manifest.webmanifest, sw.js and two icons).
The page is plain HTML and CSS with no framework and no network call: a month grid, a details block for each trip with
its legs, aircraft registrations, layovers and hotels, and a list of layovers. A service worker caches the files on the
first visit, so after one visit the page loads with the network off. The cache name carries a hash of the files, so a
rebuilt calendar replaces the old copy instead of mixing with it.

Everything shown comes from the record (see records.py), and every value is HTML-escaped on the way in.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import struct
import zlib
from datetime import date, timedelta
from html import escape
from pathlib import Path

from .records import schedule_from_dict

ASSETS = ("./", "index.html", "schedule.json", "manifest.webmanifest", "icon-192.png", "icon-512.png")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

CSS = """
:root{--ink:#14202e;--muted:#5a6878;--line:#d5dce4;--bg:#f6f8fa;--accent:#1f5fa8;--prem:#a85a1f}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;color:var(--ink);background:var(--bg)}
header,main{max-width:1000px;margin:0 auto;padding:12px 16px}h1{font-size:1.3rem;margin:.2rem 0}h2{font-size:1.05rem;margin:1.4rem 0 .4rem}
.sub{color:var(--muted);margin:0}.status{font-size:.85rem;color:var(--muted)}html[data-offline-ready="1"] .status::after{content:" Saved for offline use."}
.grid{display:grid;grid-template-columns:repeat(7,1fr);gap:1px;background:var(--line);border:1px solid var(--line)}
.dow{background:#e9eef3;padding:4px;text-align:center;font-size:.8rem;color:var(--muted)}
.day{background:#fff;min-height:74px;padding:3px 4px;font-size:.8rem}.day.blank{background:var(--bg)}.day b{color:var(--muted)}
.chip{display:block;margin:2px 0;padding:1px 4px;border-radius:3px;background:var(--accent);color:#fff;text-decoration:none;font-size:.75rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chip.prem{background:var(--prem)}
section.trip{background:#fff;border:1px solid var(--line);border-radius:6px;padding:8px 12px;margin:10px 0}section.trip:target{outline:2px solid var(--accent)}
section.trip h3{margin:.1rem 0;font-size:1rem}table{border-collapse:collapse;width:100%;font-size:.85rem}th,td{text-align:left;padding:3px 6px;border-bottom:1px solid var(--line)}
th{color:var(--muted);font-weight:600}.tag{font-size:.7rem;background:var(--prem);color:#fff;border-radius:3px;padding:0 4px;margin-left:6px}
.lay{margin:.3rem 0 0;color:var(--muted);font-size:.85rem}
@media(max-width:560px){.day{min-height:54px;font-size:.7rem}.chip{font-size:.62rem}}
"""

SCRIPT = """
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js').then(function () { return navigator.serviceWorker.ready; })
    .then(function () { document.documentElement.dataset.offlineReady = '1'; })
    .catch(function () { document.documentElement.dataset.offlineReady = '0'; });
}
"""


def _clock(text: str) -> str:
    return f"{text[:2]}:{text[2:]}"


def _trip_days(trip: dict) -> list[date]:
    first = date.fromisoformat(trip["legs"][0]["date"])
    last = date.fromisoformat(trip["legs"][-1]["date"])
    last_leg = trip["legs"][-1]
    if int(last_leg["arr"]) < int(last_leg["dep"]):
        last += timedelta(days=1)  # lands after midnight
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def render_page(record: dict) -> str:
    """The calendar page for a record. The record is validated first, so a malformed one raises RecordError."""
    schedule_from_dict(record)
    year, month = record["year"], record["month"]
    by_day: dict[date, list[dict]] = {}
    for trip in record["trips"]:
        for day in _trip_days(trip):
            by_day.setdefault(day, []).append(trip)
    cells = [f'<div class="dow">{d}</div>' for d in WEEKDAYS]
    first_weekday, days_in_month = calendar.monthrange(year, month)
    cells += ['<div class="day blank"></div>'] * first_weekday
    for number in range(1, days_in_month + 1):
        day = date(year, month, number)
        chips = "".join(
            f'<a class="chip{" prem" if t["premium"] else ""}" href="#trip-{escape(t["trip_id"])}" title="{escape(t["trip_id"])}">{escape(t["trip_id"])}'
            f'{" " + _clock(t["legs"][0]["dep"]) if t["legs"][0]["date"] == day.isoformat() else ""}</a>'
            for t in by_day.get(day, [])
        )
        cells.append(f'<div class="day" data-date="{day.isoformat()}"><b>{number}</b>{chips}</div>')
    cells += ['<div class="day blank"></div>'] * ((7 - (first_weekday + days_in_month) % 7) % 7)
    details = []
    for trip in record["trips"]:
        rows = "".join(
            f'<tr><td>{escape(l["flight"])}</td><td>{escape(l["origin"])} to {escape(l["dest"])}</td><td>{escape(l["date"])}</td>'
            f'<td>{_clock(l["dep"])} to {_clock(l["arr"])}</td><td>{escape(l["block"])}</td><td>{escape(l["reg"])}</td></tr>'
            for l in trip["legs"]
        )
        lay = "".join(f'<p class="lay">Layover in {escape(v["station"])}, {escape(v["duration"])}, hotel {escape(v["hotel"])}</p>' for v in trip["layovers"])
        totals = f'Block {escape(trip["block_total"])}' + (f', credit {escape(trip["credit"])}' if trip["credit"] else "") + f', time away {escape(trip["tafb"])}'
        details.append(
            f'<section class="trip" id="trip-{escape(trip["trip_id"])}"><h3>{escape(trip["trip_id"])} from {escape(trip["legs"][0]["date"])}'
            f'{"<span class=tag>PREMIUM</span>" if trip["premium"] else ""}</h3>'
            f'<table><thead><tr><th>Flight</th><th>Route</th><th>Date</th><th>Times (local)</th><th>Block</th><th>Aircraft</th></tr></thead><tbody>{rows}</tbody></table>'
            f'{lay}<p class="sub">{totals}</p></section>'
        )
    hotels = "".join(
        f'<li>{escape(t["trip_id"])}: {escape(v["station"])}, {escape(v["hotel"])}, {escape(v["duration"])}</li>' for t in record["trips"] for v in t["layovers"]
    ) or "<li>No layovers this month</li>"
    title = f'{calendar.month_name[month]} {year}, pilot {escape(record["pilot"])}'
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title}</title><link rel="manifest" href="manifest.webmanifest"><meta name="theme-color" content="#1f5fa8">'
        f'<link rel="icon" href="icon-192.png"><style>{CSS}</style></head><body>'
        f'<header><h1>{title}</h1><p class="sub">Base {escape(record["base"])}, {escape(record["seat"])} on {escape(record["fleet"])}. Invented sample data.</p>'
        '<p class="status">Offline calendar.</p></header><main>'
        f'<div class="grid" role="grid" aria-label="{title}">{"".join(cells)}</div>'
        f'<h2>Trips</h2>{"".join(details)}<h2>Layovers and hotels</h2><ul>{hotels}</ul></main><script>{SCRIPT}</script></body></html>'
    )


def _png(size: int, background=(31, 95, 168), foreground=(255, 255, 255)) -> bytes:
    """A flat square icon (a calendar sheet with a header band), written with the standard library only."""
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            inside_sheet = size * 0.2 <= x < size * 0.8 and size * 0.25 <= y < size * 0.8
            band = inside_sheet and y < size * 0.4
            dot = inside_sheet and not band and (int((x - size * 0.2) / (size * 0.6) * 4) + int((y - size * 0.4) / (size * 0.4) * 3)) % 2 == 0
            row += bytes(background if (band or not inside_sheet or dot) else foreground)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def render_manifest(record: dict) -> str:
    return json.dumps({
        "name": f"Pilot calendar {record['year']}-{record['month']:02d}", "short_name": "Pilot calendar",
        "start_url": "./", "scope": "./", "display": "standalone", "background_color": "#f6f8fa", "theme_color": "#1f5fa8",
        "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}],
    }, indent=2)


def render_service_worker(version: str, assets=ASSETS) -> str:
    return f"""// Cache-first service worker. The cache name carries a hash of the files, so a rebuilt calendar replaces the old copy.
const CACHE = 'stubmatch-{version}';
const PRECACHE = {json.dumps(list(assets))};
self.addEventListener('install', (event) => {{
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)).then(() => self.skipWaiting()));
}});
self.addEventListener('activate', (event) => {{
  event.waitUntil(caches.keys().then((names) => Promise.all(names.filter((n) => n !== CACHE).map((n) => caches.delete(n)))).then(() => self.clients.claim()));
}});
self.addEventListener('fetch', (event) => {{
  if (event.request.method !== 'GET') return;
  event.respondWith(caches.match(event.request, {{ ignoreSearch: true }}).then((hit) => {{
    if (hit) return hit;
    return fetch(event.request).catch(() => (event.request.mode === 'navigate' ? caches.match('index.html') : Response.error()));
  }}));
}});
"""


def build_pwa(record: dict, out_dir: str | Path) -> list[Path]:
    """Write the calendar into out_dir and return the files written."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "index.html": render_page(record).encode("utf-8"),
        "schedule.json": (json.dumps(record, indent=2) + "\n").encode("utf-8"),
        "manifest.webmanifest": render_manifest(record).encode("utf-8"),
        "icon-192.png": _png(192),
        "icon-512.png": _png(512),
    }
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + files[name])
    files["sw.js"] = render_service_worker(digest.hexdigest()[:12]).encode("utf-8")
    written = []
    for name, body in files.items():
        (out / name).write_bytes(body)
        written.append(out / name)
    return written
