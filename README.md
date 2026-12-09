# stubmatch

[![CI](https://github.com/Exalt24/stubmatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Exalt24/stubmatch/actions/workflows/ci.yml)

Checks an invented airline pilot pay statement against the schedule it should match, in Decimal, and names each line that is off with the amount.

![A terminal replay of the real command output: a schedule PDF and a statement PDF audited against a rate card, 8 lines flagged, net minus 653.33](docs/demo.gif)

*Replayed from the captured output of the command shown ([docs/demo-captured.txt](docs/demo-captured.txt)). Every airline, pilot, trip and amount in this repo is invented.*

The sample month holds 7 trips and 15 expected pay lines worth 9,976.79. The sample statement pays 9,323.46, and the check flags 8 lines (a wrong rate, a short credit, a missing trip, a duplicate, a missing per diem, a trip that is not on the schedule) that add up to the 653.33 difference exactly.

## What it does and why

A pilot's monthly pay comes from rules that are easy to get slightly wrong: block time is lifted to a daily minimum, a trip away earns per diem by the hour, some trips pay a premium multiple. A statement that is a few lines short is hard to see by eye. stubmatch reads the schedule, works out what each trip should have paid, reads the earnings statement and compares the two line by line.

- **Schedule import:** from plain text or a PDF that has a text layer (pdfplumber). It reads trips, legs with registrations, layovers with hotels, block, credit and time away from base. A line it cannot read becomes a warning with its line number, never a silent drop. It also checks that legs connect, that block adds up and that time away is at least first departure to last arrival.
- **Expected pay:** an hourly rate by seat and fleet from a JSON rate card (override one on the command line), a minimum credit for each duty day, per diem by the hour away and a premium multiplier. All of it is `Decimal`; a float passed in as money raises an error.
- **Reconciliation:** the statement is read the same way, and each (trip, pay code) is compared with what was expected. Flags are `WRONG_RATE`, `SHORT_CREDIT`, `EXTRA_CREDIT`, `MISSING_TRIP`, `MISSING_LINE`, `DUPLICATE_LINE`, `UNEXPECTED_TRIP`, `UNEXPECTED_LINE` and `AMOUNT_MISMATCH`, each with expected, actual and the signed difference.

## Run it

Needs Python 3.11 or newer. No accounts, keys or downloads.

```
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cd data
stubmatch audit --schedule schedule.pdf --statement statement.pdf --rates rates.json --brief
```

That prints the screen in the GIF above and exits 1 because lines were flagged. The same files exist as `.txt`; `statement_clean.txt` pays exactly what the rules say and exits 0. Drop `--brief` for a sentence under each flag, add `--format json` for machine output, add `--rate CA:X50=215.00` to try a different hourly rate. `stubmatch schedule schedule.pdf` lists the trips it read. Exit codes: 0 every line matches, 1 lines flagged, 2 an input could not be read or failed its own checks.

## Tests

```
python -m pytest              # 64 tests, 17 of them Hypothesis property tests
python tools/break_check.py   # 21 deliberate breaks, each must make a test fail
```

- **Hand arithmetic:** the sample's expected amounts and the 8 planted faults are asserted against figures worked out on paper from the rate card, including per diem figures of 11.2875, 63.425 and 16.125 that must round up (the last two sit exactly on a half cent).
- **Property tests:** an amount split across weights never loses a cent and stays within a cent of its exact share; splitting pay across two stretches of time differs from paying the whole by at most a cent; a generated schedule survives render and parse unchanged, and so does a generated statement; credit is never below block flown or the daily minimum; a premium never lowers pay; reconciliation flags the same lines in both directions with the amounts negated; flagged amounts always add up to the difference between the totals; the order of statement lines does not matter; dropping, repeating or re-rating one line flags that line and nothing else.
- **Break check:** `tools/break_check.py` edits a copy of the source 21 ways (rounding down instead of half up, the daily minimum removed, a flipped sign, duplicate detection off, a float accepted as money, the statement total check off and others) and runs the suite against each copy. All 21 make a test fail. The real source is never touched. CI runs the tests on Python 3.11 and 3.13 and the break check, on Linux only.

## What was hard

Rounding. Python's `round()` on floats gives 16.12 for 16.125 and 63.42 for 63.425 (`round(16.125, 2)` and `round(63.425, 2)` in a shell), which is a cent short of a half-up cent. Here the amount is `rate * minutes / 60` in `Decimal` and rounded once, half up, at the end; the two per diem lines in the sample that sit on a half cent (trips TR1002 and TR1007) pin that down.

A premium trip is written as two lines, the base pay and a premium line for the extra fraction, each rounded to the cent. That can differ from one multiplied line by a cent, and a property test holds it to no more than one.

## Limits

- Text only. A PDF needs a text layer; a scan or a screenshot is refused with a message saying there is no OCR. Copied text works.
- The schedule and statement layouts are invented for this repo. A real airline's documents look different, so each real layout would need its own reader.
- The pay model is small: a minimum credit per duty day, per diem by the hour away, one premium multiplier, gross amounts only. No reserve or deadhead rules, no deductions, no taxes. Times are read as one local zone and time away is taken from the schedule, not worked out.
- A command line and a library. No database, no web page, no mobile app.
- Amounts are compared to the cent with no tolerance setting.
- The 21 breaks are a hand-written list, not a mutation-testing tool's full sweep.
- It was run only on the invented sample data and on generated data. It has not seen a real pilot, airline or payroll file.

## Stack

Python 3.11 or newer, pdfplumber, `Decimal`, pytest, Hypothesis, reportlab (builds the sample PDFs), GitHub Actions.

## License

MIT, see [LICENSE](LICENSE).
