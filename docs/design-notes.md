# Design notes

Detail that sits behind the README sections. Everything here describes the invented sample data and generated data only.

## Local database (SQLite)

The schema is built by the numbered files in `src/stubmatch/migrations/`. `001_core.sql` has the schedules, trips, legs, layovers, expected pay sets and lines, statements and lines, audits and discrepancies, and the view `open_discrepancies`. `002_review_items.sql` keeps the manual review list from OCR and the model reader and adds a note column to discrepancies. `003_resolved_at.sql` adds `resolved_at` and two triggers that stamp it when a flag moves to or from `resolved`.

- **Migration runner (`db.migrate`):** each file runs in one transaction and is recorded in `schema_migrations` with the SHA-256 of its text. A file edited after it was applied raises `MigrationError`; a failing file is rolled back whole (the test makes a migration that creates the same table twice and checks nothing of it is left); a gap in the numbering is refused.
- **Constraints:** foreign keys on, cascading deletes below a schedule, `CHECK`s on seat, month, year, pay code, flag kind and status, minute ranges and the length of station codes, `GLOB` patterns on trip ids and ISO dates, `UNIQUE` on the source hash of a schedule and of a statement, on (schedule, trip), (trip, leg number), (audit, trip, pay code) and (set, line number), and `CHECK (amount_cents = actual_cents - expected_cents)` on a flag.
- **Money:** whole cents in `INTEGER` columns, converted with `to_cents`, which refuses an amount with a fraction of a cent before the first row is written.
- **Indexes:** `idx_trips_start`, `idx_expected_trip`, `idx_statement_lines_trip`, `idx_discrepancies_trip`, and the partial indexes `idx_discrepancies_open` (where status is open) and `idx_review_open`.
- **Idempotency:** `source_hash` hashes a document's text with runs of whitespace collapsed and blank lines dropped, so a re-saved copy is the same document. An expected pay set is keyed by (schedule, hash of the rate card), an audit by (expected set, statement). A repeat import returns the existing ids and adds nothing, and does not touch a flag a person already resolved.
- **WAL and full synchronous writes** are set when the store is a file, `busy_timeout` is 5 seconds.

## Checks on a model's reply

A reply goes through `llm.parse_with_llm`, which raises `LlmError` naming the check that failed, and `parse_messy` turns that into a note and the fallback:

1. the HTTP call: a non-200 status, a missing `choices`, an empty content string and `finish_reason: length` are errors;
2. `extract_json` takes the first JSON object in the content (a code fence or a sentence around it is tolerated, anything that is not one object is an error);
3. `records.schedule_from_dict` collects every type, range, date and leg-connection problem and the text parser's `validate_trip` checks;
4. `block_problems`: each leg's block must equal arrival minus departure, wrapping past midnight;
5. `grounding_problems`: every trip number, flight number, aircraft registration and hotel name in the reply must occur in the pasted text.

The tests give each check its own bad reply (13 kinds), plus a fenced reply, a reply with prose around it, a cut-off reply, HTTP 400, 401, 429 and 500, a timeout, a server that is not there, a wrong key, and the key never appearing in any output.

## Install notes

- `.[ocr]` installs Pillow, NumPy and pytesseract; the Tesseract program itself must be on the PATH (`apt install tesseract-ocr` on Debian and Ubuntu, the Windows installer elsewhere). Without it the OCR tests skip locally and fail in CI, where `STUBMATCH_REQUIRE_OCR` is set.
- `.[bid]` is scipy and NumPy; scipy ships its own solver.
- `.[dev]` installs everything the tests need, including Playwright; run `python -m playwright install chromium` afterwards. Without a browser the offline calendar test skips locally and fails in CI (`STUBMATCH_REQUIRE_BROWSER`).
- The OCR tests and the picture measure draw their pictures in DejaVu Sans (`fonts-dejavu-core` on Debian and Ubuntu, found under the Windows fonts folder).
- `stubmatch parse --llm` needs `STUBMATCH_LLM_API_KEY` or `GROQ_API_KEY` in the environment; the database uses the standard library.
