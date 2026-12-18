# Copyright (c) 2026, Dagaar and contributors
# For license information, please see license.txt
#
# Inpatient Diagnosis History
# ---------------------------
# A Script Report under the Patient Patch app that lists Inpatient Records
# (one row per admission) for a configurable period and dimension set.
# Companion report to Outpatient Patient Diagnosis History, tuned for the
# inpatient workflow.
#
# It returns:
#   - columns:        the table schema for desk
#   - data:           one row per Inpatient Record
#   - message:        an HTML dashboard rendered above the table
#   - chart:          a single Frappe chart (admissions trend) for native slot
#   - report_summary: KPI cards strip rendered by Frappe
#
# Whitelisted endpoints:
#   - generate_inpatient_period_summary  — single-patient AI summary
#   - get_print_html                      — A4-landscape printable HTML report
#
# Field-name compatibility
# ------------------------
# ERPNext Healthcare ships slightly different field names across versions,
# and Dagaar's `patient_patch` app adds several custom fields on top. We
# resolve fieldnames at runtime via `frappe.get_meta(...).has_field(...)`
# AND verify the underlying DB column exists (`frappe.db.has_column`) so a
# half-installed custom field doesn't crash the query.

from __future__ import annotations

import json
import os
import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

import frappe
from frappe import _
from frappe.utils import cint, cstr, escape_html, flt, getdate, today

try:
    import requests
except Exception:
    requests = None


# ---------------------------------------------------------------------------
# Schema resolution
# ---------------------------------------------------------------------------

PATIENT_CITY_CANDIDATES = ["custom_city", "city"]

# Discharge-diagnosis child table field name on Inpatient Record
IP_DISCHARGE_DIAG_CANDIDATES = ["custom_diagnosis_on_discharge", "diagnosis_on_discharge"]

# Discharge medication child table on Inpatient Record
IP_DISCHARGE_MEDS_CANDIDATES = ["custom_discharge_medication", "discharge_medication"]

# Chief complaint child table on Inpatient Record
IP_CHIEF_COMPLAINT_CANDIDATES = ["chief_complaint", "custom_chief_complaint"]

# Discharge condition field on Inpatient Record
IP_DISCHARGE_CONDITION_CANDIDATES = ["custom_discharge_condition", "discharge_condition"]


