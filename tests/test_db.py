"""The SQLite store: migrations, constraints, atomic imports, idempotent re-import and the open discrepancy query."""

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings

from stubmatch import db
from stubmatch.cli import main
from stubmatch.money import from_cents
from stubmatch.pay import expected_lines
from stubmatch.reconcile import reconcile
from stubmatch.schedule import Leg, Schedule, Trip, parse_schedule
from stubmatch.statement import Statement, parse_statement

from strategies import pay_lines_any, schedules


@pytest.fixture
def conn():
    connection = db.connect(":memory:")
    yield connection
    connection.close()


@pytest.fixture
def sample(data, card):
    s_text, t_text = (data / "schedule.txt").read_text(encoding="utf-8"), (data / "statement.txt").read_text(encoding="utf-8")
    return parse_schedule(s_text), s_text, parse_statement(t_text), t_text, card


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


TABLES = ("schedules", "trips", "legs", "layovers", "expected_sets", "expected_lines", "statements", "statement_lines", "audits", "discrepancies")


# ---- migrations ---------------------------------------------------------------------------------------------------

def test_a_new_store_applies_every_migration_once_and_a_second_open_applies_none(tmp_path):
    path = tmp_path / "pay.sqlite"
    first = db.connect(path)
    assert [r["version"] for r in first.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3]
    first.close()
    second = db.connect(path)
    assert db.migrate(second) == [] and count(second, "schema_migrations") == 3
    second.close()


def test_the_store_is_a_file_with_the_safety_settings_on(tmp_path):
    conn = db.connect(tmp_path / "pay.sqlite")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    conn.close()


def test_data_survives_closing_and_reopening_the_file(tmp_path, sample):
    schedule, s_text, statement, t_text, card = sample
    path = tmp_path / "pay.sqlite"
    first = db.connect(path)
    db.audit_and_store(first, schedule, s_text, statement, t_text, card)
    first.close()
    again = db.connect(path)
    assert len(db.open_discrepancies(again)) == 8 and db.open_total(again) == Decimal("-653.33")
    again.close()


def test_a_migration_edited_after_it_was_applied_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "pay.sqlite"
    db.connect(path).close()
    real = db._migration_files
    monkeypatch.setattr(db, "_migration_files", lambda: [(v, n, sql + "\n-- edited" if v == 1 else sql) for v, n, sql in real()])
    with pytest.raises(db.MigrationError, match="001_core.sql was changed"):
        db.connect(path)


def test_a_failing_migration_is_rolled_back_completely(tmp_path, monkeypatch):
    path = tmp_path / "pay.sqlite"
    real = db._migration_files
    bad = "CREATE TABLE half_done (id INTEGER);\nCREATE TABLE half_done (id INTEGER);"
    monkeypatch.setattr(db, "_migration_files", lambda: real() + [(4, "004_bad.sql", bad)])
    with pytest.raises(db.MigrationError, match="004_bad.sql failed and was rolled back"):
        db.connect(path)
    monkeypatch.setattr(db, "_migration_files", real)
    conn = db.connect(path)
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'").fetchone()
    assert count(conn, "schema_migrations") == 3
    conn.close()


def test_a_gap_in_the_migration_numbers_is_refused(tmp_path, monkeypatch):
    real = db._migration_files
    monkeypatch.setattr(db, "_migration_files", lambda: [m for m in real() if m[0] != 2])
    with pytest.raises(db.MigrationError, match="no gap"):
        db.connect(tmp_path / "x.sqlite")


def test_the_indexes_exist_and_the_open_flag_query_uses_one(conn):
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_trips_start", "idx_expected_trip", "idx_statement_lines_trip", "idx_discrepancies_open", "idx_discrepancies_trip", "idx_review_open"} <= names
    plan = " ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM discrepancies WHERE status = 'open' AND audit_id = 1"))
    assert "idx_discrepancies_open" in plan


# ---- constraints ---------------------------------------------------------------------------------------------------

def insert_schedule(conn, **over):
    row = {"pilot": "0001", "base": "ZZA", "seat": "CA", "fleet": "X50", "year": 2026, "month": 3, "source_hash": f"h{count(conn, 'schedules')}"} | over
    cols = ", ".join(row)
    return conn.execute(f"INSERT INTO schedules ({cols}) VALUES ({', '.join('?' * len(row))})", list(row.values())).lastrowid


