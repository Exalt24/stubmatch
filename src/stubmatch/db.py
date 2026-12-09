"""A local SQLite store for schedules, expected pay, statements, audits and discrepancy flags.

SQLite, not Postgres: the data is one pilot's own months, the store must work with no server and no network, and the
standard library ships it. The file is opened with foreign keys on, a write-ahead log and full synchronous writes, and
each import runs in one transaction, so a crash or a failed import leaves the previous state, never half a statement.

Money is whole cents (INTEGER) in the tables and Decimal in Python; `to_cents` refuses an amount with a fraction of a cent.
The schema is built by numbered migrations in `migrations/*.sql`, applied in order, each in its own transaction and
recorded with a checksum; changing a migration that was already applied is an error.

Importing is idempotent: a schedule or statement is keyed by the hash of its text with whitespace normalised, an audit by
(expected set, statement). Importing the same statement again adds no rows and keeps any discrepancy a person already
marked resolved.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from importlib import resources
from pathlib import Path

from .money import from_cents, to_cents
from .pay import PayLine, expected_lines
from .rates import RateCard
from .reconcile import reconcile
from .schedule import Schedule
from .statement import Statement


class MigrationError(RuntimeError):
    pass


def _migration_files() -> list[tuple[int, str, str]]:
    found = []
    for entry in resources.files("stubmatch").joinpath("migrations").iterdir():
        name = entry.name
        if name.endswith(".sql") and name[:3].isdigit():
            found.append((int(name[:3]), name, entry.read_text(encoding="utf-8")))
    return sorted(found)


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    """Open the store (creating the file), turn on the safety settings and apply any migration not yet applied."""
    conn = sqlite3.connect(str(path), isolation_level=None)  # transactions are explicit below
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply the migrations that are missing. Returns the versions applied now."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, "
                 "applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))")
    applied = {r["version"]: r["checksum"] for r in conn.execute("SELECT version, checksum FROM schema_migrations")}
    done = []
    files = _migration_files()
    if [v for v, _, _ in files] != list(range(1, len(files) + 1)):
        raise MigrationError("migration numbers must run 001, 002, 003 with no gap")
    for version, name, sql in files:
        checksum = _checksum(sql)
        if version in applied:
            if applied[version] != checksum:
                raise MigrationError(f"{name} was changed after it was applied; add a new migration instead")
            continue
        try:
            conn.execute("BEGIN")
            for statement in _split(sql):
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (?, ?, ?)", (version, name, checksum))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            conn.execute("ROLLBACK")
            raise MigrationError(f"{name} failed and was rolled back: {exc}") from exc
        done.append(version)
    return done


def _split(sql: str) -> list[str]:
    """Statements of a migration file. Triggers hold semicolons inside BEGIN ... END, so split with sqlite's own parser."""
    out, buffer = [], ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip() and not all(l.strip().startswith("--") or not l.strip() for l in buffer.splitlines()):
                out.append(buffer.strip())
            buffer = ""
    if buffer.strip() and not all(l.strip().startswith("--") or not l.strip() for l in buffer.splitlines()):
        out.append(buffer.strip())
    return out


def source_hash(text: str) -> str:
    """Hash of a document's text with whitespace normalised, so a re-saved copy counts as the same document."""
    normalised = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def rate_hash(card: RateCard) -> str:
    canonical = json.dumps({
        "hourly": sorted([k[0], k[1], str(v)] for k, v in card.hourly.items()), "min": card.min_daily_credit,
        "pdm": str(card.per_diem_per_hour), "prm": str(card.premium_multiplier),
    })
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _transaction(conn: sqlite3.Connection):
    class Tx:
        def __enter__(self):
            conn.execute("BEGIN")

        def __exit__(self, kind, value, tb):
            conn.execute("ROLLBACK" if kind else "COMMIT")
            return False

    return Tx()


