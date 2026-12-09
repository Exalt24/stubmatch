from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from stubmatch.money import from_cents, pay_for
from stubmatch.pay import PAY, PER_DIEM, PREMIUM, PayLine, expected_lines
from stubmatch.reconcile import (AMOUNT_MISMATCH, DUPLICATE_LINE, EXTRA_CREDIT, MISSING_LINE, MISSING_TRIP, SHORT_CREDIT,
                                 UNEXPECTED_LINE, UNEXPECTED_TRIP, WRONG_RATE, reconcile, render_text)
from stubmatch.schedule import parse_schedule
from stubmatch.statement import parse_statement

from strategies import pay_lines_any, pay_lines_unique

D = Decimal


def test_sample_audit_flags_exactly_the_planted_faults(schedule_text, statement_text, card):
    rec = reconcile(expected_lines(parse_schedule(schedule_text), card), list(parse_statement(statement_text).lines))
    found = {(d.trip, d.code): (d.kind, d.amount) for d in rec.discrepancies}
    # amounts below were worked out by hand from the rate card
    assert found == {
        ("TR1002", PAY): (WRONG_RATE, D("-41.25")),         # 8:15 at 205.00 instead of 210.00
        ("TR1003", PAY): (SHORT_CREDIT, D("-105.00")),      # 6:15 credited, 6:45 flown, 30 min at 210.00
        ("TR1004", PAY): (MISSING_TRIP, D("-1260.00")),
        ("TR1004", PREMIUM): (MISSING_TRIP, D("-630.00")),
        ("TR1004", PER_DIEM): (MISSING_TRIP, D("-17.20")),
        ("TR1005", PAY): (DUPLICATE_LINE, D("840.00")),
        ("TR1006", PER_DIEM): (MISSING_LINE, D("-69.88")),
        ("TR1099", PAY): (UNEXPECTED_TRIP, D("630.00")),
    }
    assert rec.expected_total == D("9976.79") and rec.actual_total == D("9323.46") and rec.net == D("-653.33")


def test_the_clean_statement_has_no_flags(schedule_text, data, card):
    clean = parse_statement((data / "statement_clean.txt").read_text(encoding="utf-8"))
    rec = reconcile(expected_lines(parse_schedule(schedule_text), card), list(clean.lines))
    assert rec.discrepancies == () and rec.net == 0
    assert "Every line matches." in render_text(rec)


def test_report_text_names_each_flag_with_its_amount(schedule_text, statement_text, card):
    text = render_text(reconcile(expected_lines(parse_schedule(schedule_text), card), list(parse_statement(statement_text).lines)))
    assert "Net" in text and "-653.33" in text and "(underpaid)" in text
    assert "TR1002 PAY  WRONG_RATE" in text and "-41.25" in text
    assert "TR1005 PAY  DUPLICATE_LINE" in text


def test_extra_credit_and_amount_mismatch_and_unexpected_line():
    base = PayLine("TR1001", PAY, 240, D("210.00"), D("840.00"))
    over = PayLine("TR1001", PAY, 300, D("210.00"), D("1050.00"))
    assert reconcile([base], [over]).discrepancies[0].kind == EXTRA_CREDIT
    off = PayLine("TR1001", PAY, 240, D("210.00"), D("841.00"))
    d = reconcile([base], [off]).discrepancies[0]
    assert d.kind == AMOUNT_MISMATCH and d.amount == D("1.00")
    extra = PayLine("TR1001", PER_DIEM, 315, D("2.15"), D("11.29"))
    assert reconcile([base], [base, extra]).discrepancies[0].kind == UNEXPECTED_LINE


def test_a_wrong_rate_and_short_hours_together_report_the_rate_first():
    e = PayLine("TR1001", PAY, 240, D("210.00"), D("840.00"))
    a = PayLine("TR1001", PAY, 180, D("200.00"), D("600.00"))
    d = reconcile([e], [a]).discrepancies[0]
    assert d.kind == WRONG_RATE and d.amount == D("-240.00")


@given(pay_lines_any())
def test_matching_inputs_flag_nothing(lines):
    assert reconcile(lines, list(lines)).discrepancies == ()


@given(pay_lines_any(), pay_lines_any())
def test_reconciliation_is_symmetric_about_what_it_flags(a, b):
    forward, backward = reconcile(a, b), reconcile(b, a)
    assert forward.flagged_keys == backward.flagged_keys
    f = {(d.trip, d.code): d.amount for d in forward.discrepancies}
    r = {(d.trip, d.code): d.amount for d in backward.discrepancies}
    assert f == {k: -v for k, v in r.items()}
    assert forward.net == -backward.net


@given(pay_lines_any(), pay_lines_any())
def test_flagged_amounts_account_for_every_cent_of_the_difference(a, b):
    rec = reconcile(a, b)
    assert sum((d.amount for d in rec.discrepancies), D("0.00")) == rec.actual_total - rec.expected_total


@given(pay_lines_any(), st.randoms(use_true_random=False))
def test_the_order_of_statement_lines_does_not_matter(lines, rnd):
    shuffled = list(lines)
    rnd.shuffle(shuffled)
    assert reconcile(lines, shuffled).discrepancies == ()


@given(pay_lines_unique(), st.data())
def test_dropping_one_line_flags_that_line_and_only_that_line(lines, data):
    victim = data.draw(st.sampled_from(lines))
    actual = [l for l in lines if l is not victim]
    rec = reconcile(lines, actual)
    assert len(rec.discrepancies) == 1
    d = rec.discrepancies[0]
    assert (d.trip, d.code) == (victim.trip, victim.code) and d.amount == -victim.amount
    trip_has_others = any(l.trip == victim.trip for l in actual)
    assert d.kind == (MISSING_LINE if trip_has_others else MISSING_TRIP)


@given(pay_lines_unique(), st.data())
def test_repeating_one_line_flags_a_duplicate_with_its_amount(lines, data):
    victim = data.draw(st.sampled_from(lines))
    rec = reconcile(lines, lines + [victim])
    assert [(d.kind, d.trip, d.code, d.amount) for d in rec.discrepancies] == [(DUPLICATE_LINE, victim.trip, victim.code, victim.amount)]


@given(pay_lines_unique(), st.data(), st.integers(1, 40000))
def test_a_changed_rate_is_flagged_with_the_difference_in_pay(lines, data, new_cents):
    victim = data.draw(st.sampled_from(lines))
    new_rate = from_cents(new_cents)
    if new_rate == victim.rate:
        return
    changed = PayLine(victim.trip, victim.code, victim.minutes, new_rate, pay_for(victim.minutes, new_rate))
    rec = reconcile(lines, [changed if l is victim else l for l in lines])
    assert [(d.kind, d.trip, d.code, d.amount) for d in rec.discrepancies] == [(WRONG_RATE, victim.trip, victim.code, changed.amount - victim.amount)]


@given(pay_lines_unique(), st.data())
def test_an_unexpected_trip_is_flagged_with_its_whole_amount(lines, data):
    extra = PayLine("TR9999", PAY, 100, D("100.00"), D("166.67"))
    rec = reconcile(lines, lines + [extra])
    assert [(d.kind, d.amount) for d in rec.discrepancies] == [(UNEXPECTED_TRIP, D("166.67"))]
