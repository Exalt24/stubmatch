-- The manual review list from OCR and the model reader, kept so a person can work through it later.

CREATE TABLE review_items (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    line INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 100),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- the same unreadable line from the same document is stored once, so re-importing a document adds nothing
    UNIQUE (source, line, text)
);

CREATE INDEX idx_review_open ON review_items (source) WHERE status = 'open';

ALTER TABLE discrepancies ADD COLUMN note TEXT;
