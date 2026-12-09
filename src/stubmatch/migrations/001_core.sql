-- Schedules, expected pay, statements, audits and discrepancy flags. Money is stored as whole cents (INTEGER), never a float.

CREATE TABLE schedules (
    id INTEGER PRIMARY KEY,
    pilot TEXT NOT NULL CHECK (length(pilot) BETWEEN 1 AND 12),
    base TEXT NOT NULL CHECK (length(base) = 3),
    seat TEXT NOT NULL CHECK (seat IN ('CA', 'FO')),
    fleet TEXT NOT NULL,
    year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2100),
    month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    source_hash TEXT NOT NULL UNIQUE,
    imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE trips (
    id INTEGER PRIMARY KEY,
    schedule_id INTEGER NOT NULL REFERENCES schedules (id) ON DELETE CASCADE,
    trip_id TEXT NOT NULL CHECK (trip_id GLOB 'TR[0-9][0-9][0-9][0-9]'),
    start_date TEXT NOT NULL CHECK (start_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    premium INTEGER NOT NULL CHECK (premium IN (0, 1)),
    fleet TEXT,
    block_min INTEGER CHECK (block_min >= 0),
    credit_published_min INTEGER CHECK (credit_published_min >= 0),
    tafb_min INTEGER CHECK (tafb_min >= 0),
    UNIQUE (schedule_id, trip_id)
);

CREATE TABLE legs (
    id INTEGER PRIMARY KEY,
    trip_row INTEGER NOT NULL REFERENCES trips (id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    flight TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (length(origin) = 3),
    dest TEXT NOT NULL CHECK (length(dest) = 3),
    day TEXT NOT NULL,
    dep_min INTEGER NOT NULL CHECK (dep_min BETWEEN 0 AND 1439),
    arr_min INTEGER NOT NULL CHECK (arr_min BETWEEN 0 AND 1439),
    block_min INTEGER NOT NULL CHECK (block_min >= 0),
    reg TEXT NOT NULL,
    UNIQUE (trip_row, seq)
);

CREATE TABLE layovers (
    id INTEGER PRIMARY KEY,
    trip_row INTEGER NOT NULL REFERENCES trips (id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    station TEXT NOT NULL CHECK (length(station) = 3),
    minutes INTEGER NOT NULL CHECK (minutes > 0),
    hotel TEXT NOT NULL CHECK (length(hotel) > 0),
    UNIQUE (trip_row, seq)
);

-- One set of expected pay lines per (schedule, rate card). The hash says which card produced it.
CREATE TABLE expected_sets (
    id INTEGER PRIMARY KEY,
    schedule_id INTEGER NOT NULL REFERENCES schedules (id) ON DELETE CASCADE,
    rate_hash TEXT NOT NULL,
    UNIQUE (schedule_id, rate_hash)
);

CREATE TABLE expected_lines (
    id INTEGER PRIMARY KEY,
    set_id INTEGER NOT NULL REFERENCES expected_sets (id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    trip_id TEXT NOT NULL,
    code TEXT NOT NULL CHECK (code IN ('PAY', 'PRM', 'PDM')),
    minutes INTEGER NOT NULL CHECK (minutes >= 0),
    rate_cents INTEGER NOT NULL CHECK (rate_cents >= 0),
    amount_cents INTEGER NOT NULL,
    UNIQUE (set_id, seq)
);

CREATE TABLE statements (
    id INTEGER PRIMARY KEY,
    pilot TEXT NOT NULL,
    year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2100),
    month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    printed_total_cents INTEGER,
    source_hash TEXT NOT NULL UNIQUE,
    imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE statement_lines (
    id INTEGER PRIMARY KEY,
    statement_id INTEGER NOT NULL REFERENCES statements (id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL CHECK (line_no >= 1),
    trip_id TEXT NOT NULL,
    code TEXT NOT NULL CHECK (code IN ('PAY', 'PRM', 'PDM')),
    minutes INTEGER NOT NULL CHECK (minutes >= 0),
    rate_cents INTEGER NOT NULL CHECK (rate_cents >= 0),
    amount_cents INTEGER NOT NULL,
    UNIQUE (statement_id, line_no)
);

CREATE TABLE audits (
    id INTEGER PRIMARY KEY,
    expected_set_id INTEGER NOT NULL REFERENCES expected_sets (id) ON DELETE CASCADE,
    statement_id INTEGER NOT NULL REFERENCES statements (id) ON DELETE CASCADE,
    expected_total_cents INTEGER NOT NULL,
    actual_total_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (expected_set_id, statement_id)
);

CREATE TABLE discrepancies (
    id INTEGER PRIMARY KEY,
    audit_id INTEGER NOT NULL REFERENCES audits (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('MISSING_TRIP', 'MISSING_LINE', 'UNEXPECTED_TRIP', 'UNEXPECTED_LINE', 'DUPLICATE_LINE',
                                       'WRONG_RATE', 'SHORT_CREDIT', 'EXTRA_CREDIT', 'AMOUNT_MISMATCH')),
    trip_id TEXT NOT NULL,
    code TEXT NOT NULL CHECK (code IN ('PAY', 'PRM', 'PDM')),
    expected_cents INTEGER NOT NULL,
    actual_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'disputed')),
    -- the stored difference can never disagree with the two amounts beside it
    CHECK (amount_cents = actual_cents - expected_cents),
    UNIQUE (audit_id, trip_id, code)
);

CREATE INDEX idx_trips_start ON trips (start_date);
CREATE INDEX idx_expected_trip ON expected_lines (trip_id);
CREATE INDEX idx_statement_lines_trip ON statement_lines (trip_id);
CREATE INDEX idx_discrepancies_open ON discrepancies (audit_id) WHERE status = 'open';
CREATE INDEX idx_discrepancies_trip ON discrepancies (trip_id);

CREATE VIEW open_discrepancies AS
SELECT d.id AS id, a.id AS audit_id, s.pilot AS pilot, s.year AS year, s.month AS month,
       d.trip_id AS trip_id, d.code AS code, d.kind AS kind,
       d.expected_cents AS expected_cents, d.actual_cents AS actual_cents, d.amount_cents AS amount_cents, d.detail AS detail
FROM discrepancies d
JOIN audits a ON a.id = d.audit_id
JOIN expected_sets es ON es.id = a.expected_set_id
JOIN schedules s ON s.id = es.schedule_id
WHERE d.status = 'open';
