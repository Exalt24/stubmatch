"""Reading pictures: the sorting rules need no engine, the end-to-end tests run Tesseract on pictures made here."""

import json

import pytest

from stubmatch.cli import main
from stubmatch.documents import load_document
from stubmatch.ocr import DEFAULT_MIN_CONFIDENCE, OcrUnavailable, classify_lines, fits_a_known_layout, read_image
from stubmatch.schedule import UNREADABLE_LINE, parse_schedule
from stubmatch.statement import parse_statement

LEG = "LK211 ZZA ZZC 05MAR 0700 0930 BLK 2:30 REG N502LK"


# ---- sorting rules: no OCR engine needed -------------------------------------------------------------------------

def test_a_line_below_the_threshold_goes_to_review_and_is_not_guessed():
    result = classify_lines([(LEG, 69.9)], min_confidence=70)
    assert result.text.strip() == UNREADABLE_LINE
    assert len(result.review) == 1 and result.review[0].confidence == 69.9 and "confidence below 70" in result.review[0].reason


def test_a_line_at_the_threshold_passes():
    result = classify_lines([(LEG, 70.0)], min_confidence=70)
    assert result.text.strip() == LEG and result.review == ()


def test_confidence_sets_the_cut_not_the_content():
    for threshold, kept in ((50, True), (95, False)):
        result = classify_lines([(LEG, 90.0)], min_confidence=threshold)
        assert (result.text.strip() == LEG) is kept and bool(result.review) is not kept


def test_a_confident_line_that_fits_no_layout_goes_to_review_too():
    result = classify_lines([("LK211 ZZA ZZC 05MAR 0700 BLK 2:30 REG N502LK", 99.0)])
    assert result.text.strip() == UNREADABLE_LINE
    assert "does not fit any known line layout" in result.review[0].reason


def test_a_repair_is_listed_not_silent():
    result = classify_lines([("LK211 ZZA ZZC O5MAR 0700 0930 BLK 2:30 REG N502LK", 90.0)])
    assert result.text.strip() == LEG
    assert [str(c) for c in result.corrections] == ["line 1: 'LK211 ZZA ZZC O5MAR 0700 0930 BLK 2:30 REG N502LK' read as 'LK211 ZZA ZZC 05MAR 0700 0930 BLK 2:30 REG N502LK'"]


def test_row_numbers_stay_aligned_with_the_picture_lines():
    result = classify_lines([("PILOT 0001 BASE ZZA SEAT CA FLEET X50 MONTH 2026-03", 95), ("garbage", 20), (LEG, 95)])
    assert result.text.splitlines()[1] == UNREADABLE_LINE and result.text.splitlines()[2] == LEG
    assert result.review[0].line == 2


def test_layout_check_accepts_every_sample_line_and_rejects_prose():
    for line in (l for l in open_sample("schedule.txt").splitlines() + open_sample("statement.txt").splitlines() if l.strip()):
        assert fits_a_known_layout(line), line
    assert not fits_a_known_layout("Dear pilot, your pay is attached")


def open_sample(name):
    from conftest import DATA

    return (DATA / name).read_text(encoding="utf-8")


def test_a_trip_with_an_unread_line_inside_is_an_error_not_a_quiet_gap():
    text = open_sample("schedule.txt").replace("LK212 ZZC ZZD 05MAR 1030 1215 BLK 1:45 REG N502LK", UNREADABLE_LINE)
    schedule = parse_schedule(text)
    codes = {(i.code, i.severity) for i in schedule.issues}
    assert ("TRIP_HAS_UNREADABLE_LINE", "error") in codes and ("UNREADABLE_LINE", "warning") in codes
    assert any("TR1002" in i.message for i in schedule.issues if i.code == "TRIP_HAS_UNREADABLE_LINE")


def test_a_lost_trip_header_marks_the_trip_before_it_because_its_legs_would_merge():
    text = open_sample("schedule.txt").replace("TRIP TR1003  START 09MAR", UNREADABLE_LINE)
    schedule = parse_schedule(text)
    assert any(i.code == "TRIP_HAS_UNREADABLE_LINE" and "TR1002" in i.message for i in schedule.issues)


