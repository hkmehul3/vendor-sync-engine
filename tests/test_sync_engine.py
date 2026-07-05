"""
Test Suite
------------
Covers the properties that actually matter for a sync engine:
  - field ownership rules are applied regardless of timestamps
  - last-write-wins is applied correctly for non-owned fields
  - retry logic eventually succeeds against a flaky dependency, and gives up
    after max_attempts against a permanently broken one
  - a full sync pass converges to zero conflicts, and running it again is a
    true no-op (idempotency) -- this is the property that would have caught
    both bugs found during manual testing of this project
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sync-engine"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mock-systems"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "schema-mapping"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "audit-log"))

import conflict_resolution as cr
from retry import with_retries, RetryExhaustedError
import mock_sap
import mock_anaplan
import sync_core
import seed_data


class TestConflictResolution(unittest.TestCase):
    def test_field_ownership_ignores_timestamps(self):
        # Anaplan modified far more recently, but actual_amount is SAP-owned --
        # SAP must still win.
        result = cr.resolve_field(
            "actual_amount", sap_value=100.0, anaplan_value=999.0,
            sap_modified_at="2020-01-01T00:00:00+00:00",
            anaplan_modified_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(result["winner_system"], "SAP")
        self.assertEqual(result["winning_value"], 100.0)

    def test_field_ownership_budget_favors_anaplan(self):
        result = cr.resolve_field(
            "budget_amount", sap_value=500.0, anaplan_value=600.0,
            sap_modified_at="2026-01-01T00:00:00+00:00",
            anaplan_modified_at="2020-01-01T00:00:00+00:00",
        )
        self.assertEqual(result["winner_system"], "ANAPLAN")
        self.assertEqual(result["winning_value"], 600.0)

    def test_last_write_wins_for_non_owned_field(self):
        result = cr.resolve_field(
            "department_name", sap_value="Engineering", anaplan_value="Eng (old)",
            sap_modified_at="2026-06-01T00:00:00+00:00",
            anaplan_modified_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(result["winner_system"], "SAP")
        self.assertEqual(result["winning_value"], "Engineering")

    def test_diff_only_flags_differing_fields(self):
        sap_rec = {"department_name": "Eng", "budget_amount": 100, "actual_amount": 90,
                   "gl_account_name": "Salaries", "currency": "USD"}
        anaplan_rec = {"department_name": "Eng", "budget_amount": 150, "actual_amount": 90,
                       "gl_account_name": "Salaries", "currency": "USD"}
        differences = cr.diff(sap_rec, anaplan_rec)
        self.assertEqual(list(differences.keys()), ["budget_amount"])


class TestRetry(unittest.TestCase):
    def test_succeeds_after_transient_failures(self):
        calls = {"count": 0}

        def flaky():
            calls["count"] += 1
            if calls["count"] < 3:
                raise ValueError("transient")
            return "ok"

        result, attempts = with_retries(flaky, max_attempts=5, base_delay=0.001)
        self.assertEqual(result, "ok")
        self.assertEqual(attempts, 3)

    def test_gives_up_after_max_attempts(self):
        def always_fails():
            raise ValueError("permanent")

        with self.assertRaises(RetryExhaustedError):
            with_retries(always_fails, max_attempts=3, base_delay=0.001)


class TestSyncConvergence(unittest.TestCase):
    def setUp(self):
        seed_data.seed()

    def test_first_pass_resolves_all_seeded_conflicts(self):
        stats = sync_core.run_sync()
        self.assertGreater(stats["records_with_conflicts"], 0)
        self.assertEqual(stats["writes_failed"], 0)

    def test_second_pass_is_a_true_no_op(self):
        sync_core.run_sync()  # first pass resolves seeded drift
        stats = sync_core.run_sync()  # second pass should find nothing left
        self.assertEqual(stats["records_with_conflicts"], 0)
        self.assertEqual(stats["fields_resolved"], 0)
        self.assertEqual(stats["created_in_sap"], 0)
        self.assertEqual(stats["created_in_anaplan"], 0)

    def test_synced_systems_fully_agree(self):
        sync_core.run_sync()
        sap_by_key, anaplan_by_key = sync_core._fetch_canonical()
        common_keys = set(sap_by_key) & set(anaplan_by_key)
        self.assertGreater(len(common_keys), 0)
        for key in common_keys:
            for field in ["budget_amount", "actual_amount", "department_name",
                          "gl_account_name", "currency"]:
                self.assertEqual(
                    sap_by_key[key][field], anaplan_by_key[key][field],
                    f"Field '{field}' mismatched for key {key} after sync",
                )

    def test_all_records_exist_in_both_systems_after_sync(self):
        sync_core.run_sync()
        sap_by_key, anaplan_by_key = sync_core._fetch_canonical()
        self.assertEqual(set(sap_by_key.keys()), set(anaplan_by_key.keys()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