def import_schedule(conn: sqlite3.Connection, schedule: Schedule, text: str) -> tuple[int, bool]:
    """Store a schedule once. Returns (id, created); the same text again returns the existing id and created False."""
    digest = source_hash(text)
    with _transaction(conn):
        row = conn.execute("SELECT id FROM schedules WHERE source_hash = ?", (digest,)).fetchone()
        if row:
            return row["id"], False
        sid = conn.execute(
            "INSERT INTO schedules (pilot, base, seat, fleet, year, month, source_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (schedule.pilot, schedule.base, schedule.seat, schedule.fleet, schedule.year, schedule.month, digest),
        ).lastrowid
        for trip in schedule.trips:
            tid = conn.execute(
                "INSERT INTO trips (schedule_id, trip_id, start_date, premium, fleet, block_min, credit_published_min, tafb_min) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, trip.trip_id, trip.start.isoformat(), int(trip.premium), trip.fleet, trip.block_total, trip.credit_published, trip.tafb),
            ).lastrowid
            for seq, leg in enumerate(trip.legs, start=1):
                conn.execute(
                    "INSERT INTO legs (trip_row, seq, flight, origin, dest, day, dep_min, arr_min, block_min, reg) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tid, seq, leg.flight, leg.origin, leg.dest, leg.day.isoformat(), leg.dep, leg.arr, leg.block, leg.reg),
                )
            for seq, lay in enumerate(trip.layovers, start=1):
                conn.execute("INSERT INTO layovers (trip_row, seq, station, minutes, hotel) VALUES (?, ?, ?, ?, ?)", (tid, seq, lay.station, lay.minutes, lay.hotel))
        return sid, True


def store_expected(conn: sqlite3.Connection, schedule_id: int, schedule: Schedule, card: RateCard) -> tuple[int, bool]:
    digest = rate_hash(card)
    with _transaction(conn):
        row = conn.execute("SELECT id FROM expected_sets WHERE schedule_id = ? AND rate_hash = ?", (schedule_id, digest)).fetchone()
        if row:
            return row["id"], False
        set_id = conn.execute("INSERT INTO expected_sets (schedule_id, rate_hash) VALUES (?, ?)", (schedule_id, digest)).lastrowid
        for seq, line in enumerate(expected_lines(schedule, card), start=1):
            conn.execute(
                "INSERT INTO expected_lines (set_id, seq, trip_id, code, minutes, rate_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (set_id, seq, line.trip, line.code, line.minutes, to_cents(line.rate), to_cents(line.amount)),
            )
        return set_id, True


def import_statement(conn: sqlite3.Connection, statement: Statement, text: str) -> tuple[int, bool]:
    digest = source_hash(text)
    with _transaction(conn):
        row = conn.execute("SELECT id FROM statements WHERE source_hash = ?", (digest,)).fetchone()
        if row:
            return row["id"], False
        total = None if statement.printed_total is None else to_cents(statement.printed_total)
        sid = conn.execute(
            "INSERT INTO statements (pilot, year, month, printed_total_cents, source_hash) VALUES (?, ?, ?, ?, ?)",
            (statement.pilot, statement.year, statement.month, total, digest),
        ).lastrowid
        for line, number in zip(statement.lines, statement.line_numbers):
            conn.execute(
                "INSERT INTO statement_lines (statement_id, line_no, trip_id, code, minutes, rate_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, number, line.trip, line.code, line.minutes, to_cents(line.rate), to_cents(line.amount)),
            )
        return sid, True


def _lines(conn: sqlite3.Connection, sql: str, key: int) -> list[PayLine]:
    return [PayLine(r["trip_id"], r["code"], r["minutes"], from_cents(r["rate_cents"]), from_cents(r["amount_cents"])) for r in conn.execute(sql, (key,))]


def load_expected(conn: sqlite3.Connection, set_id: int) -> list[PayLine]:
    return _lines(conn, "SELECT * FROM expected_lines WHERE set_id = ? ORDER BY seq", set_id)


def load_statement_lines(conn: sqlite3.Connection, statement_id: int) -> list[PayLine]:
    return _lines(conn, "SELECT * FROM statement_lines WHERE statement_id = ? ORDER BY line_no", statement_id)


