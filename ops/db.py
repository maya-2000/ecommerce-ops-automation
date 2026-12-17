"""
The operations database (SQLite, one file: data/ops.db).

This is where the workflows keep their own records. It is separate from the
"store" (data/store.db), the same way a real ops tool is separate from Shopify.

Tables, in plain words:
  runs            one row per workflow run, with a checkpoint so a crashed run can resume
  processed       every event already handled (this is what stops duplicates)
  findings        every problem a check found
  approvals       the human approval queue (AI and rule suggestions wait here)
  exceptions      problem orders and who they were routed to
  dead_letters    items that still failed after retries, kept so nothing is lost
  audit_log       who/what did what, and when
Every table has a client_id column, so one client's rows never mix with another's.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))
OPS_DB = os.path.join(DATA_DIR, "ops.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, workflow TEXT NOT NULL,
    status TEXT NOT NULL,             -- running / completed / crashed
    next_index INTEGER NOT NULL DEFAULT 0,   -- checkpoint: first item NOT yet done
    total_items INTEGER, started_at TEXT, finished_at TEXT, stats TEXT
);
CREATE TABLE IF NOT EXISTS processed (
    client_id TEXT NOT NULL, workflow TEXT NOT NULL, event_key TEXT NOT NULL,
    run_id TEXT, processed_at TEXT,
    PRIMARY KEY (client_id, workflow, event_key)   -- the database itself refuses duplicates
);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY, client_id TEXT NOT NULL, workflow TEXT NOT NULL,
    run_id TEXT, entity_id TEXT NOT NULL, error_type TEXT NOT NULL,
    severity TEXT NOT NULL,           -- block / review / info
    detail TEXT, created_at TEXT,
    UNIQUE (client_id, workflow, entity_id, error_type)
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY, client_id TEXT NOT NULL, workflow TEXT NOT NULL,
    entity_id TEXT NOT NULL, entity_version TEXT, field TEXT NOT NULL,
    current_value TEXT, proposed_value TEXT, source TEXT, reason TEXT,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending / approved / rejected / applied / conflict
    created_at TEXT, decided_by TEXT, decided_at TEXT, applied_at TEXT,
    UNIQUE (client_id, workflow, entity_id, field, proposed_value)
);
CREATE TABLE IF NOT EXISTS exceptions (
    id INTEGER PRIMARY KEY, client_id TEXT NOT NULL, order_id TEXT NOT NULL,
    exception_type TEXT NOT NULL, route_to TEXT NOT NULL, method TEXT,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT, resolved_at TEXT, resolved_by TEXT,
    UNIQUE (client_id, order_id, exception_type)
);
CREATE TABLE IF NOT EXISTS dead_letters (
    id INTEGER PRIMARY KEY, client_id TEXT NOT NULL, workflow TEXT NOT NULL,
    run_id TEXT, entity_id TEXT, payload TEXT, error TEXT, attempts INTEGER,
    status TEXT NOT NULL DEFAULT 'open',      -- open / replayed
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY, ts TEXT NOT NULL, client_id TEXT, run_id TEXT,
    actor TEXT NOT NULL,              -- system / rule / ai:mock / ai:claude / human:<name>
    action TEXT NOT NULL, entity_id TEXT, detail TEXT
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    """Open the ops database and make sure all tables exist."""
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(path or OPS_DB)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def audit(conn, client_id, actor, action, entity_id=None, detail=None, run_id=None):
    """Write one line to the audit trail. Called for every check, suggestion, decision and action."""
    conn.execute(
        "INSERT INTO audit_log (ts, client_id, run_id, actor, action, entity_id, detail) VALUES (?,?,?,?,?,?,?)",
        (now_iso(), client_id, run_id, actor, action, entity_id,
         json.dumps(detail) if detail is not None else None),
    )


def insert_ignore(conn, table, row):
    """Insert a row; if an identical record already exists (UNIQUE rule), do nothing.
    Returns True if a new row was written. This is the second layer of duplicate protection."""
    cols = ",".join(row)
    marks = ",".join("?" * len(row))
    cur = conn.execute(f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({marks})", list(row.values()))
    return cur.rowcount == 1
