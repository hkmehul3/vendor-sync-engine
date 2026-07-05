"""
Mock Anaplan System
----------------------
Stands in for a real Anaplan model accessed via its Transactional/Bulk API.
Unlike SAP (relational, ACID), planning tools like Anaplan are typically
accessed as a document/REST API returning JSON line items -- so this mock is
backed by a flat JSON file rather than SQL, to reflect that different shape
honestly rather than pretending both vendors look the same underneath.

Includes its own independent transient-failure injection, since Anaplan API
rate limits/timeouts are a different failure mode than SAP RFC errors, but
need the same retry treatment from the sync engine.
"""

import json
import random
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_anaplan.json"

FAILURE_RATE = 0.15


class TransientAnaplanError(Exception):
    """Simulates a recoverable Anaplan API error (429 rate limit, 503, etc.)."""
    pass


def _load() -> dict:
    if not DB_PATH.exists():
        return {}
    with open(DB_PATH) as f:
        return json.load(f)


def _save(store: dict):
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(DB_PATH, "w") as f:
        json.dump(store, f, indent=2)


def _key(dept: str, account: str, year: int, period: int) -> str:
    return f"{dept}|{account}|{year}|{period}"


def get_all() -> list[dict]:
    return list(_load().values())


def get(department_code: str, gl_account: str, fiscal_year: int, fiscal_month: int) -> dict | None:
    store = _load()
    return store.get(_key(department_code, gl_account, fiscal_year, fiscal_month))


def upsert(anaplan_record: dict, simulate_latency: bool = True, simulate_failure: bool = True) -> None:
    """
    Write (insert or update) a record using Anaplan-native field names.
    Raises TransientAnaplanError at FAILURE_RATE to simulate a flaky API call.
    Set simulate_failure=False for seeding/setup writes that shouldn't be
    subject to injected failures.
    """
    if simulate_latency:
        time.sleep(random.uniform(0.01, 0.05))
    if simulate_failure and random.random() < FAILURE_RATE:
        raise TransientAnaplanError(
            f"429 Too Many Requests writing dept={anaplan_record.get('dept')} "
            f"account={anaplan_record.get('account')}"
        )

    store = _load()
    key = _key(
        anaplan_record["dept"], anaplan_record["account"],
        anaplan_record["year"], anaplan_record["period"],
    )
    store[key] = anaplan_record
    _save(store)


def reset():
    _save({})
