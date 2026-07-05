"""
Conflict Resolution
---------------------
Two resolution strategies, applied per field:

1. Field ownership (schema_mapping.FIELD_OWNERSHIP) -- for fields where one
   system is inherently authoritative regardless of recency:
     - actual_amount is owned by SAP (it originates from real GL postings;
       Anaplan's copy is a mirror that may lag or be manually overridden)
     - budget_amount is owned by Anaplan (it originates from the planning
       process; SAP's copy is a mirror for reporting convenience)

2. Last-write-wins -- for every other field (names, text descriptions,
   currency, etc.) where neither system is inherently "more correct," the
   most recently modified value wins.

This mirrors how real vendor-sync tools are actually built: a handful of
fields need real business rules because getting them wrong has financial
consequences, and everything else can safely fall back to recency.
"""

from datetime import datetime

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "schema-mapping"))
from schema_mapping import FIELD_OWNERSHIP, KEY_FIELDS

# Fields compared for conflicts (everything except the natural key itself).
COMPARABLE_FIELDS = [
    "department_name", "gl_account_name", "budget_amount",
    "actual_amount", "currency",
]


def diff(sap_canonical: dict, anaplan_canonical: dict) -> dict:
    """
    Returns {field: (sap_value, anaplan_value)} for every comparable field
    where the two systems disagree.
    """
    differences = {}
    for field in COMPARABLE_FIELDS:
        sap_val = sap_canonical.get(field)
        anaplan_val = anaplan_canonical.get(field)
        if sap_val != anaplan_val:
            differences[field] = (sap_val, anaplan_val)
    return differences


def _parse_ts(ts: str) -> datetime:
    try:
        return datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return datetime.min


def resolve_field(field: str, sap_value, anaplan_value,
                   sap_modified_at: str, anaplan_modified_at: str) -> dict:
    """
    Decide the winner for a single conflicting field.
    Returns {"winner_system": ..., "winning_value": ..., "reason": ...}
    """
    if field in FIELD_OWNERSHIP:
        owner = FIELD_OWNERSHIP[field]
        winning_value = sap_value if owner == "SAP" else anaplan_value
        return {
            "winner_system": owner,
            "winning_value": winning_value,
            "reason": f"field ownership rule: '{field}' is authoritative in {owner}",
        }

    # Fallback: last-write-wins
    sap_ts = _parse_ts(sap_modified_at)
    anaplan_ts = _parse_ts(anaplan_modified_at)
    if sap_ts >= anaplan_ts:
        return {
            "winner_system": "SAP",
            "winning_value": sap_value,
            "reason": f"last-write-wins: SAP modified {sap_modified_at} >= Anaplan {anaplan_modified_at}",
        }
    else:
        return {
            "winner_system": "ANAPLAN",
            "winning_value": anaplan_value,
            "reason": f"last-write-wins: Anaplan modified {anaplan_modified_at} > SAP {sap_modified_at}",
        }


def resolve_all(differences: dict, sap_modified_at: str, anaplan_modified_at: str) -> dict:
    """Resolve every differing field. Returns {field: resolution_dict}."""
    return {
        field: resolve_field(field, sap_val, anaplan_val, sap_modified_at, anaplan_modified_at)
        for field, (sap_val, anaplan_val) in differences.items()
    }
