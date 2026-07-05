# Vendor-to-Internal Sync Engine

A bidirectional sync engine that keeps a mock SAP system (relational, ACID)
and a mock Anaplan system (JSON/REST-style planning tool) consistent with
each other — handling schema translation, field-level conflict resolution,
retries against flaky vendor APIs, and full audit logging of every decision.

## Why this shape

This is deliberately built to demonstrate **systems-integration thinking**,
not app-building: the two mock systems are intentionally different in kind
(SQL vs. JSON-document, different field names, different failure modes) the
way real vendor pairs actually are, and the hard part — conflict resolution
— is treated as a first-class design problem with explicit business rules,
not an afterthought.

## Architecture

```
┌─────────────┐                                      ┌──────────────┐
│  Mock SAP    │◀────────────┐        ┌──────────────▶│ Mock Anaplan │
│  (SQLite,    │             │        │                │ (JSON file,  │
│  ACDOCA-     │      ┌──────┴────────┴──────┐         │ REST-style)  │
│  style)      │      │   Sync Engine Core     │        │              │
└─────────────┘      │  1. Fetch + translate  │        └──────────────┘
                      │     to canonical schema│
                      │  2. Diff comparable     │
                      │     fields              │
                      │  3. Resolve conflicts   │──────▶ Audit Log
                      │     (ownership + LWW)   │        (every field
                      │  4. Write back through  │         decision,
                      │     retry-with-backoff  │         win reason,
                      └────────────────────────┘         write outcome)
```

## Repo layout

```
schema-mapping/    Canonical schema + bidirectional SAP/Anaplan field translation
mock-systems/      Mock SAP (SQLite) and mock Anaplan (JSON) with injected transient failures
sync-engine/       Core orchestrator: diff detection, conflict resolution, retry logic
audit-log/         Queryable log of every sync decision
tests/             Seed data generator + automated test suite
docs/              (reserved for architecture notes)
```

## Conflict resolution rules

- **`actual_amount`** is owned by **SAP** — actuals originate from real GL
  postings; Anaplan's copy is a mirror.
- **`budget_amount`** is owned by **Anaplan** — budget/plan figures
  originate from the planning process; SAP's copy is a mirror.
- Everything else (department name, GL account name, currency) falls back
  to **last-write-wins** based on each system's modification timestamp,
  since neither system is inherently authoritative for descriptive fields.

This mirrors how real vendor-sync tools are built: a small number of fields
need explicit business rules because getting them wrong has financial
consequences; everything else can safely use recency.

## Running it

```bash
# 1. Seed both mock systems with realistic, deliberately drifted data
cd tests && python3 seed_data.py

# 2. Run a sync pass
cd ../sync-engine && python3 sync_core.py

# 3. Run it again -- should show zero conflicts (idempotency)
python3 sync_core.py

# 4. Run the full test suite
cd ../tests && python3 -m unittest test_sync_engine -v
```

## Design decisions worth calling out

- **Idempotency is load-bearing, not incidental.** Two real bugs were found
  and fixed during development by testing "run sync twice, expect the
  second pass to be a no-op": (1) writing a resolved field naively copied
  the *source* record's other fields onto the target, silently clobbering
  fields the target actually owned; (2) when a single record had multiple
  conflicting fields destined for the same target, each field-write started
  from the same stale snapshot instead of accumulating prior writes within
  the same pass, causing lost updates. Both are exactly the class of bug
  that "looks correct in a demo" and breaks in production — the automated
  test suite now encodes both regressions permanently.
- **Retry is generic, not vendor-specific.** `retry.py` wraps any zero-arg
  callable with exponential backoff; it doesn't know or care whether it's
  talking to SAP or Anaplan, only which exception type is retryable for
  that call site.
- **The audit log is queryable, not just a print statement.** Every
  field-level decision (who won, why, what was written where, how many
  retries it took) lands in SQLite specifically so "why did this number
  change" has a real answer in production, not just in a demo.
- **Batch reconciliation, not event streaming** — `run_sync()` does a full
  state comparison each call, which is the simplest version to reason about
  and test correctly. The same diff/resolve/retry/audit primitives would
  carry over unchanged to an event-driven design (e.g. triggered per
  webhook from either vendor); that's a scaling change, not a redesign.

## Extending toward production

- Swap `mock_sap.py`'s SQLite layer for a real SAP RFC/OData client — the
  function signatures (`get_all`, `get`, `upsert`) are the seam.
- Swap `mock_anaplan.py`'s JSON file for Anaplan's real Transactional API —
  same seam.
- Replace `run_sync()`'s full-state fetch with incremental fetches (e.g.
  SAP change pointers, Anaplan's delta export) once volume requires it;
  the diff/resolve/retry/audit logic downstream doesn't change.
- Add a scheduler (Cloud Scheduler, cron, Airflow) to call `run_sync()` on
  an interval, and alerting on `writes_failed > 0` in the returned stats.
