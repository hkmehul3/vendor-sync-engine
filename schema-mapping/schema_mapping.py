"""
Schema Mapping Layer
----------------------
SAP and Anaplan represent the same business concept (a budget/actuals line
item) with completely different field names and shapes -- this is the
reality of any vendor integration. This module defines a canonical schema
that the sync engine operates on, plus bidirectional translation to/from
each vendor's native field names.

Canonical schema (what the sync engine reasons about):
    department_code, department_name, cost_center, gl_account,
    gl_account_name, fiscal_year, fiscal_month, budget_amount,
    actual_amount, currency, modified_at

SAP (mock ACDOCA-style) native fields:
    KOSTL   (cost center)           -> department_code
    KTEXT   (cost center text)      -> department_name
    HKONT   (GL account)            -> gl_account
    HKONT_TXT (GL account text)     -> gl_account_name
    GJAHR   (fiscal year)           -> fiscal_year
    POPER   (posting period/month)  -> fiscal_month
    WTGBTR  (actual amount, txn ccy)-> actual_amount   [SAP is source of truth]
    BUDAT_VAL (budget mirror)       -> budget_amount   [mirrored, not authoritative]
    WAERS   (currency)              -> currency
    LAEDA   (last changed date)     -> modified_at

Anaplan (mock planning-tool) native fields:
    dept            -> department_code
    deptName        -> department_name
    account         -> gl_account
    accountName     -> gl_account_name
    year            -> fiscal_year
    period          -> fiscal_month
    budget          -> budget_amount     [Anaplan is source of truth]
    actualMirror    -> actual_amount     [mirrored, not authoritative]
    currency        -> currency
    lastModified    -> modified_at

The natural key uniquely identifying a synced record across both systems:
    (department_code, gl_account, fiscal_year, fiscal_month)
"""

KEY_FIELDS = ["department_code", "gl_account", "fiscal_year", "fiscal_month"]

# Which system is authoritative for each contested field. Fields not listed
# here are resolved by last-write-wins (see sync_engine/conflict_resolution.py).
FIELD_OWNERSHIP = {
    "actual_amount": "SAP",       # actuals originate from real GL postings
    "budget_amount": "ANAPLAN",   # budget/plan figures originate from planning
}

SAP_FIELD_MAP = {
    "department_code": "KOSTL",
    "department_name": "KTEXT",
    "gl_account": "HKONT",
    "gl_account_name": "HKONT_TXT",
    "fiscal_year": "GJAHR",
    "fiscal_month": "POPER",
    "actual_amount": "WTGBTR",
    "budget_amount": "BUDAT_VAL",
    "currency": "WAERS",
    "modified_at": "LAEDA",
}

ANAPLAN_FIELD_MAP = {
    "department_code": "dept",
    "department_name": "deptName",
    "gl_account": "account",
    "gl_account_name": "accountName",
    "fiscal_year": "year",
    "fiscal_month": "period",
    "actual_amount": "actualMirror",
    "budget_amount": "budget",
    "currency": "currency",
    "modified_at": "lastModified",
}


def sap_to_canonical(sap_record: dict) -> dict:
    return {canonical: sap_record.get(native) for canonical, native in SAP_FIELD_MAP.items()}


def canonical_to_sap(canonical_record: dict) -> dict:
    return {native: canonical_record.get(canonical) for canonical, native in SAP_FIELD_MAP.items()}


def anaplan_to_canonical(anaplan_record: dict) -> dict:
    return {canonical: anaplan_record.get(native) for canonical, native in ANAPLAN_FIELD_MAP.items()}


def canonical_to_anaplan(canonical_record: dict) -> dict:
    return {native: canonical_record.get(canonical) for canonical, native in ANAPLAN_FIELD_MAP.items()}


def record_key(canonical_record: dict) -> tuple:
    return tuple(canonical_record[f] for f in KEY_FIELDS)
