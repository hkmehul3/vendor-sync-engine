"""
Audit Logger
--------------
Every sync decision (a field being written to one system because the other
system's value won) is recorded here. This is what makes a sync engine
operable in production: when a finance user asks "why did my Anaplan budget
number change overnight," this log has the answer -- which field, which
system won, why, and whether the write succeeded on the first try or needed
retries.

Backed by SQLite so the log itself is queryable (e.g. "show me every
conflict on actual_amount in the last week").
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "audit_log.db"


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            record_key TEXT NOT NULL,
            field TEXT NOT NULL,
            sap_value TEXT,
            anaplan_value TEXT,
            winner_system TEXT NOT NULL,
            winning_value TEXT,
            reason TEXT NOT NULL,
            write_target TEXT,
            write_status TEXT,
            retry_count INTEGER DEFAULT 0
        )
    """)
    return conn


def log_resolution(record_key: tuple, field: str, sap_value, anaplan_value,
                    winner_system: str, winning_value, reason: str,
                    write_target: str = None, write_status: str = None,
                    retry_count: int = 0):
    conn = _connect()
    conn.execute("""
        INSERT INTO audit_log (timestamp, record_key, field, sap_value, anaplan_value,
                                winner_system, winning_value, reason, write_target,
                                write_status, retry_count)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        datetime.now(timezone.utc).isoformat(),
        json.dumps(record_key),
        field,
        str(sap_value), str(anaplan_value),
        winner_system, str(winning_value), reason,
        write_target, write_status, retry_count,
    ))
    conn.commit()
    conn.close()


def fetch_all(limit: int = 200) -> list[dict]:
    conn = _connect()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def fetch_for_key(record_key: tuple) -> list[dict]:
    conn = _connect()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE record_key = ? ORDER BY id ASC",
        (json.dumps(record_key),),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def reset():
    conn = _connect()
    conn.execute("DROP TABLE IF EXISTS audit_log")
    conn.commit()
    conn.close()
    _connect()
