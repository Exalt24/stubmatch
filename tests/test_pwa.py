"""The schedule record, the calendar page, and the offline check in a real headless browser."""

import json
import os
import re
import struct
from dataclasses import replace

import pytest
from hypothesis import given, settings

from stubmatch.cli import main
from stubmatch.pwa import ASSETS, WEEKDAYS, build_pwa, render_page, render_service_worker
from stubmatch.records import RecordError, schedule_from_dict, schedule_to_dict
from stubmatch.schedule import parse_schedule

from strategies import schedules


@pytest.fixture
def record(schedule_text):
    return schedule_to_dict(parse_schedule(schedule_text))


# ---- the record --------------------------------------------------------------------------------------------------

def test_the_sample_schedule_survives_a_trip_through_json(schedule_text):
    schedule = parse_schedule(schedule_text)
    again = schedule_from_dict(json.loads(json.dumps(schedule_to_dict(schedule))))
    assert again.trips == schedule.trips and (again.pilot, again.year, again.month) == (schedule.pilot, schedule.year, schedule.month)


@settings(max_examples=150, deadline=None)
@given(schedules())
def test_any_generated_schedule_survives_a_trip_through_json(schedule):
    assert schedule_from_dict(json.loads(json.dumps(schedule_to_dict(schedule)))).trips == schedule.trips


@pytest.mark.parametrize("path,value,needle", [
    (("year",), "2026", "year"),
    (("seat",), "XX", "seat"),
    (("trips", 0, "trip_id"), "T1", "trip_id"),
    (("trips", 0, "start"), "2026-13-40", "start"),
    (("trips", 0, "legs", 0, "dep"), "2460", "dep"),
    (("trips", 0, "legs", 0, "block"), "1.45", "block"),
    (("trips", 0, "legs", 0, "reg"), "N5LK", "reg"),
    (("trips", 0, "block_total"), "9:99", "block_total"),
    (("trips", 0, "tafb"), None, "tafb"),
    (("trips", 0, "premium"), "yes", "premium"),
])
def test_a_bad_field_is_named_in_the_error(record, path, value, needle):
    target = record
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(RecordError) as caught:
        schedule_from_dict(record)
    assert any(needle in p for p in caught.value.problems)


def test_a_record_that_is_valid_in_shape_but_inconsistent_is_refused(record):
    record["trips"][0]["legs"][1]["origin"] = "ZZC"  # the first leg lands in ZZB
    with pytest.raises(RecordError, match="BROKEN_CONNECTION"):
        schedule_from_dict(record)
    record["trips"][0]["legs"][1]["origin"] = "ZZB"
    record["trips"][0]["block_total"] = "9:00"
    with pytest.raises(RecordError, match="BLOCK_TOTAL_MISMATCH"):
        schedule_from_dict(record)


def test_every_problem_is_listed_not_just_the_first(record):
    record["year"], record["seat"] = "x", "ZZ"
    record["trips"][1]["legs"][0]["reg"] = "bad"
    with pytest.raises(RecordError) as caught:
        schedule_from_dict(record)
    assert len(caught.value.problems) >= 3


@pytest.mark.parametrize("junk", [None, [], "text", 5, {}, {"trips": []}])
def test_junk_instead_of_a_record_is_refused(junk):
    with pytest.raises(RecordError):
        schedule_from_dict(junk)


# ---- the page ----------------------------------------------------------------------------------------------------

def test_the_calendar_has_a_cell_per_day_and_a_chip_for_each_day_a_trip_touches(record):
    html = render_page(record)
    assert len(re.findall(r'class="day" data-date=', html)) == 31
    assert html.count('class="dow"') == 7 and all(f'>{d}<' in html for d in WEEKDAYS)
    # TR1002 flies on the 5th and the 6th, TR1006 on the 18th and the 19th: 7 trips, 9 trip-days
    assert len(re.findall(r'<a class="chip', html)) == 9
    assert re.search(r'data-date="2026-03-06"><b>6</b><a class="chip" href="#trip-TR1002"', html)


def test_march_2026_starts_on_a_sunday_so_six_blank_cells_come_first(record):
    html = render_page(record)
    grid = html[html.index('class="grid"'):]
    assert grid.count('class="day blank"') == 6 + 4  # 6 before the 1st, 4 after the 31st (a Tuesday)


def test_every_trip_has_a_details_block_with_registrations_layovers_and_hotels(record):
    html = render_page(record)
    for trip in record["trips"]:
        assert f'id="trip-{trip["trip_id"]}"' in html
        for leg in trip["legs"]:
            assert leg["reg"] in html and leg["flight"] in html
        for lay in trip["layovers"]:
            assert lay["hotel"] in html and f'Layover in {lay["station"]}' in html
    assert "Harbor Inn" in html and "Dune Lodge" in html and "PREMIUM" in html


def test_text_from_the_record_is_escaped(record):
    record["trips"][1]["layovers"][0]["hotel"] = '<script>alert(1)</script> & "Inn"'
    html = render_page(record)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;Inn&quot;" in html


def test_a_trip_that_lands_after_midnight_marks_the_next_day(record):
    leg = record["trips"][0]["legs"][1]
    leg["dep"], leg["arr"], leg["block"] = "2200", "0030", "2:30"
    record["trips"][0]["legs"][0].update(dep="2000", arr="2130", block="1:30")
    record["trips"][0].update(block_total="4:00", tafb="9:00", credit="4:00")
    html = render_page(record)
    assert re.search(r'data-date="2026-03-03"><b>3</b><a class="chip"', html)


