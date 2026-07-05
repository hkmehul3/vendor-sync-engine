"""
Sync Engine Core
------------------
Orchestrates a bidirectional sync pass between mock SAP and mock Anaplan:

  1. Fetch full state from both systems, translated to the canonical schema
  2. For records that exist in only one system: create them in the other
  3. For records that exist in both: diff comparable fields, resolve any
     conflicts using field-ownership + last-write-wins rules, and write the
     winning value back to whichever system doesn't already have it
  4. Every write goes through retry-with-backoff (both mocks inject
     transient failures), and every field-level decision is recorded in the
     audit log -- including whether the write ultimately succeeded, and how
     many retries it took

This is written as a single-pass batch sync (call run_sync() and it
reconciles current state) rather than an event-stream, since that's the
simplest correct version to reason about and test; the same diff/resolve/
retry/audit primitives would carry over to a streaming design (e.g.
triggered per-webhook from either vendor) without changing the core logic.
"""

import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mock-systems"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "schema-mapping"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "audit-log"))

import mock_sap
import mock_anaplan
import schema_mapping as sm
import conflict_resolution as cr
import audit_logger
from retry import with_retries, RetryExhaustedError


def _now():
    return datetime.now(timezone.utc).isoformat()


def _fetch_canonical():
    sap_raw = mock_sap.get_all()
    anaplan_raw = mock_anaplan.get_all()

    sap_by_key = {}
    for rec in sap_raw:
        canonical = sm.sap_to_canonical(rec)
        sap_by_key[sm.record_key(canonical)] = canonical

    anaplan_by_key = {}
    for rec in anaplan_raw:
        canonical = sm.anaplan_to_canonical(rec)
        anaplan_by_key[sm.record_key(canonical)] = canonical

    return sap_by_key, anaplan_by_key


def _write_to_sap(canonical_record: dict, key, field: str):
    sap_record = sm.canonical_to_sap(canonical_record)
    sap_record["LAEDA"] = _now()

    def _do_write():
        mock_sap.upsert(sap_record)

    try:
        _, attempts = with_retries(_do_write, retryable_exceptions=(mock_sap.TransientSAPError,))
        return "success", attempts
    except RetryExhaustedError as e:
        return "failed", e.attempts


def _write_to_anaplan(canonical_record: dict, key, field: str):
    anaplan_record = sm.canonical_to_anaplan(canonical_record)
    anaplan_record["lastModified"] = _now()

    def _do_write():
        mock_anaplan.upsert(anaplan_record)

    try:
        _, attempts = with_retries(_do_write, retryable_exceptions=(mock_anaplan.TransientAnaplanError,))
        return "success", attempts
    except RetryExhaustedError as e:
        return "failed", e.attempts


def _create_missing(canonical_record: dict, target_system: str):
    """A record exists in one system but not the other -- create it, no conflict."""
    key = sm.record_key(canonical_record)
    if target_system == "ANAPLAN":
        status, attempts = _write_to_anaplan(canonical_record, key, field="__create__")
    else:
        status, attempts = _write_to_sap(canonical_record, key, field="__create__")

    audit_logger.log_resolution(
        record_key=key, field="__record_created__",
        sap_value=None, anaplan_value=None,
        winner_system="SOURCE" if target_system == "ANAPLAN" else "SOURCE",
        winning_value=None,
        reason=f"record missing in {target_system}, created from source system",
        write_target=target_system, write_status=status, retry_count=attempts,
    )
    return status


def run_sync() -> dict:
    sap_by_key, anaplan_by_key = _fetch_canonical()

    all_keys = set(sap_by_key.keys()) | set(anaplan_by_key.keys())

    stats = {
        "total_keys": len(all_keys),
        "created_in_sap": 0,
        "created_in_anaplan": 0,
        "records_with_conflicts": 0,
        "fields_resolved": 0,
        "writes_succeeded": 0,
        "writes_failed": 0,
    }

    for key in sorted(all_keys):
        sap_rec = sap_by_key.get(key)
        anaplan_rec = anaplan_by_key.get(key)

        # Case 1: exists only in one system -> create in the other
        if sap_rec is None:
            status = _create_missing(anaplan_rec, target_system="SAP")
            stats["created_in_sap"] += 1
            stats["writes_succeeded" if status == "success" else "writes_failed"] += 1
            continue
        if anaplan_rec is None:
            status = _create_missing(sap_rec, target_system="ANAPLAN")
            stats["created_in_anaplan"] += 1
            stats["writes_succeeded" if status == "success" else "writes_failed"] += 1
            continue

        # Case 2: exists in both -> diff and resolve conflicts
        differences = cr.diff(sap_rec, anaplan_rec)
        if not differences:
            continue

        stats["records_with_conflicts"] += 1
        resolutions = cr.resolve_all(
            differences,
            sap_modified_at=sap_rec.get("modified_at"),
            anaplan_modified_at=anaplan_rec.get("modified_at"),
        )

        # Running working copies of each target record, updated as fields are
        # resolved. A record can have multiple conflicting fields destined for
        # the same target (e.g. both department_name and the actual_amount
        # mirror need writing to Anaplan); if each field-write started fresh
        # from the original fetched snapshot instead of the previous
        # field-write's result, later writes in this same pass would silently
        # undo earlier ones.
        sap_working = dict(sap_rec)
        anaplan_working = dict(anaplan_rec)

        for field, resolution in resolutions.items():
            stats["fields_resolved"] += 1
            winner_system = resolution["winner_system"]
            winning_value = resolution["winning_value"]
            sap_val, anaplan_val = differences[field]

            # Write the winning value to whichever system doesn't have it,
            # patching the target's accumulated working copy (see note above).
            write_target = "ANAPLAN" if winner_system == "SAP" else "SAP"
            merged_record = anaplan_working if write_target == "ANAPLAN" else sap_working
            merged_record[field] = winning_value

            if write_target == "ANAPLAN":
                status, attempts = _write_to_anaplan(merged_record, key, field)
            else:
                status, attempts = _write_to_sap(merged_record, key, field)

            stats["writes_succeeded" if status == "success" else "writes_failed"] += 1

            audit_logger.log_resolution(
                record_key=key, field=field,
                sap_value=sap_val, anaplan_value=anaplan_val,
                winner_system=winner_system, winning_value=winning_value,
                reason=resolution["reason"],
                write_target=write_target, write_status=status, retry_count=attempts,
            )

    return stats


if __name__ == "__main__":
    result = run_sync()
    print("Sync pass complete:")
    for k, v in result.items():
        print(f"  {k}: {v}")
