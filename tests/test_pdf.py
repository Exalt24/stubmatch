import pytest
from reportlab.pdfgen import canvas

from stubmatch.pdf import NoTextLayerError, extract_text, read_document
from stubmatch.schedule import parse_schedule
from stubmatch.statement import parse_statement

from make_samples import write_pdf


def test_schedule_pdf_parses_to_the_same_trips_as_the_text(tmp_path, schedule_text):
    pdf = tmp_path / "s.pdf"
    write_pdf(schedule_text, pdf)
    from_pdf = parse_schedule(extract_text(pdf))
    assert from_pdf.issues == ()
    assert from_pdf.trips == parse_schedule(schedule_text).trips


def test_statement_pdf_parses_to_the_same_lines_as_the_text(tmp_path, statement_text):
    pdf = tmp_path / "st.pdf"
    write_pdf(statement_text, pdf)
    from_pdf = parse_statement(extract_text(pdf))
    assert from_pdf.issues == ()
    assert from_pdf.lines == parse_statement(statement_text).lines


def test_a_long_document_spanning_pages_keeps_every_line(tmp_path, schedule_text):
    pdf = tmp_path / "long.pdf"
    write_pdf(schedule_text + "\n" + schedule_text, pdf)  # more than one page
    text = extract_text(pdf)
    assert "PAGE 2" in text and "TR1007" in text


def test_committed_sample_pdfs_match_the_sample_text(data, schedule_text, statement_text):
    assert parse_schedule(read_document(data / "schedule.pdf")).trips == parse_schedule(schedule_text).trips
    assert parse_statement(read_document(data / "statement.pdf")).lines == parse_statement(statement_text).lines


def test_read_document_reads_plain_text(data, schedule_text):
    assert read_document(data / "schedule.txt") == schedule_text


def test_a_pdf_with_no_text_layer_is_refused_with_a_plain_reason(tmp_path):
    pdf = tmp_path / "blank.pdf"
    c = canvas.Canvas(str(pdf))
    c.rect(50, 50, 200, 200, fill=1)  # a drawn shape and no text: stands in for a scan
    c.showPage()
    c.save()
    with pytest.raises(NoTextLayerError, match="text layers only"):
        extract_text(pdf)
