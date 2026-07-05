"""
Mock SAP System
------------------
Stands in for a real SAP system (e.g. an ACDOCA-backed GL extract accessed
via BAPI/OData). Backed by SQLite to genuinely behave like a relational
system: reads/writes are transactional, and the table has SAP-native column
names (see schema_mapping.py) rather than the sync engine's canonical schema.

Includes deliberate transient-failure injection (`FAILURE_RATE`) so the sync
engine's retry logic has something real to contend with, the same way a real
SAP RFC/OData call can time out or hit a lock under load.
"""

import random
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_sap.db"

# Probability that a write call raises a transient error, to exercise retries.
FAILURE_RATE = 0.15


class TransientSAPError(Exception):
    """Simulates a recoverable SAP-side error (RFC timeout, table lock, etc.)."""
    pass


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gl_line_items (
            KOSTL TEXT NOT NULL,
            HKONT TEXT NOT NULL,
            GJAHR INTEGER NOT NULL,
            POPER INTEGER NOT NULL,
            KTEXT TEXT,
            HKONT_TXT TEXT,
            WTGBTR REAL,
            BUDAT_VAL REAL,
            WAERS TEXT,
            LAEDA TEXT,
            PRIMARY KEY (KOSTL, HKONT, GJAHR, POPER)
        )
    """)
    return conn


def get_all() -> list[dict]:
    conn = _connect()
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM gl_line_items").fetchall()]
    conn.close()
    return rows


def get(department_code: str, gl_account: str, fiscal_year: int, fiscal_month: int) -> dict | None:
    conn = _connect()
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM gl_line_items WHERE KOSTL=? AND HKONT=? AND GJAHR=? AND POPER=?",
        (department_code, gl_account, fiscal_year, fiscal_month),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def upsert(sap_record: dict, simulate_latency: bool = True, simulate_failure: bool = True) -> None:
    """
    Write (insert or update) a record using SAP-native field names.
    Raises TransientSAPError at FAILURE_RATE to simulate a flaky RFC call --
    callers are expected to wrap this with retry logic, not swallow it.
    Set simulate_failure=False for seeding/setup writes that shouldn't be
    subject to injected failures.
    """
    if simulate_latency:
        time.sleep(random.uniform(0.01, 0.05))
    if simulate_failure and random.random() < FAILURE_RATE:
        raise TransientSAPError(
            f"RFC_COMMUNICATION_FAILURE writing KOSTL={sap_record.get('KOSTL')} "
            f"HKONT={sap_record.get('HKONT')}"
        )

    conn = _connect()
    conn.execute("""
        INSERT INTO gl_line_items (KOSTL, HKONT, GJAHR, POPER, KTEXT, HKONT_TXT,
                                    WTGBTR, BUDAT_VAL, WAERS, LAEDA)
        VALUES (:KOSTL, :HKONT, :GJAHR, :POPER, :KTEXT, :HKONT_TXT,
                :WTGBTR, :BUDAT_VAL, :WAERS, :LAEDA)
        ON CONFLICT (KOSTL, HKONT, GJAHR, POPER) DO UPDATE SET
            KTEXT=excluded.KTEXT,
            HKONT_TXT=excluded.HKONT_TXT,
            WTGBTR=excluded.WTGBTR,
            BUDAT_VAL=excluded.BUDAT_VAL,
            WAERS=excluded.WAERS,
            LAEDA=excluded.LAEDA
    """, sap_record)
    conn.commit()
    conn.close()


def reset():
    """Drop and recreate the table -- useful for demos/tests."""
    conn = _connect()
    conn.execute("DROP TABLE IF EXISTS gl_line_items")
    conn.commit()
    conn.close()
    _connect()
