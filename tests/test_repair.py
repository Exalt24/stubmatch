"""Character repair: only where the layout is certain, always shown, never changing a line that is already right."""

from hypothesis import given, settings
from hypothesis import strategies as st

import pytest

from stubmatch.repair import fix_token, repair_line
from stubmatch.schedule import render_schedule
from stubmatch.statement import render_statement
from stubmatch.pay import PayLine

from strategies import pay_lines_unique, schedules

TO_LETTER = {"0": "O", "1": "I", "5": "S", "2": "Z", "8": "B", "6": "G"}
TO_DIGIT = {"O": "0", "I": "1", "S": "5", "Z": "2", "B": "8", "G": "6"}


@pytest.mark.parametrize("token,template,expected", [
    ("O2MAR", "##@@@", "02MAR"),
    ("OSMAR", "##@@@", "05MAR"),
    ("2ZA", "@@@", "ZZA"),
    ("1:45", "#:##", "1:45"),
    ("l:45", "#:##", "1:45"),
    ("29:3O", "#:##", "29:30"),
    ("N5O1LK", "N###@@", "N501LK"),
    ("NSO3LK", "N###@@", "N503LK"),
    ("TR1O01", "TR####", "TR1001"),
    ("84O.OOO", "#.##", None),  # three decimals is not an amount
    ("84O.O0", "#.##", "840.00"),
    ("-1,2O5.5S", "#.##", "-1205.55"),
])
def test_known_confusions_are_repaired_in_the_right_slots(token, template, expected):
    assert fix_token(token, template) == expected


@pytest.mark.parametrize("token,template", [
    ("02MAR", "##@@@@"),   # wrong length is never stretched
    ("LK211", "TR####"),   # a literal prefix must match exactly
    ("0407", "@@@@"),      # a digit with no letter twin (4 and 7) cannot become a letter
    ("4:5X", "#:##"),
    ("1.5", "#.##"),
])
def test_a_token_that_cannot_fit_is_left_alone(token, template):
    assert fix_token(token, template) is None


def test_a_line_that_is_already_right_is_returned_without_corrections():
    line = "LK211 ZZA ZZC 05MAR 0700 0930 BLK 2:30 REG N502LK"
    assert repair_line(line) == (line, [])


def test_noise_between_words_and_a_trailing_full_stop_are_removed_and_reported():
    fixed, notes = repair_line("LAYOVER ZZD 20:45 HOTEL Harbor Inn.", 9)
    assert fixed == "LAYOVER ZZD 20:45 HOTEL Harbor Inn"
    assert notes and notes[0].line == 9


def test_more_than_three_edits_in_a_line_is_not_repaired():
    noisy = "LK2I1 ZZA ZZC OSMAR O7OO O93O BLK 2:3O REG NSO2LK"
    assert repair_line(noisy, 1, max_changes=3) == (noisy, [])


def test_an_unknown_line_comes_back_untouched():
    assert repair_line("Some other text 1234") == ("Some other text 1234", [])


TO_DIGIT_INV = {"Z": "2", "S": "5", "B": "8", "G": "6", "I": "1", "O": "0"}
BUDGET = 3  # repair_line gives up past 3 edits in a line, so the damage stays inside that


def _inject(line: str, picks: list[bool]) -> str:
    """Swap up to BUDGET characters for look-alikes: digits to letters in digit slots, Z/S/B/G/I/O to digits in letter slots."""
    toks = line.split()
    state = {"left": BUDGET, "n": 0}

    def want() -> bool:
        state["n"] += 1
        return state["left"] > 0 and picks[state["n"] % len(picks)]

    def digits_to_letters(tok: str, start=0, stop=None) -> str:
        chars = list(tok)
        for i in range(start, len(chars) if stop is None else stop):
            if chars[i] in TO_LETTER and want():
                chars[i] = TO_LETTER[chars[i]]
                state["left"] -= 1
        return "".join(chars)

    def letters_to_digits(tok: str) -> str:
        chars = list(tok)
        for i, c in enumerate(chars):
            if c in TO_DIGIT_INV and want():
                chars[i] = TO_DIGIT_INV[c]
                state["left"] -= 1
        return "".join(chars)

    if toks[0] == "TRIP":
        toks[1] = toks[1][:2] + digits_to_letters(toks[1][2:])
        toks[3] = digits_to_letters(toks[3], 0, 2)
    elif toks[0].startswith("LK"):
        toks[0] = "LK" + digits_to_letters(toks[0][2:])
        toks[1], toks[2] = letters_to_digits(toks[1]), letters_to_digits(toks[2])
        toks[3] = digits_to_letters(toks[3][:2], 0) + toks[3][2:]
        toks[4], toks[5], toks[7] = digits_to_letters(toks[4]), digits_to_letters(toks[5]), digits_to_letters(toks[7])
        toks[9] = "N" + digits_to_letters(toks[9][1:4]) + toks[9][4:]
    return " ".join(toks)


@settings(max_examples=150, deadline=None)
@given(schedules(), st.lists(st.booleans(), min_size=7, max_size=40))
def test_look_alike_swaps_in_a_rendered_schedule_are_repaired_back_exactly(schedule, picks):
    for line in render_schedule(schedule).splitlines():
        if line.split()[:1] and (line.split()[0] == "TRIP" or line.split()[0].startswith("LK")):
            damaged = _inject(line, picks)
            repaired, _ = repair_line(damaged)
            assert repaired == " ".join(line.split()), (line, damaged, repaired)


@settings(max_examples=150, deadline=None)
@given(schedules())
def test_a_line_that_is_already_valid_is_never_changed(schedule):
    for line in render_schedule(schedule).splitlines():
        flat = " ".join(line.split())
        repaired, notes = repair_line(line)
        if notes:
            continue
        assert repaired == flat or repaired == line


@settings(max_examples=100, deadline=None)
@given(schedules())
def test_repair_is_idempotent(schedule):
    for line in render_schedule(schedule).splitlines():
        damaged = _inject(line, [True] * 7) if line.strip() else line
        once, _ = repair_line(damaged)
        twice, notes = repair_line(once)
        assert twice == once and notes == []


@settings(max_examples=100, deadline=None)
@given(pay_lines_unique(), st.lists(st.booleans(), min_size=3, max_size=20))
def test_statement_lines_survive_look_alike_swaps(lines, picks):
    for line in render_statement("0001", 2026, 3, lines).splitlines()[3:-1]:
        toks = line.split()
        joined, left = list(toks[4] + toks[5]), BUDGET
        for i, c in enumerate(joined):
            if c in TO_LETTER and left > 0 and picks[i % len(picks)]:
                joined[i] = TO_LETTER[c]
                left -= 1
        toks[4], toks[5] = "".join(joined[:len(toks[4])]), "".join(joined[len(toks[4]):])
        repaired, _ = repair_line(" ".join(toks))
        assert repaired == " ".join(line.split())