@pytest.mark.parametrize("over", [{"seat": "XX"}, {"month": 13}, {"month": 0}, {"year": 1999}, {"base": "ZZ"}, {"pilot": ""}])
def test_the_schedule_table_refuses_bad_values(conn, over):
    with pytest.raises(sqlite3.IntegrityError):
        insert_schedule(conn, **over)


def test_a_schedule_with_the_same_source_hash_cannot_be_stored_twice(conn):
    insert_schedule(conn, source_hash="same")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        insert_schedule(conn, source_hash="same")


def test_the_trip_and_leg_tables_refuse_bad_rows(conn):
    sid = insert_schedule(conn)
    ok = (sid, "TR1001", "2026-03-02", 0)
    conn.execute("INSERT INTO trips (schedule_id, trip_id, start_date, premium) VALUES (?, ?, ?, ?)", ok)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        conn.execute("INSERT INTO trips (schedule_id, trip_id, start_date, premium) VALUES (?, ?, ?, ?)", ok)
    for bad in [(sid, "X1", "2026-03-02", 0), (sid, "TR1002", "March 2", 0), (sid, "TR1003", "2026-03-02", 2)]:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO trips (schedule_id, trip_id, start_date, premium) VALUES (?, ?, ?, ?)", bad)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("INSERT INTO trips (schedule_id, trip_id, start_date, premium) VALUES (999, 'TR1009', '2026-03-02', 0)")
    row = conn.execute("SELECT id FROM trips").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("INSERT INTO legs (trip_row, seq, flight, origin, dest, day, dep_min, arr_min, block_min, reg) VALUES (?, 1, 'LK101', 'ZZA', 'ZZB', '2026-03-02', 1500, 10, 10, 'N501LK')", (row,))