def _resolve_schema() -> Dict[str, Optional[str]]:
    """Look up which optional fields actually exist on this site.

    Trusts BOTH meta AND actual DB columns. Frappe's meta and the physical
    schema can drift on customised sites (a field declared but the column
    never created after a bad migration); relying on meta alone crashes
    with 'Unknown column' at query time.
    """

    def _col_exists(table: str, field: str) -> bool:
        try:
            if hasattr(frappe.db, "has_column"):
                return bool(frappe.db.has_column(table, field))
        except Exception:
            pass
        try:
            row = frappe.db.sql(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                  AND table_name = %s
                  AND column_name = %s
                LIMIT 1
                """,
                (f"tab{table}", field),
            )
            return bool(row)
        except Exception:
            return False

    def _first(meta, candidates, table: Optional[str] = None):
        for fn in candidates:
            if not meta.has_field(fn):
                continue
            if table and not _col_exists(table, fn):
                continue
            return fn
        return None

    patient_meta = frappe.get_meta("Patient")
    ip_meta = frappe.get_meta("Inpatient Record")

    schema: Dict[str, Optional[str]] = {
        "patient_city": _first(patient_meta, PATIENT_CITY_CANDIDATES, "Patient"),
        "ip_discharge_condition": _first(
            ip_meta, IP_DISCHARGE_CONDITION_CANDIDATES, "Inpatient Record"
        ),
    }

    # For child tables, we care about the FIELDNAME (parentfield) — the DB
    # rows live in the child DocType's own table, filtered by parenttype.
    schema["ip_discharge_diag_field"] = None
    for cand in IP_DISCHARGE_DIAG_CANDIDATES:
        if ip_meta.has_field(cand):
            schema["ip_discharge_diag_field"] = cand
            break

    schema["ip_discharge_meds_field"] = None
    for cand in IP_DISCHARGE_MEDS_CANDIDATES:
        if ip_meta.has_field(cand):
            schema["ip_discharge_meds_field"] = cand
            break

    schema["ip_chief_complaint_field"] = None
    for cand in IP_CHIEF_COMPLAINT_CANDIDATES:
        if ip_meta.has_field(cand):
            schema["ip_chief_complaint_field"] = cand
            break

    schema["has_diagnosis_child_table"] = (
        bool(frappe.db.exists("DocType", "Patient Encounter Diagnosis"))
    )
    schema["has_symptom_child_table"] = (
        bool(frappe.db.exists("DocType", "Patient Encounter Symptom"))
    )

    return schema


# ---------------------------------------------------------------------------
# Reference values
# ---------------------------------------------------------------------------
# Status: ERPNext Healthcare uses these on Inpatient Record.status.
# We give the doctor friendly bucket labels for filtering.
STATUS_VALUES = [
    "Admission Scheduled",
    "Admitted",
    "Discharge Scheduled",
    "Discharged",
    "Cancelled",
]

DEFAULT_STATUSES = ["Discharged"]

# Age groups — same buckets as Outpatient Diagnosis History for consistency.
AGE_GROUPS: "OrderedDict[str, Tuple[int, Optional[int]]]" = OrderedDict([
    ("0–12 mo",  (0, 11)),
    ("1–5 yr",   (12, 71)),
    ("6–17 yr",  (72, 215)),
    ("18–30 yr", (216, 371)),
    ("31–45 yr", (372, 551)),
    ("46–60 yr", (552, 731)),
    ("60+",      (732, None)),
])
AGE_GROUP_LABELS = list(AGE_GROUPS.keys())


def _bucket_for_months(months: Optional[int]) -> Optional[str]:
    if months is None or months < 0:
        return None
    for label, (lo, hi) in AGE_GROUPS.items():
        if hi is None:
            if months >= lo:
                return label
        elif lo <= months <= hi:
            return label
    return None


# Length-of-stay histogram buckets (days)
LOS_BUCKETS: "OrderedDict[str, Tuple[float, Optional[float]]]" = OrderedDict([
    ("< 1 day",    (0.0,   1.0)),
    ("1–2 d",      (1.0,   3.0)),
    ("3–5 d",      (3.0,   6.0)),
    ("6–10 d",     (6.0,  11.0)),
    ("11–20 d",    (11.0, 21.0)),
    ("21+ d",      (21.0, None)),
])
LOS_BUCKET_LABELS = list(LOS_BUCKETS.keys())


def _bucket_for_los(days: Optional[float]) -> Optional[str]:
    if days is None or days < 0:
        return None
    for label, (lo, hi) in LOS_BUCKETS.items():
        if hi is None:
            if days >= lo:
                return label
        elif lo <= days < hi:
            return label
    return None


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def execute(filters: Optional[Dict[str, Any]] = None):
    filters = _normalise_filters(filters or {})
    schema = _resolve_schema()

    columns = get_columns(schema)
    data = get_data(filters, schema)

    chart = get_chart(filters, data)
    report_summary = get_report_summary(filters, data)
    message = get_message_html(filters, data, schema)

    return columns, data, message, chart, report_summary


# ---------------------------------------------------------------------------
# Filter validation
# ---------------------------------------------------------------------------

def _normalise_filters(filters: Dict[str, Any]) -> Dict[str, Any]:
    if not filters.get("from_date") or not filters.get("to_date"):
        frappe.throw(_("From Date and To Date are required."))

    from_date = getdate(filters["from_date"])
    to_date = getdate(filters["to_date"])
    if from_date > to_date:
        frappe.throw(_("From Date cannot be after To Date."))

    # --- Status ---
    statuses = filters.get("statuses") or DEFAULT_STATUSES
    if isinstance(statuses, str):
        try:
            statuses = json.loads(statuses)
        except Exception:
            statuses = [s.strip() for s in statuses.split(",") if s.strip()]
    statuses = [s for s in (statuses or []) if s in STATUS_VALUES] or list(DEFAULT_STATUSES)

    # --- Age groups ---
    age_groups = filters.get("age_groups") or []
    if isinstance(age_groups, str):
        try:
            age_groups = json.loads(age_groups)
        except Exception:
            age_groups = [g.strip() for g in age_groups.split(",") if g.strip()]
    age_groups = [g for g in (age_groups or []) if g in AGE_GROUPS]

    # --- Date basis ---
    # Which date field the from_date/to_date window applies to.
    date_basis = (filters.get("date_basis") or "Admission Date").strip()
    if date_basis not in ("Admission Date", "Discharge Date", "Scheduled Date"):
        date_basis = "Admission Date"

    out = {
        "from_date": from_date,
        "to_date": to_date,
        "date_basis": date_basis,
        "statuses": statuses,
        "primary_practitioner": (filters.get("primary_practitioner") or "").strip() or None,
        "discharge_practitioner": (filters.get("discharge_practitioner") or "").strip() or None,
        "patient": (filters.get("patient") or "").strip() or None,
        "medical_department": (filters.get("medical_department") or "").strip() or None,
        "discharge_condition": (filters.get("discharge_condition") or "").strip() or None,
        "diagnosis": (filters.get("diagnosis") or "").strip() or None,
        "city": (filters.get("city") or "").strip() or None,
        "sex": (filters.get("sex") or "").strip() or None,
        "age_groups": age_groups,
        "group_by": (filters.get("group_by") or "Month").strip(),
        "min_los_days": flt(filters.get("min_los_days") or 0) or None,
        "max_los_days": flt(filters.get("max_los_days") or 0) or None,
    }

    if out["group_by"] not in ("Day", "Month", "Year"):
        out["group_by"] = "Month"

    # City: the JS Link picks an Address ID. `Patient.custom_city` on this app
    # is itself a Link to Address (stores the Address ID), so we compare IDs
    # directly. We also fetch the Address's city text for display.
    out["city_display"] = None
    if out["city"]:
        try:
            city_label = frappe.db.get_value("Address", out["city"], "city")
        except Exception:
            city_label = None
        out["city_display"] = city_label or out["city"]

    return out


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------

def get_columns(schema: Dict[str, Optional[str]]) -> List[Dict[str, Any]]:
    columns = [
        {"label": _("Inpatient Record"), "fieldname": "inpatient_record",
         "fieldtype": "Link", "options": "Inpatient Record", "width": 170},
        {"label": _("Status"), "fieldname": "status",
         "fieldtype": "Data", "width": 110},
        {"label": _("Admitted"), "fieldname": "admitted_datetime",
         "fieldtype": "Datetime", "width": 140},
        {"label": _("Discharged"), "fieldname": "discharge_datetime",
         "fieldtype": "Datetime", "width": 140},
        {"label": _("LOS (days)"), "fieldname": "los_days",
         "fieldtype": "Float", "precision": 2, "width": 90},
        {"label": _("Patient"), "fieldname": "patient",
         "fieldtype": "Link", "options": "Patient", "width": 130},
        {"label": _("Patient Name"), "fieldname": "patient_name",
         "fieldtype": "Data", "width": 180},
        {"label": _("Age"), "fieldname": "age_display",
         "fieldtype": "Data", "width": 80},
        {"label": _("Sex"), "fieldname": "sex",
         "fieldtype": "Data", "width": 80},
        {"label": _("City"), "fieldname": "city_display",
         "fieldtype": "Data", "width": 120},
        {"label": _("Department"), "fieldname": "medical_department",
         "fieldtype": "Link", "options": "Medical Department", "width": 140},
        {"label": _("Primary Doctor"), "fieldname": "primary_practitioner",
         "fieldtype": "Link", "options": "Healthcare Practitioner", "width": 150},
        {"label": _("Discharge Doctor"), "fieldname": "discharge_practitioner",
         "fieldtype": "Link", "options": "Healthcare Practitioner", "width": 150},
        {"label": _("Admission Diagnosis"), "fieldname": "admission_diagnosis",
         "fieldtype": "Small Text", "width": 220},
        {"label": _("Discharge Diagnosis"), "fieldname": "discharge_diagnosis",
         "fieldtype": "Small Text", "width": 220},
        {"label": _("Chief Complaints"), "fieldname": "chief_complaints",
         "fieldtype": "Small Text", "width": 200},
        {"label": _("Discharge Condition"), "fieldname": "discharge_condition",
         "fieldtype": "Data", "width": 130},
        {"label": _("Room(s)"), "fieldname": "rooms",
         "fieldtype": "Small Text", "width": 160},
        {"label": _("Unbilled"), "fieldname": "unbilled_balance",
         "fieldtype": "Currency", "width": 100},
    ]
    return columns


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def _date_basis_column(basis: str) -> str:
    """Map filter's date_basis to the SQL column."""
    if basis == "Discharge Date":
        # discharge_datetime is a Datetime; DATE() for range
        return "DATE(ip.discharge_datetime)"
    if basis == "Scheduled Date":
        return "ip.scheduled_date"
    return "DATE(ip.admitted_datetime)"


def get_data(filters: Dict[str, Any], schema: Dict[str, Optional[str]]) -> List[Dict[str, Any]]:
    """One row per Inpatient Record."""

    ip_meta = frappe.get_meta("Inpatient Record")
    patient_meta = frappe.get_meta("Patient")

    # Optional/defensive SELECTs
    city_select = (
        f"p.`{schema['patient_city']}`" if schema["patient_city"] else "''"
    )

    discharge_condition_select = (
        f"ip.`{schema['ip_discharge_condition']}`"
        if schema["ip_discharge_condition"] else "''"
    )

    # Some sites use `unbilled_balance`, some don't
    unbilled_select = "ip.unbilled_balance" if ip_meta.has_field("unbilled_balance") else "0"

    # ------- Where -------
    date_col = _date_basis_column(filters["date_basis"])
    conditions = [
        f"{date_col} BETWEEN %(from_date)s AND %(to_date)s",
    ]
    params: Dict[str, Any] = {
        "from_date": filters["from_date"],
        "to_date": filters["to_date"],
        "today_for_age": today(),
    }

    if filters["statuses"]:
        conditions.append("ip.status IN %(statuses)s")
        params["statuses"] = tuple(filters["statuses"])

    if filters["primary_practitioner"]:
        conditions.append("ip.primary_practitioner = %(primary_practitioner)s")
        params["primary_practitioner"] = filters["primary_practitioner"]

    if filters["discharge_practitioner"]:
        conditions.append("ip.discharge_practitioner = %(discharge_practitioner)s")
        params["discharge_practitioner"] = filters["discharge_practitioner"]

    if filters["patient"]:
        conditions.append("ip.patient = %(patient)s")
        params["patient"] = filters["patient"]

    if filters["medical_department"]:
        conditions.append("ip.medical_department = %(medical_department)s")
        params["medical_department"] = filters["medical_department"]

    if filters["discharge_condition"] and schema["ip_discharge_condition"]:
        conditions.append(
            f"ip.`{schema['ip_discharge_condition']}` = %(discharge_condition)s"
        )
        params["discharge_condition"] = filters["discharge_condition"]

    if filters["sex"]:
        conditions.append("p.sex = %(sex)s")
        params["sex"] = filters["sex"]

    if filters["city"] and schema["patient_city"]:
        conditions.append(f"p.`{schema['patient_city']}` = %(city)s")
        params["city"] = filters["city"]

    # Age groups
    if filters["age_groups"]:
        conditions.append("p.dob IS NOT NULL")
        clauses = []
        for i, label in enumerate(filters["age_groups"]):
            lo, hi = AGE_GROUPS[label]
            lo_key = f"agelo_{i}"
            params[lo_key] = lo
            if hi is None:
                clauses.append(
                    f"TIMESTAMPDIFF(MONTH, p.dob, %(today_for_age)s) >= %({lo_key})s"
                )
            else:
                hi_key = f"agehi_{i}"
                params[hi_key] = hi
                clauses.append(
                    f"TIMESTAMPDIFF(MONTH, p.dob, %(today_for_age)s) "
                    f"BETWEEN %({lo_key})s AND %({hi_key})s"
                )
        conditions.append("(" + " OR ".join(clauses) + ")")

    # Diagnosis filter — match either admission diagnosis child rows or
    # discharge diagnosis child rows. We do this via an EXISTS subquery to
    # avoid row multiplication.
    if filters["diagnosis"] and schema["has_diagnosis_child_table"]:
        params["diagnosis"] = filters["diagnosis"]
        adm_parentfield = "diagnosis"
        disch_parentfield = schema["ip_discharge_diag_field"] or "diagnosis"
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM `tabPatient Encounter Diagnosis` pd
                WHERE pd.parent = ip.name
                  AND pd.parenttype = 'Inpatient Record'
                  AND pd.parentfield IN ('{adm_parentfield}', '{disch_parentfield}')
                  AND pd.diagnosis = %(diagnosis)s
            )"""
        )

    # docstatus filter — include drafts + submitted (Healthcare Inpatient
    # Record is often kept as a draft during the stay). Only exclude
    # cancelled unless explicitly asked.
    if "Cancelled" not in filters["statuses"]:
        conditions.append("ip.docstatus < 2")

    where_clause = " AND ".join(conditions)

    # Length of stay in seconds -> days (2dp).
    # Uses discharge_datetime for discharged patients, NOW() for currently
    # admitted, and NULL for purely scheduled ones (no admission yet).
    los_expr = """
        CASE
            WHEN ip.admitted_datetime IS NULL THEN NULL
            WHEN ip.discharge_datetime IS NOT NULL
                THEN TIMESTAMPDIFF(SECOND, ip.admitted_datetime, ip.discharge_datetime) / 86400.0
            ELSE TIMESTAMPDIFF(SECOND, ip.admitted_datetime, NOW()) / 86400.0
        END
    """

    query = f"""
        SELECT
            ip.name                               AS inpatient_record,
            ip.status                             AS status,
            ip.admitted_datetime                  AS admitted_datetime,
            ip.discharge_datetime                 AS discharge_datetime,
            ip.scheduled_date                     AS scheduled_date,
            ip.expected_discharge                 AS expected_discharge,
            {los_expr}                            AS los_days,
            ip.patient                            AS patient,
            ip.patient_name                       AS patient_name,
            p.dob                                 AS dob,
            CASE
                WHEN p.dob IS NULL THEN NULL
                ELSE TIMESTAMPDIFF(MONTH, p.dob, %(today_for_age)s)
            END                                   AS age_months,
            p.sex                                 AS sex,
            {city_select}                         AS city,
            ip.medical_department                 AS medical_department,
            ip.primary_practitioner               AS primary_practitioner,
            ip.discharge_practitioner             AS discharge_practitioner,
            COALESCE({discharge_condition_select}, '') AS discharge_condition,
            {unbilled_select}                     AS unbilled_balance
        FROM `tabInpatient Record` ip
        INNER JOIN `tabPatient` p ON p.name = ip.patient
        WHERE {where_clause}
        ORDER BY
            COALESCE(ip.admitted_datetime, ip.scheduled_date) DESC,
            ip.name DESC
    """
    rows = frappe.db.sql(query, params, as_dict=True)

    if not rows:
        return []

    # Fetch related child-table data in bulk per inpatient record.
    ip_names = [r["inpatient_record"] for r in rows]
    ip_names_tuple = tuple(ip_names) if len(ip_names) > 1 else (ip_names[0], ip_names[0])

    admission_diag_by_ip: Dict[str, List[str]] = {}
    discharge_diag_by_ip: Dict[str, List[str]] = {}
    complaints_by_ip: Dict[str, List[str]] = {}
    rooms_by_ip: Dict[str, List[str]] = {}

    # Diagnoses — both admission and discharge child tables live in the
    # `tabPatient Encounter Diagnosis` DocType, distinguished by parentfield.
    if schema["has_diagnosis_child_table"]:
        disch_field = schema["ip_discharge_diag_field"] or "custom_diagnosis_on_discharge"
        try:
            diag_rows = frappe.db.sql(
                """
                SELECT parent, parentfield, diagnosis, idx
                FROM `tabPatient Encounter Diagnosis`
                WHERE parenttype = 'Inpatient Record'
                  AND parent IN %(ips)s
                  AND IFNULL(diagnosis, '') != ''
                ORDER BY parent, parentfield, idx
                """,
                {"ips": ip_names_tuple},
                as_dict=True,
            )
            for d in diag_rows:
                if d["parentfield"] == "diagnosis":
                    admission_diag_by_ip.setdefault(d["parent"], []).append(d["diagnosis"])
                elif d["parentfield"] == disch_field:
                    discharge_diag_by_ip.setdefault(d["parent"], []).append(d["diagnosis"])
        except Exception:
            pass

    # Chief complaints — Patient Encounter Symptom child rows with a
    # `complaint` field.
    if schema["has_symptom_child_table"]:
        cc_field = schema["ip_chief_complaint_field"] or "chief_complaint"
        try:
            cc_rows = frappe.db.sql(
                f"""
                SELECT parent, complaint, idx
                FROM `tabPatient Encounter Symptom`
                WHERE parenttype = 'Inpatient Record'
                  AND parentfield = %(cc_field)s
                  AND parent IN %(ips)s
                  AND IFNULL(complaint, '') != ''
                ORDER BY parent, idx
                """,
                {"ips": ip_names_tuple, "cc_field": cc_field},
                as_dict=True,
            )
            for c in cc_rows:
                complaints_by_ip.setdefault(c["parent"], []).append(c["complaint"])
        except Exception:
            pass

    # Rooms — Inpatient Occupancy child rows list every service unit used.
    try:
        occ_rows = frappe.db.sql(
            """
            SELECT parent, service_unit, idx
            FROM `tabInpatient Occupancy`
            WHERE parenttype = 'Inpatient Record'
              AND parent IN %(ips)s
              AND IFNULL(service_unit, '') != ''
            ORDER BY parent, idx
            """,
            {"ips": ip_names_tuple},
            as_dict=True,
        )
        for o in occ_rows:
            rooms_by_ip.setdefault(o["parent"], []).append(o["service_unit"])
    except Exception:
        pass

    # City display (Address ID -> city text) — batched.
    address_ids = list({r.get("city") for r in rows if r.get("city")})
    city_display_by_id: Dict[str, str] = {}
    if address_ids:
        try:
            for addr_id, city_txt in frappe.db.sql(
                """
                SELECT name, city FROM `tabAddress`
                WHERE name IN %(ids)s
                """,
                {"ids": tuple(address_ids) if len(address_ids) > 1
                        else (address_ids[0], address_ids[0])},
            ):
                if city_txt:
                    city_display_by_id[addr_id] = city_txt
        except Exception:
            pass

    # Finalise rows with derived fields.
    for r in rows:
        # Age display
        m = r.get("age_months")
        if m is None:
            r["age_display"] = ""
        elif m < 12:
            r["age_display"] = f"{cint(m)} mo"
        else:
            r["age_display"] = f"{cint(m // 12)} yr"

        # Round LOS
        if r.get("los_days") is not None:
            r["los_days"] = round(flt(r["los_days"]), 2)

        # City display
        addr_id = r.get("city")
        if addr_id and addr_id in city_display_by_id:
            r["city_display"] = f"{city_display_by_id[addr_id]}"
        else:
            r["city_display"] = addr_id or ""

        # Diagnoses / complaints / rooms
        ip = r["inpatient_record"]
        r["admission_diagnosis"] = "; ".join(admission_diag_by_ip.get(ip, []))
        r["discharge_diagnosis"] = "; ".join(discharge_diag_by_ip.get(ip, []))
        r["chief_complaints"] = "; ".join(complaints_by_ip.get(ip, []))
        r["rooms"] = ", ".join(rooms_by_ip.get(ip, []))

    # LOS filter (post-SQL because the value is computed CASE)
    if filters["min_los_days"] is not None:
        rows = [r for r in rows if (r.get("los_days") or 0) >= filters["min_los_days"]]
    if filters["max_los_days"] is not None:
        rows = [r for r in rows if (r.get("los_days") or 0) <= filters["max_los_days"]]

    return rows


# ---------------------------------------------------------------------------
# Aggregations
# ---------------------------------------------------------------------------

def _period_key(d, group_by: str) -> str:
    if not d:
        return ""
    d = getdate(d)
    if group_by == "Day":
        return d.strftime("%Y-%m-%d")
    if group_by == "Year":
        return d.strftime("%Y")
    return d.strftime("%Y-%m")


def _aggregate(rows: List[Dict[str, Any]], group_by: str) -> Dict[str, Any]:
    unique_patients = set()
    total_admissions = len(rows)

    currently_admitted = 0
    discharged_count = 0
    scheduled_count = 0

    # Diagnoses
    disch_diag_encs: Dict[str, set] = {}  # discharge diagnosis -> set of IP records
    disch_diag_patients: Dict[str, set] = {}
    adm_diag_encs: Dict[str, set] = {}

    # Practitioners
    primary_doctor_ips: Dict[str, set] = {}
    primary_doctor_patients: Dict[str, set] = {}
    discharge_doctor_ips: Dict[str, set] = {}

    departments: Dict[str, set] = {}
    discharge_conditions: Dict[str, int] = {}

    los_bucket_counts: "OrderedDict[str, int]" = OrderedDict(
        (k, 0) for k in LOS_BUCKET_LABELS
    )
    los_values: List[float] = []
    total_unbilled = 0.0

    age_bucket_counts: "OrderedDict[str, int]" = OrderedDict(
        (k, 0) for k in AGE_GROUP_LABELS
    )
    age_bucket_seen_patients: Dict[str, set] = {k: set() for k in AGE_GROUP_LABELS}

    sex_patients: Dict[str, set] = {}
    city_patients: Dict[str, set] = {}
    rooms_counts: Dict[str, int] = {}

    admission_period_ips: Dict[str, set] = {}
    admission_period_patients: Dict[str, set] = {}
    discharge_period_ips: Dict[str, set] = {}

    # Readmissions (30-day) — count patients with >1 admission in window
    # AND where at least one pair is within 30 days.
    patient_admissions: Dict[str, List[Any]] = {}

    for r in rows:
        ip = r["inpatient_record"]
        pat = r.get("patient")
        if pat:
            unique_patients.add(pat)

        status = r.get("status")
        if status == "Discharged":
            discharged_count += 1
        elif status == "Admitted":
            currently_admitted += 1
        elif status in ("Admission Scheduled", "Discharge Scheduled"):
            scheduled_count += 1

        # Diagnoses
        for d in _split(r.get("discharge_diagnosis")):
            disch_diag_encs.setdefault(d, set()).add(ip)
            disch_diag_patients.setdefault(d, set()).add(pat)
        for d in _split(r.get("admission_diagnosis")):
            adm_diag_encs.setdefault(d, set()).add(ip)

        # Practitioners
        pp = r.get("primary_practitioner")
        if pp:
            primary_doctor_ips.setdefault(pp, set()).add(ip)
            primary_doctor_patients.setdefault(pp, set()).add(pat)
        dp = r.get("discharge_practitioner")
        if dp:
            discharge_doctor_ips.setdefault(dp, set()).add(ip)

        # Departments
        dep = r.get("medical_department")
        if dep:
            departments.setdefault(dep, set()).add(ip)

        # Discharge condition
        dc = (r.get("discharge_condition") or "").strip()
        if dc:
            discharge_conditions[dc] = discharge_conditions.get(dc, 0) + 1

        # LOS
        los = r.get("los_days")
        if los is not None:
            los_values.append(los)
            bucket = _bucket_for_los(los)
            if bucket:
                los_bucket_counts[bucket] += 1

        # Unbilled
        ub = flt(r.get("unbilled_balance") or 0)
        total_unbilled += ub

        # Age buckets — count each patient once per bucket
        ab = _bucket_for_months(r.get("age_months"))
        if ab and pat and pat not in age_bucket_seen_patients[ab]:
            age_bucket_seen_patients[ab].add(pat)
            age_bucket_counts[ab] += 1

        # Sex
        sx = r.get("sex") or _("Unknown")
        sex_patients.setdefault(sx, set()).add(pat)

        # City
        city = r.get("city_display") or ""
        if city:
            city_patients.setdefault(city, set()).add(pat)

        # Rooms
        for room in _split(r.get("rooms"), sep=","):
            rooms_counts[room] = rooms_counts.get(room, 0) + 1

        # Admission trend
        adm_period = _period_key(_dt(r.get("admitted_datetime")), group_by)
        if adm_period:
            admission_period_ips.setdefault(adm_period, set()).add(ip)
            admission_period_patients.setdefault(adm_period, set()).add(pat)

        # Discharge trend
        disch_period = _period_key(_dt(r.get("discharge_datetime")), group_by)
        if disch_period:
            discharge_period_ips.setdefault(disch_period, set()).add(ip)

        # Track admission dates per patient for readmission calc.
        adm_dt = _dt(r.get("admitted_datetime"))
        if pat and adm_dt is not None:
            patient_admissions.setdefault(pat, []).append(adm_dt)

    # Readmissions within 30 days.
    readmissions_30d = 0
    for pat, dates in patient_admissions.items():
        if len(dates) < 2:
            continue
        s = sorted(dates)
        for i in range(1, len(s)):
            gap = (s[i] - s[i - 1]).days
            if 0 <= gap <= 30:
                readmissions_30d += 1
                break

    avg_los = round(sum(los_values) / len(los_values), 2) if los_values else 0.0

    return {
        "total_admissions": total_admissions,
        "unique_patients": len(unique_patients),
        "currently_admitted": currently_admitted,
        "discharged_count": discharged_count,
        "scheduled_count": scheduled_count,
        "readmissions_30d": readmissions_30d,
        "avg_los": avg_los,
        "total_unbilled": total_unbilled,

        "disch_diag_encs": {k: len(v) for k, v in disch_diag_encs.items()},
        "disch_diag_patients": {k: len(v) for k, v in disch_diag_patients.items()},
        "adm_diag_encs": {k: len(v) for k, v in adm_diag_encs.items()},

        "primary_doctor_ips": {k: len(v) for k, v in primary_doctor_ips.items()},
        "primary_doctor_patients": {k: len(v) for k, v in primary_doctor_patients.items()},
        "discharge_doctor_ips": {k: len(v) for k, v in discharge_doctor_ips.items()},

        "departments": {k: len(v) for k, v in departments.items()},
        "discharge_conditions": discharge_conditions,

        "los_bucket_counts": dict(los_bucket_counts),
        "age_bucket_counts": dict(age_bucket_counts),
        "sex_patients": {k: len(v) for k, v in sex_patients.items()},
        "city_patients": {k: len(v) for k, v in city_patients.items()},
        "rooms_counts": rooms_counts,

        "admission_period_ips": {k: len(v) for k, v in admission_period_ips.items()},
        "admission_period_patients": {k: len(v) for k, v in admission_period_patients.items()},
        "discharge_period_ips": {k: len(v) for k, v in discharge_period_ips.items()},
    }


def _split(text: Optional[str], sep: str = ";") -> List[str]:
    if not text:
        return []
    return [t.strip() for t in text.split(sep) if t.strip()]


def _dt(x):
    """Return a datetime.datetime from a possibly-string/date input."""
    if x is None:
        return None
    if hasattr(x, "date") and not hasattr(x, "hour"):
        # It's a plain date; upgrade to datetime at midnight
        import datetime as _d
        return _d.datetime.combine(x, _d.time.min)
    if hasattr(x, "date"):
        return x
    try:
        from frappe.utils import get_datetime
        return get_datetime(x)
    except Exception:
        return None


def _sorted_period_keys(keys: List[str]) -> List[str]:
    return sorted(keys)


# ---------------------------------------------------------------------------
# Native chart slot
# ---------------------------------------------------------------------------

def get_chart(filters: Dict[str, Any], rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rows:
        return None

    agg = _aggregate(rows, filters["group_by"])
    labels = _sorted_period_keys(list(agg["admission_period_ips"].keys()))
    if not labels:
        return None

    adm = [agg["admission_period_ips"].get(l, 0) for l in labels]
    disch = [agg["discharge_period_ips"].get(l, 0) for l in labels]

    return {
        "data": {
            "labels": labels,
            "datasets": [
                {"name": _("Admissions"), "values": adm},
                {"name": _("Discharges"), "values": disch},
            ],
        },
        "type": "line",
        "fieldtype": "Int",
        "colors": ["#1f8de0", "#28a745"],
        "lineOptions": {"regionFill": 1, "hideDots": 0},
        "axisOptions": {"xIsSeries": 1},
    }


# ---------------------------------------------------------------------------
# Summary cards
# ---------------------------------------------------------------------------

def get_report_summary(filters: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    agg = _aggregate(rows, filters["group_by"])
    summary = [
        {"label": _("Total Admissions"), "value": agg["total_admissions"],
         "datatype": "Int", "indicator": "Blue"},
        {"label": _("Discharged"), "value": agg["discharged_count"],
         "datatype": "Int", "indicator": "Green"},
        {"label": _("Currently Admitted"), "value": agg["currently_admitted"],
         "datatype": "Int", "indicator": "Orange"},
        {"label": _("Avg Length of Stay (days)"), "value": agg["avg_los"],
         "datatype": "Float", "indicator": "Grey"},
        {"label": _("30-day Readmissions"), "value": agg["readmissions_30d"],
         "datatype": "Int", "indicator": "Red"},
    ]
    return summary


# ---------------------------------------------------------------------------
# HTML message dashboard
# ---------------------------------------------------------------------------

def get_message_html(filters: Dict[str, Any], rows: List[Dict[str, Any]],
                     schema: Dict[str, Optional[str]]) -> str:
    if not rows:
        return ""

    agg = _aggregate(rows, filters["group_by"])

    # Top 10 discharge diagnoses
    top_dd = sorted(agg["disch_diag_encs"].items(), key=lambda kv: kv[1], reverse=True)[:10]
    total_dd = max(sum(agg["disch_diag_encs"].values()), 1)
    top_dd_rows_html = ""
    for name, cnt in top_dd:
        pat_count = agg["disch_diag_patients"].get(name, 0)
        pct = (cnt / total_dd) * 100
        top_dd_rows_html += (
            f"<tr><td>{escape_html(name)}</td>"
            f"<td class='text-right'>{pat_count}</td>"
            f"<td class='text-right'>{cnt}</td>"
            f"<td class='text-right'>{pct:.1f}%</td></tr>"
        )
    if not top_dd_rows_html:
        top_dd_rows_html = "<tr><td colspan='4' class='text-muted text-center'>—</td></tr>"

    # Top primary doctors
    top_docs = sorted(
        agg["primary_doctor_patients"].items(),
        key=lambda kv: (kv[1], agg["primary_doctor_ips"].get(kv[0], 0)),
        reverse=True,
    )[:8]
    if top_docs:
        doc_items = ""
        for prac_id, pat_count in top_docs:
            ip_count = agg["primary_doctor_ips"].get(prac_id, 0)
            doc_items += (
                f"<li><span class='ppd-doc-name'>{escape_html(prac_id)}</span>"
                f"<span class='ppd-doc-stats'>"
                f"<b>{pat_count}</b> {_('patients')} · "
                f"<b>{ip_count}</b> {_('admissions')}</span></li>"
            )
        doctors_html = f"<ul class='ppd-list ppd-list-doctors'>{doc_items}</ul>"
    else:
        doctors_html = f"<div class='text-muted'>{_('No doctor data.')}</div>"

    # Discharge conditions
    dc_pairs = sorted(agg["discharge_conditions"].items(), key=lambda kv: kv[1], reverse=True)
    dc_items = "".join(
        f"<li><span>{escape_html(k)}</span><span class='text-muted'>{v}</span></li>"
        for k, v in dc_pairs
    )
    dc_html = f"<ul class='ppd-list'>{dc_items}</ul>" if dc_items else \
              f"<div class='text-muted'>{_('No discharge condition data.')}</div>"

    # Departments
    dep_pairs = sorted(agg["departments"].items(), key=lambda kv: kv[1], reverse=True)[:8]
    dep_items = "".join(
        f"<li><span>{escape_html(k)}</span><span class='text-muted'>{v}</span></li>"
        for k, v in dep_pairs
    )
    dep_html = f"<ul class='ppd-list'>{dep_items}</ul>" if dep_items else \
               f"<div class='text-muted'>{_('No department data.')}</div>"

    # Rooms (top 6)
    room_pairs = sorted(agg["rooms_counts"].items(), key=lambda kv: kv[1], reverse=True)[:6]
    room_items = "".join(
        f"<li><span>{escape_html(k)}</span><span class='text-muted'>{v}</span></li>"
        for k, v in room_pairs
    )
    rooms_html = f"<ul class='ppd-list'>{room_items}</ul>" if room_items else \
                 f"<div class='text-muted'>{_('No room data.')}</div>"

    sex_pairs = sorted(agg["sex_patients"].items(), key=lambda kv: kv[1], reverse=True)
    los_pairs = list(agg["los_bucket_counts"].items())
    age_pairs = list(agg["age_bucket_counts"].items())

    trend_labels = _sorted_period_keys(list(agg["admission_period_ips"].keys()))
    trend_adm = [agg["admission_period_ips"].get(l, 0) for l in trend_labels]
    trend_disch = [agg["discharge_period_ips"].get(l, 0) for l in trend_labels]

    payload = {
        "sex_labels": [k for k, _v in sex_pairs],
        "sex_values": [v for _k, v in sex_pairs],

        "age_labels": [k for k, _v in age_pairs],
        "age_values": [v for _k, v in age_pairs],

        "los_labels": [k for k, _v in los_pairs],
        "los_values": [v for _k, v in los_pairs],

        "dc_labels": [k for k, _v in dc_pairs],
        "dc_values": [v for _k, v in dc_pairs],

        "top_dd_labels": [d[0] for d in top_dd],
        "top_dd_values": [d[1] for d in top_dd],

        "trend_labels": trend_labels,
        "trend_adm": trend_adm,
        "trend_disch": trend_disch,

        "docs_labels": [d[0] for d in
                        sorted(agg["primary_doctor_patients"].items(),
                               key=lambda kv: kv[1], reverse=True)[:10]],
        "docs_values": [v for _k, v in
                        sorted(agg["primary_doctor_patients"].items(),
                               key=lambda kv: kv[1], reverse=True)[:10]],
        "group_by": filters["group_by"],
    }

    payload_json = json.dumps(payload)

    # Status pills
    status_pills = "".join(
        f"<span class='ppd-pill'>{escape_html(s)}</span>"
        for s in filters["statuses"]
    )

    total_unbilled_str = f"{agg['total_unbilled']:,.2f}"

    header_block = f"""
    <div class='ppd-selected'>
        <div class='ppd-selected-title'>
            {_('Showing statuses')}: {status_pills} &nbsp;·&nbsp;
            {_('Date basis')}: <b>{escape_html(filters['date_basis'])}</b>
        </div>
        <div class='ppd-selected-stats'>
            <span><b>{agg['total_admissions']}</b> {_('admissions')}</span>
            <span><b>{agg['unique_patients']}</b> {_('unique patients')}</span>
            <span><b>{agg['avg_los']}</b> {_('days avg LOS')}</span>
            <span><b>{agg['readmissions_30d']}</b> {_('readmissions ≤30d')}</span>
            <span><b>{total_unbilled_str}</b> {_('total unbilled')}</span>
        </div>
    </div>
    """

    html = f"""