def test_an_invalid_record_builds_no_page(record):
    record["trips"][0]["legs"][0]["reg"] = "nope"
    with pytest.raises(RecordError):
        render_page(record)


# ---- the files ---------------------------------------------------------------------------------------------------

def test_the_build_writes_every_file_the_page_needs_and_the_worker_caches_each_one(record, tmp_path):
    written = build_pwa(record, tmp_path)
    assert {p.name for p in written} == {"index.html", "schedule.json", "manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png"}
    worker = (tmp_path / "sw.js").read_text(encoding="utf-8")
    precache = json.loads(re.search(r"const PRECACHE = (\[.*?\]);", worker).group(1))
    for name in precache:
        assert name == "./" or (tmp_path / name).exists(), name
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    manifest = json.loads((tmp_path / "manifest.webmanifest").read_text(encoding="utf-8"))
    referenced = set(re.findall(r'(?:href|src)="([^"#]+)"', html)) | {i["src"] for i in manifest["icons"]} | {"sw.js"}
    assert set(ASSETS) - {"./"} <= set(precache)
    assert referenced - {"sw.js"} <= set(precache), "the page uses a file the worker would not have cached"


def test_the_manifest_can_install_the_page(record, tmp_path):
    build_pwa(record, tmp_path)
    m = json.loads((tmp_path / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["display"] == "standalone" and m["start_url"] == "./" and m["name"] and m["short_name"]
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes


@pytest.mark.parametrize("size", [192, 512])
def test_the_icons_are_real_pngs_of_the_stated_size(record, tmp_path, size):
    build_pwa(record, tmp_path)
    data = (tmp_path / f"icon-{size}.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (size, size)


def test_the_cache_name_changes_when_the_schedule_changes(record, tmp_path):
    build_pwa(record, tmp_path / "a")
    changed = json.loads(json.dumps(record))
    changed["trips"][0]["legs"][0]["reg"] = "N599LK"
    changed["trips"][0]["legs"][1]["reg"] = "N599LK"
    build_pwa(changed, tmp_path / "b")
    name = lambda d: re.search(r"const CACHE = '(.*?)'", (d / "sw.js").read_text(encoding="utf-8")).group(1)
    assert name(tmp_path / "a") != name(tmp_path / "b")
    build_pwa(record, tmp_path / "c")
    assert name(tmp_path / "a") == name(tmp_path / "c")


def test_the_worker_serves_the_cache_first_and_falls_back_to_the_calendar_page():
    worker = render_service_worker("abc")
    assert "caches.match(event.request" in worker and "caches.open(CACHE)" in worker and "self.clients.claim()" in worker
    assert "event.request.mode === 'navigate' ? caches.match('index.html')" in worker


def test_the_pwa_command_builds_from_a_schedule_file(capsys, data, tmp_path):
    code = main(["pwa", str(data / "schedule.txt"), "--out", str(tmp_path / "cal")])
    assert code == 0 and (tmp_path / "cal" / "sw.js").exists() and "wrote 6 files" in capsys.readouterr().out


def test_the_pwa_command_refuses_a_schedule_with_errors(capsys, data, tmp_path, schedule_text):
    bad = tmp_path / "bad.txt"
    bad.write_text(schedule_text.replace("TOTAL BLK 3:30", "TOTAL BLK 9:30"), encoding="utf-8")
    code = main(["pwa", str(bad), "--out", str(tmp_path / "cal")])
    assert code == 2 and not (tmp_path / "cal").exists() and "no calendar was built" in capsys.readouterr().err


# ---- the offline check, in a real browser ------------------------------------------------------------------------

@pytest.mark.browser
def test_the_calendar_loads_with_the_network_off_after_one_visit(record, tmp_path):
    from pwa_check import BrowserUnavailable, run_check

    build_pwa(record, tmp_path / "cal")
    try:
        result = run_check(tmp_path / "cal", tmp_path / "offline.png")
    except BrowserUnavailable as exc:
        if os.environ.get("STUBMATCH_REQUIRE_BROWSER"):
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    assert result["offline_ready_flag"] == "1"
    assert result["navigator_online"] is False
    assert result["reload_trip_sections"] == len(record["trips"]) and result["reload_calendar_cells"] == 31
    assert result["reload_hotels"] == 2 and result["new_tab_has_calendar"] == 31 and result["json_offline"] == len(record["trips"])
    assert result["control_unvisited_file"].startswith("failed")
    assert (tmp_path / "offline.png").stat().st_size > 5000


@pytest.mark.browser
def test_a_worker_that_does_not_cache_the_data_fails_the_offline_fetch(record, tmp_path):
    """The offline test has teeth: take schedule.json out of what the worker caches and the same check must notice."""
    from pwa_check import BrowserUnavailable, run_check

    build_pwa(record, tmp_path / "cal")
    sw = tmp_path / "cal" / "sw.js"
    sw.write_text(sw.read_text(encoding="utf-8").replace('"schedule.json", ', ""), encoding="utf-8")
    try:
        result = run_check(tmp_path / "cal")
    except BrowserUnavailable as exc:
        if os.environ.get("STUBMATCH_REQUIRE_BROWSER"):
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    assert result["json_offline"] != len(record["trips"]) if isinstance(result["json_offline"], int) else True
