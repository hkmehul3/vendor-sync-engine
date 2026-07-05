"""
Seed Data Generator
----------------------
Populates mock SAP and mock Anaplan with data that deliberately overlaps
but has drifted -- some records identical, some with conflicting fields,
some existing in only one system -- so the sync engine has realistic work
to do. Mirrors the kind of drift you'd actually see: SAP has more recent
actuals than Anaplan's mirror, Anaplan has more recent budget revisions
than SAP's mirror, and a few records simply haven't been created on one
side yet.
"""

import random
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mock-systems"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "schema-mapping"))

import mock_sap
import mock_anaplan
import schema_mapping as sm

random.seed(7)

DEPARTMENTS = [("ENG", "Engineering"), ("SLS", "Sales"), ("MKT", "Marketing"), ("OPS", "Operations")]
GL_ACCOUNTS = [("6000", "Salaries & Wages"), ("6200", "Software & Subscriptions"), ("6700", "Cloud Infrastructure")]
FISCAL_YEAR = 2026
FISCAL_MONTHS = [4, 5, 6]


def _ts(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def seed():
    mock_sap.reset()
    mock_anaplan.reset()

    created_sap_only = 0
    created_anaplan_only = 0
    created_both_matching = 0
    created_both_conflicting = 0

    for dept_code, dept_name in DEPARTMENTS:
        for gl_code, gl_name in GL_ACCOUNTS:
            for month in FISCAL_MONTHS:
                base_budget = round(random.uniform(20_000, 90_000), 2)
                base_actual = round(base_budget * random.uniform(0.9, 1.1), 2)
                scenario = random.random()

                canonical = {
                    "department_code": dept_code,
                    "department_name": dept_name,
                    "gl_account": gl_code,
                    "gl_account_name": gl_name,
                    "fiscal_year": FISCAL_YEAR,
                    "fiscal_month": month,
                    "budget_amount": base_budget,
                    "actual_amount": base_actual,
                    "currency": "USD",
                }

                if scenario < 0.10:
                    # Exists only in SAP (e.g. a GL posting landed before Anaplan sync ran)
                    sap_rec = sm.canonical_to_sap({**canonical, "modified_at": _ts(1)})
                    mock_sap.upsert(sap_rec, simulate_latency=False, simulate_failure=False)
                    created_sap_only += 1

                elif scenario < 0.20:
                    # Exists only in Anaplan (e.g. a new budget line not yet posted to SAP)
                    anaplan_rec = sm.canonical_to_anaplan({**canonical, "modified_at": _ts(1)})
                    mock_anaplan.upsert(anaplan_rec, simulate_latency=False, simulate_failure=False)
                    created_anaplan_only += 1

                elif scenario < 0.55:
                    # Exists in both, identical -- no conflict expected
                    sap_rec = sm.canonical_to_sap({**canonical, "modified_at": _ts(5)})
                    anaplan_rec = sm.canonical_to_anaplan({**canonical, "modified_at": _ts(5)})
                    mock_sap.upsert(sap_rec, simulate_latency=False, simulate_failure=False)
                    mock_anaplan.upsert(anaplan_rec, simulate_latency=False, simulate_failure=False)
                    created_both_matching += 1

                else:
                    # Exists in both, but drifted -- SAP has newer actuals,
                    # Anaplan has newer budget, plus a stale name mismatch.
                    sap_canonical = {
                        **canonical,
                        "actual_amount": round(base_actual * random.uniform(1.05, 1.25), 2),
                        "modified_at": _ts(1),  # SAP updated recently
                    }
                    anaplan_canonical = {
                        **canonical,
                        "budget_amount": round(base_budget * random.uniform(0.85, 1.15), 2),
                        "department_name": dept_name + " (Old Name)",  # stale text field
                        "modified_at": _ts(3),  # Anaplan updated a bit less recently
                    }
                    sap_rec = sm.canonical_to_sap(sap_canonical)
                    anaplan_rec = sm.canonical_to_anaplan(anaplan_canonical)
                    mock_sap.upsert(sap_rec, simulate_latency=False, simulate_failure=False)
                    mock_anaplan.upsert(anaplan_rec, simulate_latency=False, simulate_failure=False)
                    created_both_conflicting += 1

    print(f"Seeded: {created_sap_only} SAP-only, {created_anaplan_only} Anaplan-only, "
          f"{created_both_matching} matching, {created_both_conflicting} conflicting")


if __name__ == "__main__":
    seed()