<style>
.ppd-dashboard {{ margin: 0 0 12px 0; padding: 0; }}
.ppd-grid {{ display: grid; grid-template-columns: repeat(12, 1fr); grid-gap: 12px; }}
.ppd-card {{
    background: var(--card-bg, #fff);
    border: 1px solid var(--border-color, #ebeef0);
    border-radius: 8px; padding: 14px 16px;
    box-shadow: 0 1px 2px rgba(0,0,0,.03);
}}
.ppd-card h6 {{
    margin: 0 0 10px; font-size: 12px; font-weight: 600;
    text-transform: uppercase; letter-spacing: .04em;
    color: var(--text-muted, #74808b);
}}
.ppd-col-3 {{ grid-column: span 3; }}
.ppd-col-4 {{ grid-column: span 4; }}
.ppd-col-6 {{ grid-column: span 6; }}
.ppd-col-8 {{ grid-column: span 8; }}
.ppd-col-12 {{ grid-column: span 12; }}
@media (max-width: 992px) {{
    .ppd-col-3, .ppd-col-4, .ppd-col-6, .ppd-col-8 {{ grid-column: span 12; }}
}}
.ppd-list {{ list-style: none; margin: 0; padding: 0; }}
.ppd-list li {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 6px 0; border-bottom: 1px dashed var(--border-color, #ebeef0);
    font-size: 13px;
}}
.ppd-list li:last-child {{ border-bottom: none; }}
.ppd-list-doctors li {{ flex-direction: column; align-items: flex-start; gap: 2px; }}
.ppd-doc-name {{ font-weight: 600; }}
.ppd-doc-stats {{ font-size: 12px; color: var(--text-muted, #74808b); }}
.ppd-table {{ width: 100%; font-size: 13px; border-collapse: collapse; }}
.ppd-table th, .ppd-table td {{
    padding: 6px 8px; border-bottom: 1px solid var(--border-color, #ebeef0);
    text-align: left;
}}
.ppd-table th {{
    font-size: 11px; text-transform: uppercase; letter-spacing: .04em;
    color: var(--text-muted, #74808b); font-weight: 600;
}}
.ppd-table .text-right {{ text-align: right; }}
.ppd-selected {{
    margin-bottom: 12px; padding: 10px 14px;
    background: linear-gradient(135deg, #e3f2fd, #f3e5f5);
    border: 1px solid #90caf9; border-radius: 8px;
}}
.ppd-selected-title {{ font-size: 13px; }}
.ppd-selected-stats {{ margin-top: 6px; font-size: 13px; }}
.ppd-selected-stats span {{ margin-right: 16px; }}
.ppd-pill {{
    display: inline-block; background: #1f8de0; color: #fff;
    padding: 2px 10px; border-radius: 999px; font-size: 11px;
    margin: 0 4px; font-weight: 600;
}}
.ppd-chart {{ min-height: 220px; }}
</style>

<div class="ppd-dashboard">
    {header_block}
    <div class="ppd-grid">
        <div class="ppd-card ppd-col-8">
            <h6>{_('Admissions vs Discharges (by {0})').format(filters['group_by'])}</h6>
            <div id="ipd-chart-trend" class="ppd-chart"></div>
        </div>
        <div class="ppd-card ppd-col-4">
            <h6>{_('Sex (unique patients)')}</h6>
            <div id="ipd-chart-sex" class="ppd-chart"></div>
        </div>

        <div class="ppd-card ppd-col-6">
            <h6>{_('Length of Stay Distribution')}</h6>
            <div id="ipd-chart-los" class="ppd-chart"></div>
        </div>
        <div class="ppd-card ppd-col-6">
            <h6>{_('Age Groups')}</h6>
            <div id="ipd-chart-age" class="ppd-chart"></div>
        </div>

        <div class="ppd-card ppd-col-8">
            <h6>{_('Top Discharge Diagnoses')}</h6>
            <div id="ipd-chart-topdd" class="ppd-chart"></div>
        </div>
        <div class="ppd-card ppd-col-4">
            <h6>{_('Discharge Conditions')}</h6>
            <div id="ipd-chart-dc" class="ppd-chart"></div>
        </div>

        <div class="ppd-card ppd-col-4">
            <h6>{_('Top Discharge Diagnoses (Ranking)')}</h6>
            <table class="ppd-table">
                <thead>
                    <tr>
                        <th>{_('Diagnosis')}</th>
                        <th class='text-right'>{_('Patients')}</th>
                        <th class='text-right'>{_('Adm.')}</th>
                        <th class='text-right'>%</th>
                    </tr>
                </thead>
                <tbody>{top_dd_rows_html}</tbody>
            </table>
        </div>
        <div class="ppd-card ppd-col-4">
            <h6>{_('Top Primary Doctors')}</h6>
            {doctors_html}
        </div>
        <div class="ppd-card ppd-col-4">
            <h6>{_('Top Departments')}</h6>
            {dep_html}
        </div>

        <div class="ppd-card ppd-col-6">
            <h6>{_('Discharge Conditions Ranking')}</h6>
            {dc_html}
        </div>
        <div class="ppd-card ppd-col-6">
            <h6>{_('Top Rooms / Beds')}</h6>
            {rooms_html}
        </div>

        <div class="ppd-card ppd-col-12">
            <h6>{_('Doctors — Unique Patients (Top 10)')}</h6>
            <div id="ipd-chart-doctors" class="ppd-chart"></div>
        </div>
    </div>
</div>

<script>
(function () {{
    var payload = {payload_json};
    function render() {{
        if (!window.frappe || !frappe.Chart) {{
            return setTimeout(render, 200);
        }}
        try {{
            if (document.getElementById('ipd-chart-trend') && payload.trend_labels.length) {{
                new frappe.Chart('#ipd-chart-trend', {{
                    data: {{ labels: payload.trend_labels,
                            datasets: [
                                {{ name: '{_('Admissions')}', values: payload.trend_adm }},
                                {{ name: '{_('Discharges')}', values: payload.trend_disch }}
                            ] }},
                    type: 'line', height: 240, colors: ['#1f8de0', '#28a745'],
                    lineOptions: {{ regionFill: 1 }}
                }});
            }}
            if (document.getElementById('ipd-chart-sex') && payload.sex_labels.length) {{
                new frappe.Chart('#ipd-chart-sex', {{
                    data: {{ labels: payload.sex_labels,
                            datasets: [{{ values: payload.sex_values }}] }},
                    type: 'donut', height: 240,
                    colors: ['#7cd6fd', '#ff7a90', '#ffa00a', '#9aa6b3']
                }});
            }}
            if (document.getElementById('ipd-chart-los')) {{
                new frappe.Chart('#ipd-chart-los', {{
                    data: {{ labels: payload.los_labels,
                            datasets: [{{ name: '{_('Admissions')}', values: payload.los_values }}] }},
                    type: 'bar', height: 240, colors: ['#ff5858']
                }});
            }}
            if (document.getElementById('ipd-chart-age')) {{
                new frappe.Chart('#ipd-chart-age', {{
                    data: {{ labels: payload.age_labels,
                            datasets: [{{ name: '{_('Patients')}', values: payload.age_values }}] }},
                    type: 'bar', height: 240, colors: ['#28a745']
                }});
            }}
            if (document.getElementById('ipd-chart-topdd') && payload.top_dd_labels.length) {{
                new frappe.Chart('#ipd-chart-topdd', {{
                    data: {{ labels: payload.top_dd_labels,
                            datasets: [{{ name: '{_('Admissions')}', values: payload.top_dd_values }}] }},
                    type: 'bar', height: 260, colors: ['#5e64ff'],
                    axisOptions: {{ xAxisMode: 'tick' }}
                }});
            }}
            if (document.getElementById('ipd-chart-dc') && payload.dc_labels.length) {{
                new frappe.Chart('#ipd-chart-dc', {{
                    data: {{ labels: payload.dc_labels,
                            datasets: [{{ values: payload.dc_values }}] }},
                    type: 'donut', height: 260,
                    colors: ['#28a745', '#ffa00a', '#ff5858', '#7158e2', '#9aa6b3']
                }});
            }}
            if (document.getElementById('ipd-chart-doctors') && payload.docs_labels.length) {{
                new frappe.Chart('#ipd-chart-doctors', {{
                    data: {{ labels: payload.docs_labels,
                            datasets: [{{ name: '{_('Unique Patients')}', values: payload.docs_values }}] }},
                    type: 'bar', height: 260, colors: ['#1f8de0'],
                    axisOptions: {{ xAxisMode: 'tick' }}
                }});
            }}
        }} catch (e) {{
            console && console.warn && console.warn('InpatientDashboard render error:', e);
        }}
    }}
    render();
}})();
</script>
"""
    return html


# ---------------------------------------------------------------------------
# AI Summary (single patient, OpenAI Responses API)
# ---------------------------------------------------------------------------
# Reuses the same key resolution & Responses API shape as
# patient_patch.api.clinical_intel_ai. The prompt is tailored to inpatient
# activity so the doctor gets a compact stay-by-stay recap.

def _get_openai_api_key() -> str:
    try:
        hs = frappe.get_cached_doc("Healthcare Settings")
        if hs and hs.meta.has_field("custom_openai_api_key"):
            key = hs.get_password("custom_openai_api_key")
            if key:
                return key
    except Exception:
        pass
    key = frappe.conf.get("openai_api_key")
    if key:
        return key
    return os.environ.get("OPENAI_API_KEY", "")


def _strip_html(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _extract_output_text(data: Dict[str, Any]) -> str:
    output_text = data.get("output_text")
    if output_text:
        return output_text.strip()
    output = data.get("output", []) or []
    for item in output:
        if item.get("type") != "message":
            continue
        for content in item.get("content", []) or []:
            if content.get("type") == "output_text" and content.get("text"):
                return content["text"].strip()
    return ""


def _build_patient_inpatient_context(patient: str, from_date, to_date,
                                     statuses: List[str], date_basis: str) -> str:
    """Compact context of the patient's inpatient stays in the window."""
    pat = frappe.get_doc("Patient", patient)
    parts: List[str] = []
    parts.append(f"Patient: {pat.patient_name or patient}")
    if pat.get("sex"):
        parts.append(f"Sex: {pat.sex}")
    if pat.get("dob"):
        d = getdate(pat.dob)
        t = getdate(today())
        years = t.year - d.year - ((t.month, t.day) < (d.month, d.day))
        parts.append(f"Age: {years}")
    parts.append(f"Period: {from_date} to {to_date} ({date_basis})")

    # Fetch inpatient records in window (match same criteria as the report)
    if date_basis == "Discharge Date":
        date_field = "discharge_datetime"
    elif date_basis == "Scheduled Date":
        date_field = "scheduled_date"
    else:
        date_field = "admitted_datetime"

    filters = {
        "patient": patient,
        date_field: ["between", [str(from_date), f"{to_date} 23:59:59"]],
    }
    if statuses:
        filters["status"] = ["in", statuses]

    stays = frappe.get_all(
        "Inpatient Record",
        filters=filters,
        fields=[
            "name", "status", "admitted_datetime", "discharge_datetime",
            "scheduled_date", "expected_discharge",
            "medical_department", "primary_practitioner",
            "discharge_practitioner", "custom_discharge_condition",
            "discharge_note", "discharge_instructions",
            "followup_date",
        ],
        order_by="admitted_datetime asc",
    )

    parts.append(f"Total inpatient stays in period: {len(stays)}")

    for st in stays:
        header = (
            f"\n[Stay {st['name']} · Status {st.get('status') or ''}"
            f" · Dept {st.get('medical_department') or ''}]"
        )
        parts.append(header)
        if st.get("admitted_datetime"):
            parts.append(f"Admitted: {st['admitted_datetime']}")
        if st.get("discharge_datetime"):
            parts.append(f"Discharged: {st['discharge_datetime']}")
        if st.get("scheduled_date") and not st.get("admitted_datetime"):
            parts.append(f"Scheduled: {st['scheduled_date']}")
        if st.get("expected_discharge"):
            parts.append(f"Expected discharge: {st['expected_discharge']}")
        if st.get("primary_practitioner"):
            parts.append(f"Primary doctor: {st['primary_practitioner']}")
        if st.get("discharge_practitioner"):
            parts.append(f"Discharge doctor: {st['discharge_practitioner']}")
        if st.get("custom_discharge_condition"):
            parts.append(f"Discharge condition: {st['custom_discharge_condition']}")
        if st.get("followup_date"):
            parts.append(f"Follow-up: {st['followup_date']}")

        try:
            ip = frappe.get_doc("Inpatient Record", st["name"])
        except Exception:
            continue

        # Chief complaints
        cc_lines = []
        for cc in (ip.get("chief_complaint") or []):
            c = (cc.get("complaint") if hasattr(cc, "get") else None) or ""
            if c:
                cc_lines.append(_strip_html(c))
        if cc_lines:
            parts.append("Chief complaints: " + "; ".join(cc_lines[:8]))

        # Admission diagnosis
        adm_dx = []
        for dx in (ip.get("diagnosis") or []):
            d = (dx.get("diagnosis") if hasattr(dx, "get") else None) or ""
            if d:
                adm_dx.append(d)
        if adm_dx:
            parts.append("Admission diagnosis: " + "; ".join(adm_dx[:8]))

        # Discharge diagnosis
        disch_dx = []
        for dx in (ip.get("custom_diagnosis_on_discharge") or []):
            d = (dx.get("diagnosis") if hasattr(dx, "get") else None) or ""
            if d:
                disch_dx.append(d)
        if disch_dx:
            parts.append("Discharge diagnosis: " + "; ".join(disch_dx[:8]))

        # Rooms
        rooms = []
        for occ in (ip.get("inpatient_occupancies") or []):
            su = (occ.get("service_unit") if hasattr(occ, "get") else None) or ""
            if su:
                rooms.append(su)
        if rooms:
            parts.append("Rooms: " + "; ".join(rooms[:6]))

        # Drugs during stay
        drug_lines = []
        for drug in (ip.get("drug_prescription") or []):
            name = drug.get("drug_name") or drug.get("drug_code") or ""
            dosage = drug.get("dosage") or ""
            period = drug.get("period") or ""
            if name:
                drug_lines.append(
                    " ".join([str(x) for x in [name, dosage, period] if x]).strip()
                )
        if drug_lines:
            parts.append("Prescription (during stay): " + "; ".join(drug_lines[:10]))

        # Discharge medication
        disch_meds = []
        for drug in (ip.get("custom_discharge_medication") or []):
            name = drug.get("drug_name") or drug.get("drug_code") or ""
            dosage = drug.get("dosage") or ""
            period = drug.get("period") or ""
            if name:
                disch_meds.append(
                    " ".join([str(x) for x in [name, dosage, period] if x]).strip()
                )
        if disch_meds:
            parts.append("Discharge medication: " + "; ".join(disch_meds[:10]))

        # Lab test prescription
        lab_lines = []
        for lab in (ip.get("lab_test_prescription") or []):
            code = lab.get("lab_test_code") or lab.get("lab_test_name") or ""
            if code:
                lab_lines.append(str(code))
        if lab_lines:
            parts.append("Labs ordered: " + "; ".join(lab_lines[:8]))

        # Procedure prescription
        proc_lines = []
        for pr in (ip.get("procedure_prescription") or []):
            code = pr.get("procedure") or pr.get("procedure_name") or ""
            if code:
                proc_lines.append(str(code))
        if proc_lines:
            parts.append("Procedures: " + "; ".join(proc_lines[:8]))

        # Notes
        note = _strip_html(ip.get("discharge_note") or "")
        if note:
            parts.append(f"Discharge note: {note[:400]}")
        instr = _strip_html(ip.get("discharge_instructions") or "")
        if instr:
            parts.append(f"Discharge instructions: {instr[:400]}")

    return "\n".join(parts)


@frappe.whitelist()
def generate_inpatient_period_summary(patient: str,
                                      from_date: str,
                                      to_date: str,
                                      statuses: Optional[str] = None,
                                      date_basis: str = "Admission Date") -> Dict[str, Any]:
    if not patient or not from_date or not to_date:
        return {"success": False,
                "message": _("Patient, From Date and To Date are required."),
                "summary": ""}

    api_key = _get_openai_api_key()
    if not api_key:
        return {"success": False,
                "message": _("OpenAI API key is not configured. Add it under Healthcare Settings."),
                "summary": ""}

    if not requests:
        return {"success": False,
                "message": _("Python `requests` package not available on the server."),
                "summary": ""}

    if isinstance(statuses, str):
        try:
            statuses_list = json.loads(statuses)
        except Exception:
            statuses_list = [s.strip() for s in statuses.split(",") if s.strip()]
    elif isinstance(statuses, list):
        statuses_list = statuses
    else:
        statuses_list = list(DEFAULT_STATUSES)
    statuses_list = [s for s in statuses_list if s in STATUS_VALUES] or list(DEFAULT_STATUSES)

    if date_basis not in ("Admission Date", "Discharge Date", "Scheduled Date"):
        date_basis = "Admission Date"

    try:
        from_d = getdate(from_date)
        to_d = getdate(to_date)
        context = _build_patient_inpatient_context(
            patient, from_d, to_d, statuses_list, date_basis,
        )
    except Exception as exc:
        return {"success": False, "message": str(exc), "summary": ""}

    prompt = f"""You are a senior physician writing a brief inpatient recap for a colleague.

Summarise the following patient's INPATIENT activity for the period.
Be very concise. Maximum 10 short bullet points covering, in this order, only what is supported by the data:
- stays & departments (admissions in window)
- primary doctors / discharge doctors
- chief complaints
- admission diagnoses
- procedures / labs during stay
- discharge diagnoses
- prescriptions during stay
- discharge medication
- discharge condition & follow-up plan
- overall trajectory

Rules:
- Strict: do not invent anything.
- Do not mention AI.
- Use plain text bullets starting with "• ".
- No headings, no preamble, no closing remarks.
- If a category has no data, skip it entirely.

Patient & period data:
{context}
""".strip()

    last_error = None
    for attempt in range(3):
        try:
            response = requests.post(
                "https://api.openai.com/v1/responses",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "gpt-5-mini",
                    "input": prompt,
                    "max_output_tokens": 800,
                    "reasoning": {"effort": "minimal"},
                    "text": {"verbosity": "low"},
                },
                timeout=60,
            )
            if response.status_code == 429:
                last_error = f"429: {response.text[:200]}"
                time.sleep(2 * (attempt + 1))
                continue
            if response.status_code >= 400:
                last_error = f"{response.status_code}: {response.text[:300]}"
                break
            data = response.json()
            text = _extract_output_text(data)
            if text:
                return {"success": True, "message": "", "summary": text}
            if data.get("status") == "incomplete":
                last_error = f"Incomplete: {data.get('incomplete_details')}"
            else:
                last_error = "No output text in response."
            continue
        except Exception as exc:
            last_error = str(exc)
            time.sleep(2 * (attempt + 1))

    frappe.log_error(last_error or "Unknown OpenAI error",
                     "Inpatient Diagnosis Report AI Summary Error")
    return {"success": False,
            "message": _("Could not generate summary now. Please try again."),
            "summary": ""}


# ---------------------------------------------------------------------------
# Printable A4 landscape report
# ---------------------------------------------------------------------------

@frappe.whitelist()
def get_print_html(filters: Optional[str] = None) -> str:
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except Exception:
            filters = {}
    filters = filters or {}

    f = _normalise_filters(filters)
    schema = _resolve_schema()
    rows = get_data(f, schema)

    if not rows:
        return _build_print_html_empty(f)

    agg = _aggregate(rows, f["group_by"])
    return _build_print_html(f, rows, agg, schema)


def _site_brand() -> Dict[str, str]:
    company = ""
    try:
        company = frappe.defaults.get_global_default("company") or ""
    except Exception:
        pass
    return {"company": company or "Hospital"}


def _build_print_html_empty(f: Dict[str, Any]) -> str:
    brand = _site_brand()
    return f"""<!doctype html><html><head>
<meta charset="utf-8"><title>Inpatient Diagnosis History</title>
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;padding:40px;color:#333}}</style>
</head><body>
<h2>{escape_html(brand['company'])}</h2>
<h3>Inpatient Diagnosis History</h3>
<p>From {f['from_date']} to {f['to_date']}</p>
<p style="color:#888">No data found for the selected filters.</p>
</body></html>"""


def _filters_summary(f: Dict[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = [
        ("Period", f"{f['from_date']} → {f['to_date']}"),
        ("Date Basis", f["date_basis"]),
        ("Status", ", ".join(f["statuses"])),
    ]
    if f.get("primary_practitioner"):
        out.append(("Primary Doctor", f["primary_practitioner"]))
    if f.get("discharge_practitioner"):
        out.append(("Discharge Doctor", f["discharge_practitioner"]))
    if f.get("patient"):
        out.append(("Patient", f["patient"]))
    if f.get("medical_department"):
        out.append(("Department", f["medical_department"]))
    if f.get("discharge_condition"):
        out.append(("Discharge Condition", f["discharge_condition"]))
    if f.get("diagnosis"):
        out.append(("Diagnosis", f["diagnosis"]))
    if f.get("city"):
        if f.get("city_display") and f["city_display"] != f["city"]:
            out.append(("City", f"{f['city_display']}  ({f['city']})"))
        else:
            out.append(("City", f["city"]))
    if f.get("sex"):
        out.append(("Sex", f["sex"]))
    if f.get("age_groups"):
        out.append(("Age Groups", ", ".join(f["age_groups"])))
    if f.get("min_los_days"):
        out.append(("Min LOS (d)", str(f["min_los_days"])))
    if f.get("max_los_days"):
        out.append(("Max LOS (d)", str(f["max_los_days"])))
    out.append(("Group By", f["group_by"]))
    return out


def _build_print_html(f: Dict[str, Any], rows: List[Dict[str, Any]],
                      agg: Dict[str, Any], schema: Dict[str, Optional[str]]) -> str:
    brand = _site_brand()

    # KPIs
    kpi_cards = [
        ("Total Admissions", agg["total_admissions"], "#1f8de0"),
        ("Discharged", agg["discharged_count"], "#28a745"),
        ("Currently Admitted", agg["currently_admitted"], "#ffa00a"),
        ("Avg LOS (days)", f"{agg['avg_los']:.2f}", "#7158e2"),
        ("30-day Readmissions", agg["readmissions_30d"], "#c0392b"),
        ("Total Unbilled", f"{agg['total_unbilled']:,.2f}", "#2c3e50"),
    ]
    kpis_html = "".join(
        f"<div class='kpi' style='border-top:3px solid {color}'>"
        f"<div class='kpi-label'>{escape_html(label)}</div>"
        f"<div class='kpi-value'>{value}</div></div>"
        for label, value, color in kpi_cards
    )

    # Top discharge diagnoses
    top_dd = sorted(agg["disch_diag_encs"].items(), key=lambda kv: kv[1], reverse=True)[:10]
    total_dd = max(sum(agg["disch_diag_encs"].values()), 1)
    if top_dd:
        rows_html = "".join(
            f"<tr><td>{i+1}</td>"
            f"<td>{escape_html(name)}</td>"
            f"<td class='r'>{agg['disch_diag_patients'].get(name, 0)}</td>"
            f"<td class='r'>{cnt}</td>"
            f"<td class='r'>{(cnt/total_dd)*100:.1f}%</td></tr>"
            for i, (name, cnt) in enumerate(top_dd)
        )
        dd_table = f"""
        <table class='tbl'>
            <thead><tr><th>#</th><th>Discharge Diagnosis</th>
            <th class='r'>Patients</th><th class='r'>Adm.</th><th class='r'>%</th></tr></thead>
            <tbody>{rows_html}</tbody>
        </table>"""
    else:
        dd_table = "<div class='muted'>No discharge diagnoses.</div>"

    # Top primary doctors
    top_docs = sorted(
        agg["primary_doctor_patients"].items(),
        key=lambda kv: (kv[1], agg["primary_doctor_ips"].get(kv[0], 0)),
        reverse=True,
    )[:10]
    if top_docs:
        rows_html = "".join(
            f"<tr><td>{i+1}</td>"
            f"<td>{escape_html(prac)}</td>"
            f"<td class='r'>{pat}</td>"
            f"<td class='r'>{agg['primary_doctor_ips'].get(prac, 0)}</td></tr>"
            for i, (prac, pat) in enumerate(top_docs)
        )
        doc_table = f"""
        <table class='tbl'>
            <thead><tr><th>#</th><th>Primary Doctor</th>
            <th class='r'>Patients</th><th class='r'>Adm.</th></tr></thead>
            <tbody>{rows_html}</tbody>
        </table>"""
    else:
        doc_table = "<div class='muted'>No doctor data.</div>"

    # Length of stay
    los_rows = "".join(
        f"<tr><td>{escape_html(label)}</td><td class='r'>{count}</td></tr>"
        for label, count in agg["los_bucket_counts"].items()
    )
    los_table = f"""
    <table class='tbl'>
        <thead><tr><th>LOS Bucket</th><th class='r'>Admissions</th></tr></thead>
        <tbody>{los_rows}</tbody>
    </table>"""

    # Discharge conditions
    dc_rows = "".join(
        f"<tr><td>{escape_html(k)}</td><td class='r'>{v}</td></tr>"
        for k, v in sorted(agg["discharge_conditions"].items(), key=lambda kv: kv[1], reverse=True)
    )
    dc_table = f"""
    <table class='tbl'>
        <thead><tr><th>Discharge Condition</th><th class='r'>Count</th></tr></thead>
        <tbody>{dc_rows or "<tr><td colspan='2' class='muted'>—</td></tr>"}</tbody>
    </table>"""

    # Departments
    dep_rows = "".join(
        f"<tr><td>{escape_html(k)}</td><td class='r'>{v}</td></tr>"
        for k, v in sorted(agg["departments"].items(), key=lambda kv: kv[1], reverse=True)[:10]
    )
    dep_table = f"""
    <table class='tbl'>
        <thead><tr><th>Department</th><th class='r'>Admissions</th></tr></thead>
        <tbody>{dep_rows or "<tr><td colspan='2' class='muted'>—</td></tr>"}</tbody>
    </table>"""

    # Detail rows
    def _fmt_dt(x):
        if not x:
            return ""
        try:
            from frappe.utils import get_datetime
            return get_datetime(x).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return cstr(x)[:16]

    def _fmt_los(x):
        if x is None:
            return ""
        try:
            return f"{flt(x):.2f}"
        except Exception:
            return ""

    detail_rows_html = "".join(
        f"<tr>"
        f"<td>{escape_html(cstr(r.get('inpatient_record') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('status') or ''))}</td>"
        f"<td>{escape_html(_fmt_dt(r.get('admitted_datetime')))}</td>"
        f"<td>{escape_html(_fmt_dt(r.get('discharge_datetime')))}</td>"
        f"<td class='r'>{_fmt_los(r.get('los_days'))}</td>"
        f"<td>{escape_html(cstr(r.get('patient_name') or r.get('patient') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('age_display') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('sex') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('medical_department') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('primary_practitioner') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('discharge_diagnosis') or r.get('admission_diagnosis') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('discharge_condition') or ''))}</td>"
        f"<td>{escape_html(cstr(r.get('rooms') or ''))}</td>"
        f"<td class='r'>{flt(r.get('unbilled_balance') or 0):,.2f}</td>"
        f"</tr>"
        for r in rows
    )

    filter_chips_html = "".join(
        f"<span class='chip'><b>{escape_html(label)}:</b> {escape_html(cstr(value))}</span>"
        for label, value in _filters_summary(f)
    )

    generated = frappe.utils.now_datetime().strftime("%Y-%m-%d %H:%M")
    user = frappe.session.user

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Inpatient Diagnosis History — {f['from_date']} to {f['to_date']}</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm 10mm 14mm 10mm; }}

  *, *::before, *::after {{ box-sizing: border-box; }}
  html, body {{
      margin: 0; padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
                   "Helvetica Neue", Arial, sans-serif;
      color: #1f2933; background: #fff;
      font-size: 11px; line-height: 1.45;
  }}
  .page {{ padding: 0 6mm; }}

  .doc-header {{
      display: flex; justify-content: space-between; align-items: flex-end;
      border-bottom: 3px solid #2c3e50; padding: 8px 0 10px; margin-bottom: 10px;
  }}
  .doc-header .brand {{ display: flex; align-items: center; gap: 12px; }}
  .doc-header .brand .logo {{
      width: 44px; height: 44px; border-radius: 50%;
      background: linear-gradient(135deg, #2c3e50, #1f8de0);
      color: #fff; display: flex; align-items: center; justify-content: center;
      font-size: 22px; font-weight: 700;
  }}
  .doc-header .brand h1 {{ margin: 0; font-size: 14px; color: #2c3e50; font-weight: 700; }}
  .doc-header .brand h2 {{ margin: 0; font-size: 11px; color: #607080; font-weight: 500; }}
  .doc-header .meta {{ text-align: right; font-size: 10px; color: #607080; }}
  .doc-header .meta .title {{
      font-size: 13px; color: #2c3e50; font-weight: 700; margin-bottom: 2px;
  }}

  .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
  .chip {{
      background: #f1f5f9; border: 1px solid #e2e8f0;
      border-radius: 999px; padding: 3px 10px; font-size: 10px; color: #334155;
  }}
  .chip b {{ color: #1f2933; font-weight: 600; }}

  .kpis {{
      display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px;
      margin-bottom: 12px;
  }}
  .kpi {{
      background: #fff; border: 1px solid #e2e8f0; border-radius: 8px;
      padding: 8px 10px; box-shadow: 0 1px 2px rgba(0,0,0,.03);
  }}
  .kpi-label {{
      font-size: 8.5px; text-transform: uppercase; letter-spacing: .06em;
      color: #607080; font-weight: 600;
  }}
  .kpi-value {{ font-size: 18px; font-weight: 700; color: #1f2933; margin-top: 2px; }}

  .grid-3 {{ display: grid; grid-template-columns: 2fr 2fr 1fr 1fr 1fr; gap: 10px; }}
  .panel {{
      background: #fff; border: 1px solid #e2e8f0; border-radius: 8px;
      padding: 8px 10px;
  }}
  .panel h3 {{
      margin: 0 0 6px; font-size: 10px; text-transform: uppercase;
      letter-spacing: .06em; color: #1f8de0; font-weight: 700;
      border-bottom: 1px solid #e2e8f0; padding-bottom: 4px;
  }}

  .tbl {{ width: 100%; border-collapse: collapse; font-size: 10px; }}
  .tbl th, .tbl td {{
      padding: 4px 6px; border-bottom: 1px solid #eef2f7; text-align: left;
      vertical-align: top;
  }}
  .tbl th {{
      font-size: 9px; text-transform: uppercase; letter-spacing: .04em;
      color: #607080; font-weight: 600; background: #f8fafc;
  }}
  .tbl td.r, .tbl th.r {{ text-align: right; white-space: nowrap; }}

  .detail-section {{ margin-top: 12px; }}
  .detail-section h3 {{
      margin: 0 0 6px; font-size: 11px; color: #2c3e50; font-weight: 700;
      border-bottom: 2px solid #2c3e50; padding-bottom: 4px;
  }}
  .detail {{ width: 100%; border-collapse: collapse; font-size: 9.5px; }}
  .detail th {{
      background: #2c3e50; color: #fff; font-weight: 600;
      padding: 5px 6px; text-align: left; font-size: 9px;
      text-transform: uppercase; letter-spacing: .04em;
  }}
  .detail td {{
      padding: 4px 6px; border-bottom: 1px solid #eef2f7; vertical-align: top;
  }}
  .detail tr:nth-child(even) td {{ background: #fafbfc; }}

  .muted {{ color: #94a3b8; font-style: italic; padding: 6px 0; }}

  .doc-footer {{
      margin-top: 12px; padding-top: 6px; border-top: 1px solid #e2e8f0;
      display: flex; justify-content: space-between;
      font-size: 9px; color: #94a3b8;
  }}

  .toolbar {{
      position: fixed; top: 12px; right: 12px; z-index: 9999;
      display: flex; gap: 8px;
  }}
  .toolbar button {{
      background: #1f8de0; color: #fff; border: 0; border-radius: 6px;
      padding: 8px 16px; font-size: 12px; font-weight: 600; cursor: pointer;
      box-shadow: 0 2px 6px rgba(0,0,0,.15);
  }}
  .toolbar button.secondary {{ background: #607080; }}
  @media print {{
      .toolbar {{ display: none !important; }}
      .panel, .kpi {{ break-inside: avoid; }}
      .detail tr {{ page-break-inside: avoid; }}
      .detail thead {{ display: table-header-group; }}
  }}
</style>
</head>
<body>

<div class="toolbar">
  <button onclick="window.print()">🖨️ Print</button>
  <button class="secondary" onclick="window.close()">Close</button>
</div>

<div class="page">

  <div class="doc-header">
    <div class="brand">
      <div class="logo">+</div>
      <div>
        <h1>{escape_html(brand['company'])}</h1>
        <h2>Inpatient Analytics</h2>
      </div>
    </div>
    <div class="meta">
      <div class="title">Inpatient Diagnosis History</div>
      <div>Generated {generated} · by {escape_html(user)}</div>
    </div>
  </div>

  <div class="chips">{filter_chips_html}</div>

  <div class="kpis">{kpis_html}</div>

  <div class="grid-3">
    <div class="panel"><h3>Top Discharge Diagnoses</h3>{dd_table}</div>
    <div class="panel"><h3>Top Primary Doctors</h3>{doc_table}</div>
    <div class="panel"><h3>Length of Stay</h3>{los_table}</div>
    <div class="panel"><h3>Discharge Conditions</h3>{dc_table}</div>
    <div class="panel"><h3>Departments</h3>{dep_table}</div>
  </div>

  <div class="detail-section">
    <h3>Inpatient Detail ({len(rows)} records)</h3>
    <table class="detail">
      <thead>
        <tr>
          <th>Inpatient #</th><th>Status</th>
          <th>Admitted</th><th>Discharged</th><th class='r'>LOS</th>
          <th>Patient</th><th>Age</th><th>Sex</th>
          <th>Dept</th><th>Doctor</th>
          <th>Diagnosis (D/A)</th><th>Condition</th>
          <th>Room(s)</th><th class='r'>Unbilled</th>
        </tr>
      </thead>
      <tbody>
        {detail_rows_html}
      </tbody>
    </table>
  </div>

  <div class="doc-footer">
    <div>{escape_html(brand['company'])} · Confidential — for clinical use only</div>
    <div>Inpatient Diagnosis History</div>
  </div>

</div>

<script>
  window.addEventListener('load', function () {{
    setTimeout(function () {{ try {{ window.print(); }} catch (e) {{}} }}, 350);
  }});
</script>

</body>
</html>"""
    return html
