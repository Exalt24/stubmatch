-- When a discrepancy was closed: stamped by the database itself, so no caller can forget it or fake it.

ALTER TABLE discrepancies ADD COLUMN resolved_at TEXT;

CREATE TRIGGER trg_discrepancy_resolved AFTER UPDATE OF status ON discrepancies
WHEN NEW.status = 'resolved' AND OLD.status != 'resolved'
BEGIN
    UPDATE discrepancies SET resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = NEW.id;
END;

CREATE TRIGGER trg_discrepancy_reopened AFTER UPDATE OF status ON discrepancies
WHEN NEW.status != 'resolved' AND OLD.status = 'resolved'
BEGIN
    UPDATE discrepancies SET resolved_at = NULL WHERE id = NEW.id;
END;