@dataclass(frozen=True)
class AuditRecord:
    audit_id: int
    created: bool  # False when this (schedule, rates, statement) had been audited before
    schedule_id: int
    statement_id: int
    expected_total: Decimal
    actual_total: Decimal
    open_flags: int


def audit_and_store(conn: sqlite3.Connection, schedule: Schedule, schedule_text: str, statement: Statement, statement_text: str, card: RateCard) -> AuditRecord:
    """Import both documents, work out the expected lines, compare them with the statement and store each flag. Safe to repeat."""
    schedule_id, _ = import_schedule(conn, schedule, schedule_text)
    set_id, _ = store_expected(conn, schedule_id, schedule, card)
    statement_id, _ = import_statement(conn, statement, statement_text)
    with _transaction(conn):
        row = conn.execute("SELECT id, expected_total_cents, actual_total_cents FROM audits WHERE expected_set_id = ? AND statement_id = ?", (set_id, statement_id)).fetchone()
        created = row is None
        if created:
            result = reconcile(load_expected(conn, set_id), load_statement_lines(conn, statement_id))
            audit_id = conn.execute(
                "INSERT INTO audits (expected_set_id, statement_id, expected_total_cents, actual_total_cents) VALUES (?, ?, ?, ?)",
                (set_id, statement_id, to_cents(result.expected_total), to_cents(result.actual_total)),
            ).lastrowid
            for d in result.discrepancies:
                conn.execute(
                    "INSERT INTO discrepancies (audit_id, kind, trip_id, code, expected_cents, actual_cents, amount_cents, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (audit_id, d.kind, d.trip, d.code, to_cents(d.expected), to_cents(d.actual), to_cents(d.amount), d.detail),
                )
            exp_total, act_total = result.expected_total, result.actual_total
        else:
            audit_id = row["id"]
            exp_total, act_total = from_cents(row["expected_total_cents"]), from_cents(row["actual_total_cents"])
    open_flags = conn.execute("SELECT count(*) FROM discrepancies WHERE audit_id = ? AND status = 'open'", (audit_id,)).fetchone()[0]
    return AuditRecord(audit_id, created, schedule_id, statement_id, exp_total, act_total, open_flags)


@dataclass(frozen=True)
class OpenDiscrepancy:
    id: int
    pilot: str
    period: str
    trip: str
    code: str
    kind: str
    expected: Decimal
    actual: Decimal
    amount: Decimal
    detail: str


def open_discrepancies(conn: sqlite3.Connection) -> list[OpenDiscrepancy]:
    """Every open flag with its amount, biggest difference first."""
    rows = conn.execute("SELECT * FROM open_discrepancies ORDER BY abs(amount_cents) DESC, id").fetchall()
    return [
        OpenDiscrepancy(r["id"], r["pilot"], f"{r['year']}-{r['month']:02d}", r["trip_id"], r["code"], r["kind"],
                        from_cents(r["expected_cents"]), from_cents(r["actual_cents"]), from_cents(r["amount_cents"]), r["detail"])
        for r in rows
    ]


def open_total(conn: sqlite3.Connection) -> Decimal:
    return from_cents(conn.execute("SELECT coalesce(sum(amount_cents), 0) FROM open_discrepancies").fetchone()[0])


def set_status(conn: sqlite3.Connection, discrepancy_id: int, status: str, note: str | None = None) -> None:
    with _transaction(conn):
        changed = conn.execute("UPDATE discrepancies SET status = ?, note = coalesce(?, note) WHERE id = ?", (status, note, discrepancy_id)).rowcount
        if not changed:
            raise KeyError(f"no discrepancy {discrepancy_id}")


def store_review_items(conn: sqlite3.Connection, items) -> int:
    """Keep the manual review list (OCR or model reader). The same item from the same document is stored once. Returns rows added."""
    added = 0
    with _transaction(conn):
        for item in items:
            added += conn.execute(
                "INSERT OR IGNORE INTO review_items (source, line, text, confidence, reason) VALUES (?, ?, ?, ?, ?)",
                (item.source, item.line or 0, item.text, item.confidence, item.reason),
            ).rowcount
    return added
