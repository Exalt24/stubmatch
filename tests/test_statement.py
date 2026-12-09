from decimal import Decimal

import pytest
from hypothesis import given

from stubmatch.pay import PAY, PayLine, expected_lines
from stubmatch.statement import parse_statement, render_statement

from strategies import schedules
from test_pay import full_card

D = Decimal


def test_sample_statement_parses(statement_text):
    st = parse_statement(statement_text)
    assert st.issues == ()
    assert len(st.lines) == 13 and st.printed_total == D("9323.46")
    assert st.lines[2] == PayLine("TR1002", PAY, 495, D("205.00"), D("1691.25"))
    assert st.line_numbers[0] == 4


def test_a_printed_total_that_disagrees_with_the_lines_is_an_error(statement_text):
    bad = statement_text.replace("TOTAL GROSS 9323.46", "TOTAL GROSS 9323.47")
    issues = parse_statement(bad).issues
    assert [i.code for i in issues] == ["STATEMENT_TOTAL_MISMATCH"]
    assert issues[0].severity == "error"


def test_missing_header_and_total_are_reported():
    codes = {i.code for i in parse_statement("1 PAY TR1001 4:00 210.00 840.00\n").issues}
    assert codes == {"NO_HEADER", "NO_TOTAL"}


def test_thousands_separators_and_stray_lines(statement_text):
    text = statement_text.replace("1691.25", "1,691.25").replace("TOTAL GROSS 9323.46", "REMARK SEE HR\nTOTAL GROSS 9,323.46")
    st = parse_statement(text)
    assert st.lines[2].amount == D("1691.25")
    assert [i.code for i in st.issues] == ["UNRECOGNISED_LINE"]


def test_render_refuses_an_unknown_code():
    with pytest.raises(ValueError):
        render_statement("0001", 2026, 3, [PayLine("TR1001", "XXX", 60, D("1.00"), D("1.00"))])


@given(schedules())
def test_statement_render_then_parse_gives_back_the_same_lines(s):
    lines = expected_lines(s, full_card("187.35", "2.15", "1.25"))
    parsed = parse_statement(render_statement("0001", 2026, 3, lines))
    assert parsed.issues == ()
    assert list(parsed.lines) == lines