def test_deleting_a_schedule_removes_everything_under_it(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    db.audit_and_store(conn, schedule, s_text, statement, t_text, card)
    conn.execute("DELETE FROM schedules")
    assert all(count(conn, t) == 0 for t in ("trips", "legs", "layovers", "expected_sets", "expected_lines", "audits", "discrepancies"))
    assert count(conn, "statements") == 1  # the statement belongs to the pilot's pay, not to one schedule


def audited(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    return db.audit_and_store(conn, schedule, s_text, statement, t_text, card)


def test_a_discrepancy_whose_amount_disagrees_with_its_two_sides_is_refused(conn, sample):
    audited(conn, sample)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE discrepancies SET amount_cents = amount_cents + 1 WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE discrepancies SET kind = 'MADE_UP' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE discrepancies SET status = 'maybe' WHERE id = 1")


def test_two_flags_for_one_trip_and_code_in_one_audit_are_refused(conn, sample):
    audited(conn, sample)
    row = conn.execute("SELECT * FROM discrepancies WHERE id = 1").fetchone()
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        conn.execute("INSERT INTO discrepancies (audit_id, kind, trip_id, code, expected_cents, actual_cents, amount_cents, detail) VALUES (?, ?, ?, ?, 0, 0, 0, 'again')",
                     (row["audit_id"], row["kind"], row["trip_id"], row["code"]))


def test_money_is_stored_as_whole_cents_and_a_fraction_of_a_cent_is_refused_without_a_trace(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    audited(conn, sample)
    assert conn.execute("SELECT typeof(amount_cents), typeof(rate_cents) FROM expected_lines LIMIT 1").fetchone()[:] == ("integer", "integer")
    broken = replace(statement, lines=(replace(statement.lines[0], amount=Decimal("1.005")),) + statement.lines[1:])
    before = {t: count(conn, t) for t in TABLES}
    with pytest.raises(ValueError, match="fractions of a cent"):
        db.import_statement(conn, broken, t_text + "\n# a different document")
    assert {t: count(conn, t) for t in TABLES} == before


def test_an_import_that_fails_part_way_leaves_nothing_behind(conn, sample):
    schedule, s_text, *_ = sample
    bad_leg = Leg("LK999", "ZZA", "ZZB", date(2026, 3, 2), 1500, 10, 10, "N501LK")  # 1500 minutes is not a time of day
    bad = Schedule("0001", "ZZA", "CA", "X50", 2026, 3, schedule.trips + (Trip("TR1099", date(2026, 3, 30), (bad_leg,), tafb=60, block_total=10),))
    before = {t: count(conn, t) for t in TABLES}
    with pytest.raises(sqlite3.IntegrityError):
        db.import_schedule(conn, bad, s_text + "\nextra")
    assert {t: count(conn, t) for t in TABLES} == before == {t: 0 for t in TABLES}
    assert not conn.in_transaction


# ---- idempotent import ---------------------------------------------------------------------------------------------------

def test_importing_the_same_statement_again_adds_no_rows(conn, sample):
    first = audited(conn, sample)
    snapshot = {t: count(conn, t) for t in TABLES}
    again = audited(conn, sample)
    assert first.created and not again.created and again.audit_id == first.audit_id
    assert {t: count(conn, t) for t in TABLES} == snapshot
    assert snapshot["statement_lines"] == 13 and snapshot["expected_lines"] == 15 and snapshot["discrepancies"] == 8


def test_a_copy_with_different_spacing_counts_as_the_same_document(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    audited(conn, sample)
    spaced = "\n\n".join(t_text.splitlines()).replace(" ", "   ")
    result = db.audit_and_store(conn, schedule, s_text, statement, spaced, card)
    assert not result.created and count(conn, "statements") == 1


def test_a_different_statement_for_the_same_schedule_is_stored_beside_the_first(conn, sample, data):
    schedule, s_text, _, _, card = sample
    audited(conn, sample)
    clean_text = (data / "statement_clean.txt").read_text(encoding="utf-8")
    result = db.audit_and_store(conn, schedule, s_text, parse_statement(clean_text), clean_text, card)
    assert result.created and result.open_flags == 0
    assert count(conn, "schedules") == 1 and count(conn, "statements") == 2 and count(conn, "expected_sets") == 1 and count(conn, "audits") == 2
    assert len(db.open_discrepancies(conn)) == 8  # the clean statement adds no flags


def test_a_different_rate_card_gets_its_own_expected_lines(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    audited(conn, sample)
    other = card.with_override("CA", "X50", Decimal("215.00"))
    result = db.audit_and_store(conn, schedule, s_text, statement, t_text, other)
    assert result.created and count(conn, "expected_sets") == 2 and count(conn, "schedules") == 1


def test_re_importing_keeps_a_flag_someone_already_resolved(conn, sample):
    audited(conn, sample)
    db.set_status(conn, 1, "resolved", "paid in the next run")
    audited(conn, sample)
    assert conn.execute("SELECT status, note FROM discrepancies WHERE id = 1").fetchone()[:] == ("resolved", "paid in the next run")
    assert len(db.open_discrepancies(conn)) == 7


def test_review_items_are_stored_once(conn):
    from stubmatch.ocr import ReviewItem

    items = [ReviewItem("scan.png", 4, "LK2I1 ZZA", 61.0, "confidence below 70"), ReviewItem("llm", None, "Thanks!", None, "the model could not place this line")]
    assert db.store_review_items(conn, items) == 2 and db.store_review_items(conn, items) == 0
    assert count(conn, "review_items") == 2
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("INSERT INTO review_items (source, line, text, confidence, reason) VALUES ('x', 1, 't', 150, 'r')")


# ---- the query ---------------------------------------------------------------------------------------------------------

def test_the_open_query_lists_every_flag_with_its_amount_and_the_total_matches_the_net(conn, sample):
    audited(conn, sample)
    rows = db.open_discrepancies(conn)
    assert len(rows) == 8 and db.open_total(conn) == Decimal("-653.33") == sum(r.amount for r in rows)
    assert [r.amount for r in rows] == sorted((r.amount for r in rows), key=abs, reverse=True)
    top = rows[0]
    assert (top.trip, top.code, top.kind, top.amount, top.period, top.pilot) == ("TR1004", "PAY", "MISSING_TRIP", Decimal("-1260.00"), "2026-03", "0001")
    assert all(isinstance(r.amount, Decimal) and isinstance(r.expected, Decimal) for r in rows)


def test_resolving_a_flag_takes_it_off_the_open_list_and_stamps_the_time_by_trigger(conn, sample):
    audited(conn, sample)
    db.set_status(conn, 3, "resolved")
    assert len(db.open_discrepancies(conn)) == 7 and db.open_total(conn) == Decimal("606.67")  # -653.33 minus the -1260.00 flag closed
    assert conn.execute("SELECT resolved_at FROM discrepancies WHERE id = 3").fetchone()[0] is not None
    db.set_status(conn, 3, "open")
    assert conn.execute("SELECT resolved_at FROM discrepancies WHERE id = 3").fetchone()[0] is None and len(db.open_discrepancies(conn)) == 8
    db.set_status(conn, 3, "disputed")
    assert len(db.open_discrepancies(conn)) == 7
    with pytest.raises(KeyError):
        db.set_status(conn, 999, "resolved")


def test_open_total_drops_by_exactly_the_amount_of_the_flag_closed(conn, sample):
    audited(conn, sample)
    before = db.open_total(conn)
    flagged = next(r for r in db.open_discrepancies(conn) if r.id == 2)
    db.set_status(conn, 2, "resolved")
    assert db.open_total(conn) == before - flagged.amount == Decimal("-548.33")


def test_stored_lines_come_back_equal_to_what_went_in(conn, sample):
    schedule, s_text, statement, t_text, card = sample
    result = audited(conn, sample)
    set_id = conn.execute("SELECT expected_set_id FROM audits WHERE id = ?", (result.audit_id,)).fetchone()[0]
    assert db.load_expected(conn, set_id) == expected_lines(schedule, card)
    assert db.load_statement_lines(conn, result.statement_id) == list(statement.lines)
    assert from_cents(conn.execute("SELECT printed_total_cents FROM statements").fetchone()[0]) == statement.printed_total


@settings(max_examples=60, deadline=None)
@given(schedules(), pay_lines_any())
def test_the_open_total_is_always_the_difference_between_the_two_totals(schedule, lines):
    from stubmatch.rates import RateCard

    card = RateCard({("CA", "X50"): Decimal("210.00"), ("FO", "X50"): Decimal("142.00"), ("CA", "X70"): Decimal("228.50"), ("FO", "X70"): Decimal("155.00")}, 240, Decimal("2.15"), Decimal("1.5"))
    statement = Statement("0001", 2026, 3, tuple(lines), tuple(range(1, len(lines) + 1)), None, ())
    conn = db.connect(":memory:")
    try:
        result = db.audit_and_store(conn, schedule, "s", statement, "t", card)
        expected = expected_lines(schedule, card)
        assert db.open_total(conn) == sum((l.amount for l in lines), Decimal("0.00")) - sum((l.amount for l in expected), Decimal("0.00"))
        assert result.actual_total - result.expected_total == db.open_total(conn)
        rec = reconcile(expected, list(lines))
        assert len(db.open_discrepancies(conn)) == len(rec.discrepancies)
        again = db.audit_and_store(conn, schedule, "s", statement, "t", card)
        assert not again.created and len(db.open_discrepancies(conn)) == len(rec.discrepancies)
    finally:
        conn.close()


# ---- the command line --------------------------------------------------------------------------------------------------

def db_args(data, path, statement="statement.txt"):
    return ["db", "import", "--db", str(path), "--schedule", str(data / "schedule.txt"), "--statement", str(data / statement), "--rates", str(data / "rates.json")]


def test_the_db_commands_import_twice_list_and_resolve(capsys, data, tmp_path):
    path = tmp_path / "pay.sqlite"
    assert main(db_args(data, path)) == 0 and "stored: expected 9,976.79, actual 9,323.46, 8 open flags" in capsys.readouterr().out
    assert main(db_args(data, path)) == 0 and "already stored, nothing added" in capsys.readouterr().out
    assert main(["db", "open", "--db", str(path)]) == 0
    assert "8 open discrepancies, total -653.33" in capsys.readouterr().out
    assert main(["db", "resolve", "--db", str(path), "3", "--note", "checked"]) == 0
    capsys.readouterr()
    main(["db", "open", "--db", str(path), "--format", "json"])
    import json

    doc = json.loads(capsys.readouterr().out)
    assert len(doc["open"]) == 7 and doc["total"] == "606.67"
    assert main(["db", "resolve", "--db", str(path), "99"]) == 2


def test_the_db_import_refuses_an_input_with_errors_and_stores_nothing(capsys, data, tmp_path):
    bad = tmp_path / "bad.txt"
    bad.write_text((data / "statement_clean.txt").read_text(encoding="utf-8").replace("TOTAL GROSS 9976.79", "TOTAL GROSS 1.00"), encoding="utf-8")
    path = tmp_path / "pay.sqlite"
    args = db_args(data, path)
    args[args.index("--statement") + 1] = str(bad)
    assert main(args) == 2 and "nothing was stored" in capsys.readouterr().err
    conn = db.connect(path)
    assert count(conn, "statements") == 0
    conn.close()
