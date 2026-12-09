# stubmatch

[![CI](https://github.com/Exalt24/stubmatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Exalt24/stubmatch/actions/workflows/ci.yml)

Checks an invented airline pilot pay statement against its schedule in Decimal and names each line that is off, with the amount. Reads text, PDFs and screenshots.

![A terminal replay of the real command output: a schedule PDF and a statement PDF audited against a rate card, 8 lines flagged, net minus 653.33](docs/demo.gif)

*Replayed from the captured output of the command shown ([docs/demo-captured.txt](docs/demo-captured.txt)). Every airline, pilot, trip and amount in this repo is invented.*

The sample month holds 7 trips and 15 expected pay lines worth 9,976.79. The sample statement pays 9,323.46, and the check flags 8 lines (a wrong rate, a short credit, a missing trip, a duplicate, a missing per diem, a trip that is not on the schedule) that add up to the 653.33 difference exactly.

## What it does and why

A pilot's monthly pay comes from rules that are easy to get slightly wrong: block time is lifted to a daily minimum, a trip away earns per diem by the hour, some trips pay a premium multiple. A statement that is a few lines short is hard to see by eye. stubmatch reads the schedule, works out what each trip should have paid, reads the earnings statement and compares the two line by line.

- **Schedule import:** from plain text, a PDF with a text layer (pdfplumber) or a PNG or JPG picture (Tesseract, below). It reads trips, legs with registrations, layovers with hotels, block, credit and time away from base. A line it cannot read becomes a warning with its line number, never a silent drop. It also checks that legs connect, that block adds up and that time away covers first departure to last arrival.
- **Expected pay:** an hourly rate by seat and fleet from a JSON rate card, a minimum credit for each duty day, per diem by the hour away and a premium multiplier. All of it is `Decimal`; a float passed in as money raises an error.
- **Reconciliation:** each (trip, pay code) on the statement is compared with what was expected. Flags are `WRONG_RATE`, `SHORT_CREDIT`, `EXTRA_CREDIT`, `MISSING_TRIP`, `MISSING_LINE`, `DUPLICATE_LINE`, `UNEXPECTED_TRIP`, `UNEXPECTED_LINE` and `AMOUNT_MISMATCH`, each with expected, actual and the signed difference.
- **Around it:** OCR for screenshots, a trip bidding optimizer, an offline calendar, a model-assisted reader for messy text and a SQLite store, each below with its measures and limits.

## Run it

Needs Python 3.11 or newer; no accounts or keys for the base install.

```
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cd data
stubmatch audit --schedule schedule.pdf --statement statement.pdf --rates rates.json --brief
```

That prints the screen in the GIF above and exits 1 because lines were flagged. The same files exist as `.txt`; `statement_clean.txt` pays exactly what the rules say and exits 0. Drop `--brief` for a sentence under each flag, add `--format json` for machine output. Exit codes: 0 every line matches, 1 lines flagged, 2 an input could not be read or failed its own checks.

Extras: `.[ocr]` needs the Tesseract program on the PATH (`apt install tesseract-ocr`), `.[bid]` is scipy, `.[dev]` installs everything for the tests ([install notes](docs/design-notes.md)).

## Screenshot import (OCR)

`stubmatch schedule shot.png` (or `audit --schedule shot.png ...`) reads a PNG or JPG with Tesseract and feeds the text to the same parsers. A scanned PDF page goes the same way. Between the engine and the parsers:

1. **Scaling:** the picture is scaled so a line of text is about 20 pixels tall.
2. **Repair of look-alike characters, only where the layout fixes the kind of character:** in a digit slot of a date, time, trip number or registration, `O` becomes `0`, `I` becomes `1` and so on. A line that already parses is never changed, a line needing more than 3 edits is not repaired, and every repair is printed.
3. **A manual review list instead of a guess:** a line with mean word confidence below 70, or one that fits no known layout after repair, is not parsed; it is printed with its line number and confidence. A trip containing one gets the error `TRIP_HAS_UNREADABLE_LINE`, because a lost trip header would merge the next trip's legs into the previous one.

**Measured** with `python tools/ocr_measure.py` (full tables and failures in [docs/measurements.md](docs/measurements.md)): the sample schedule and statement drawn with Pillow in DejaVu Sans at 12, 16 and 24 pixels with Gaussian noise, a trip or pay line counted only if it equals the true one exactly. On the 5 seeds the rules were developed against, 87 of 105 trips and 189 of 195 pay lines came back exactly. On 5 held-out seeds, 79 of 105 trips (12 px 13 of 35, 16 px 31 of 35, 24 px 35 of 35) and 192 of 195 pay lines. Everything that did not come back was told to the user (a review-list line or a failed check); 0 came back wrong without a warning. Failures are mostly 12 px schedule lines where noise added or dropped a character the repair cannot fix (`O2MAR`, `TR1LOOS`).

This is Tesseract 5 on pictures drawn by this repo in one font. A real phone screenshot, another font, a photographed page or a skewed image is untested.

## Trip bidding optimizer (a lab model with invented rules)

`src/stubmatch/bidding.py` chooses which open trips a pilot takes as a 0/1 integer program (`scipy.optimize.milp`, HiGHS): a binary variable per trip, integer weights per bid, and constraints for a credit cap, rest between trips, days off and blackout days. `find_swaps` looks for a one-for-one trade between two pilots that leaves both rosters legal and both strictly better off. `stubmatch bid --trips 40 --swap` runs it on generated trips.

**Against brute force:** 300 generated instances of 12 to 18 open trips each gave the same best value as an exhaustive search over every subset with no rule broken (299 picked 2 or more trips). A separate `violations()` function re-checks a roster rule by rule outside the model, and the Hypothesis tests assert it passes every roster the solver or swap finder returns.

**Timing** (`python tools/bid_bench.py`, generated months, scipy 1.18.1, Python 3.13.14, Windows AMD64): 100 open trips took 0.02 s, 400 took 0.26 s, 1,000 took 0.53 s and 2,000 took 1.35 s, all proven optimal. On 100 generated pairs of pilots a swap that helps both existed in 7, and every roster after a swap passed the checker.

The rules, caps and weights are invented for this repo and are not any airline's, union's or bidding system's; real bidding has seniority, rounds and contract rules. If the solver's time limit hits it says the roster is not proven optimal; it did not hit above.

## Offline calendar (progressive web app)

`stubmatch pwa schedule.txt --out calendar/` writes a static page (month grid with trips on their dates, legs, layovers and hotels), a manifest, two PNG icons, `schedule.json` and a service worker that caches all of it on the first visit under a name carrying a hash of the files. Serve it with any static host (`python -m http.server`; service workers need localhost or HTTPS). No framework.

![The calendar page for March 2026 with trip chips on their dates, taken from the browser the check drives](docs/offline-calendar.png)

**Checked in a real browser** (`tools/pwa_check.py`, `tests/test_pwa.py`; Playwright and headless Chromium, in CI on Linux): load once and wait for the worker to report everything cached, set the context offline, confirm `navigator.onLine` is false, reload and read the page. It printed `OFFLINE CHECK: PASS`: the same 7 trips and 31 calendar days after the offline reload, and a control fetch of a never-cached file failed as it should. The screenshot above is from that run.

It is a one-month viewer in the schedule's own time zone with no sync or push notifications; the cached copy changes only when you rebuild and open the page online. Installing it to a phone home screen was not tested.

## Messy pasted text with a language model

`stubmatch parse notes.txt --llm` sends pasted text to an OpenAI-compatible chat completions endpoint (Groq by default; `STUBMATCH_LLM_BASE_URL` and `STUBMATCH_LLM_MODEL` change it) and asks for the schedule record as JSON. Nothing is sent without `--llm`, the key comes from the environment and is never printed, and the host is printed first. **Send it invented or non-sensitive text only.**

A reply is kept only if it is complete and one JSON object, validates against the schedule record and the text parser's trip checks, has each leg's block equal to arrival minus departure, and contains only trip numbers, flights, registrations and hotel names that appear in the pasted text ([the five checks](docs/design-notes.md)). Otherwise, and on any HTTP error, rate limit or timeout, the text goes to the rule parser, and what that cannot read goes to a manual review list line by line.

**Tested without a network** against `tests/fake_llm.py`, a local stand-in server written from Groq's documented request and response shape: 41 tests, including 14 kinds of bad reply, HTTP 400, 401, 429 and 500, a timeout, and the key never appearing in any output.

**One live run**, invented data only: `tools/llm_live.py` sent `data/schedule_messy.txt` (the sample schedule rewritten in three loose styles) to `openai/gpt-oss-120b` on api.groq.com. It took 3.5 s, `read by: llm`, and 7 of 7 trips and the header equalled the answer key. The first attempt used a different default model that the provider answered with HTTP 404; the fallback put all 35 lines on the review list and guessed nothing. One run on one invented text shows the path works; it is not an accuracy figure.

## Local database (SQLite)

`stubmatch db import --db pay.sqlite --schedule schedule.txt --statement statement.txt --rates rates.json` stores the schedule, expected pay lines, statement and every discrepancy flag; `db open` lists every open discrepancy with its amount and the total; `db resolve 3 --note "paid next run"` closes one.

SQLite was chosen over Postgres 17 on purpose: the data is one pilot's own months, the store has to work with no server or network, and the standard library ships it. Nothing here was run against Postgres.

- **Migrations:** three numbered files in `src/stubmatch/migrations/`, each in one transaction and recorded with a checksum. An edited applied migration, a failing one (rolled back whole) and a gap in the numbering are all refused, and tested.
- **Constraints and indexes:** foreign keys with cascading deletes, `CHECK`s on every enumerated column and range, a `CHECK` that a stored difference equals actual minus expected, `UNIQUE` source hashes and a partial index on open flags that the open query uses (the test reads the query plan). Money is whole cents; a fraction of a cent is refused before anything is written ([schema notes](docs/design-notes.md)).
- **Idempotent import:** a document is keyed by a hash of its text with whitespace normalised, so importing the same statement again adds no rows (every table is counted before and after) and keeps a flag already resolved. Each import is one transaction. `db open` on the sample returns 8 flags totalling -653.33.

## Tests

```
python -m pytest              # 249 tests, 30 of them Hypothesis property tests
python tools/break_check.py   # 45 deliberate breaks, each must make a test fail
```

- **Hand arithmetic:** the sample's expected amounts and the 8 planted faults are asserted against figures worked out on paper, including per diem figures of 63.425 and 16.125 that sit exactly on a half cent and must round up.
- **Property tests (Hypothesis):** money split across weights never loses a cent; generated schedules and statements survive render and parse; flagged amounts add up to the difference between totals; the optimizer equals brute force and passes the independent checker; a swap is returned only when both rosters stay legal and both improve; the database's open total equals the difference between totals and a second import changes nothing.
- **Break check:** `tools/break_check.py` edits a copy of the source 45 ways (rounding down, a flipped sign, a low-confidence OCR line trusted, the rest rule dropped from the optimizer, a service worker that precaches nothing, a model reply accepted with an invented flight, a database check removed and others) and runs the tests that cover that part against each copy. All 45 make a test fail (a first run let 3 through; each now has a test), checked in a fresh clone of the pushed repo. The real source is never touched. CI runs the tests on Python 3.11 and 3.13 and the break check on Linux only, with Tesseract and Chromium installed there.

## What was hard

Rounding. Python's `round()` on floats gives 16.12 for 16.125 and 63.42 for 63.425, a cent short of half-up. Here the amount is `rate * minutes / 60` in `Decimal` and rounded once, half up, at the end; the two per diem lines in the sample on a half cent (TR1002 and TR1007) pin that down.

OCR was the other one: a monospaced font read a slashed zero as `@`, and on the held-out pictures a lost trip header silently merged two trips until a trip with an unread line was made an error. The repair rules and scaling size were chosen after looking at seeds 1 and 11 to 13; seeds 21 to 25 were kept aside.

## Limits

- The layouts, and so the OCR repair rules, are invented for this repo; a real airline's documents would each need their own reader. OCR was measured only on pictures drawn here, and the pilot id and fleet name in a schedule header are not repaired.
- The pay model is small: a minimum credit per duty day, per diem by the hour away, one premium multiplier, gross amounts only; no reserve or deadhead rules, deductions or taxes; one local time zone. The bidding model has invented rules and the calendar is a one-month viewer.
- The model reader was run live once on one invented text and is otherwise tested against a stand-in server. A wrong value that also appears in the text passes its checks, so a person should read what it returns.
- The database is local, single-user SQLite, not run against Postgres. A command line, a library and a static page: no accounts, no mobile app, and amounts are compared to the cent with no tolerance setting.
- The breaks are a hand-written list, not a mutation tool's full sweep. It was run only on invented and generated data, never on a real pilot, airline or payroll file.

## Stack

Python 3.11 or newer, pdfplumber, `Decimal`, Tesseract (pytesseract, Pillow, NumPy), scipy (HiGHS), SQLite, a vanilla HTML and JavaScript service worker, an OpenAI-compatible chat API (Groq), pytest, Hypothesis, Playwright, reportlab, GitHub Actions.

## License

MIT, see [LICENSE](LICENSE).