def test_an_unread_statement_line_breaks_the_statement_total_check():
    text = open_sample("statement_clean.txt").replace("1 PAY TR1001 4:00 210.00 840.00", UNREADABLE_LINE)
    codes = {i.code for i in parse_statement(text).issues}
    assert {"UNREADABLE_LINE", "STATEMENT_TOTAL_MISMATCH"} <= codes


def test_without_the_engine_an_image_is_refused_with_the_install_hint(monkeypatch, tmp_path):
    import stubmatch.ocr as ocr

    monkeypatch.setattr(ocr, "find_tesseract", lambda: None)
    with pytest.raises(OcrUnavailable, match="Tesseract"):
        read_image(tmp_path / "x.png")


# ---- end to end: pictures made with Pillow, read by Tesseract ----------------------------------------------------

@pytest.fixture(scope="module")
def pictures(tmp_path_factory, require_ocr):
    from ocr_measure import render_text_image

    out = tmp_path_factory.mktemp("pictures")
    made = {}
    for kind, name in (("schedule", "schedule.txt"), ("statement", "statement.txt")):
        for size in (16, 24):
            path = out / f"{kind}_{size}.png"
            render_text_image(open_sample(name), size, seed=11).save(path)
            made[(kind, size)] = path
    return made


@pytest.mark.parametrize("size", [16, 24])
def test_a_schedule_picture_gives_back_most_trips_and_none_wrong_without_a_warning(pictures, size):
    from ocr_measure import measure_schedule
    from stubmatch.ocr import ocr_lines
    from PIL import Image

    found = ocr_lines(Image.open(pictures[("schedule", size)]))
    tally = measure_schedule(found, open_sample("schedule.txt"), DEFAULT_MIN_CONFIDENCE, f"schedule-{size}")
    assert tally.silent == 0, tally.failures
    assert tally.exact >= 5 and tally.exact + tally.told == tally.total  # 5 of 7 is a floor below what was measured


@pytest.mark.parametrize("size", [16, 24])
def test_a_statement_picture_gives_back_most_lines_and_none_wrong_without_a_warning(pictures, size):
    from ocr_measure import measure_statement
    from stubmatch.ocr import ocr_lines
    from PIL import Image

    found = ocr_lines(Image.open(pictures[("statement", size)]))
    tally = measure_statement(found, open_sample("statement.txt"), DEFAULT_MIN_CONFIDENCE, f"statement-{size}")
    assert tally.silent == 0, tally.failures
    assert tally.exact >= 11  # 11 of 13


def test_a_clean_statement_picture_that_reads_fully_audits_to_the_same_net_as_the_text(pictures, capsys, data):
    """The end of the road: a picture in, the same flags out, whenever every line was read."""
    code = main(["audit", "--schedule", str(data / "schedule.txt"), "--statement", str(pictures[("statement", 16)]), "--rates", str(data / "rates.json"), "--format", "json"])
    out = capsys.readouterr()
    doc = json.loads(out.out)
    if code == 1:  # all lines read: the faulty statement's 8 flags and its net must come back identical
        assert doc["net"] == "-653.33" and len(doc["discrepancies"]) == 8
    else:  # a line was not read exactly: the run says so instead of reporting a wrong net
        assert code == 2 and ("manual review" in out.err or any("STATEMENT" in n for n in doc["notes"]))


def test_the_schedule_command_prints_review_notes_for_lines_it_would_not_guess(pictures, capsys):
    code = main(["schedule", str(pictures[("schedule", 16)])])
    out = capsys.readouterr()
    assert "TR1" in out.out
    if out.err:
        assert "ocr manual review" in out.err or "ocr repaired" in out.err
    assert code in (0, 2)


def test_a_scanned_pdf_falls_back_to_ocr(tmp_path, pictures):
    from PIL import Image

    pdf = tmp_path / "scan.pdf"
    Image.open(pictures[("statement", 16)]).convert("RGB").save(pdf, resolution=150)
    doc = load_document(pdf)
    assert doc.via_ocr and "PAY" in doc.text


def test_the_text_pdf_path_does_not_run_ocr(data):
    assert load_document(data / "schedule.pdf").via_ocr is False
    assert load_document(data / "schedule.txt").via_ocr is False
