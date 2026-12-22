"""Lab tests as tick boxes on Patient Encounter (optional, per site).

Healthcare Settings > Lab Test Entry: "Child Table" (default, standard ERPNext)
or "Checkbox". In Checkbox mode the encounter shows every billable lab test template
grouped by Medical Department; ticking adds / removes rows in the normal
lab_test_prescription table, so billing / service requests / Lab Tests are unchanged.
Rollback: set the option back to "Child Table".
"""

import frappe

IMAGING_GROUPS = ("IMAGING", "MRI")


@frappe.whitelist()
def get_lab_checkbox_setup():
    mode = frappe.db.get_single_value("Healthcare Settings", "custom_lab_test_entry_mode") or "Child Table"
    if mode != "Checkbox":
        return {"mode": "Child Table"}

    rows = frappe.get_all(
        "Lab Test Template",
        filters={"disabled": 0, "is_billable": 1},
        fields=["name", "lab_test_name", "department", "lab_test_group"],
        order_by="lab_test_name asc",
        limit_page_length=0,
    )
    groups = {}
    for r in rows:
        if (r.lab_test_group or "").upper() in IMAGING_GROUPS:
            continue
        dept = r.department or "Other"
        groups.setdefault(dept, []).append({"code": r.name, "label": r.lab_test_name or r.name})

    ordered = sorted(groups.items(), key=lambda kv: (kv[0] == "Other", kv[0].lower()))
    allowed = {t["code"]: t for _, tests in ordered for t in tests}
    return {
        "mode": "Checkbox",
        "common": [allowed[c] for c in _common_codes(allowed)],
        "groups": [{"department": d, "tests": t} for d, t in ordered],
    }


# tests doctors order every day (used to fill "Common Tests" when a site has little history)
COMMON_KEYWORDS = (
    "cbc", "esr", "crp", "fbs", "rbs", "random blood", "fasting blood", "hba1c", "urine", "stool",
    "lft", "rft", "lipid", "electrolyte", "tsh", "malaria", "pylori", "hbsag", "hcv", "hiv",
    "widal", "blood group", "creatinine", "glucose",
)
COMMON_SIZE = 24


def _common_codes(allowed):
    """The site's most ordered lab tests (last 90 days), topped up with everyday tests. Cached 1h."""
    key = "pp_lab_checkbox_common"
    cached = frappe.cache().get_value(key)
    if cached is not None:
        return [c for c in cached if c in allowed]

    used = frappe.db.sql(
        """select lab_test_code, count(*) n from `tabLab Prescription`
        where parenttype='Patient Encounter' and ifnull(lab_test_code,'')!=''
          and creation >= date_sub(now(), interval 90 day)
        group by lab_test_code order by n desc limit 60"""
    )
    codes = [c for c, _ in used if c in allowed][:COMMON_SIZE]
    if len(codes) < COMMON_SIZE:
        for code, t in sorted(allowed.items(), key=lambda kv: kv[1]["label"].lower()):
            if len(codes) >= COMMON_SIZE:
                break
            label = (t["label"] or code).lower()
            if code not in codes and any(k in label for k in COMMON_KEYWORDS):
                codes.append(code)
    codes.sort(key=lambda c: (allowed[c]["label"] or c).lower())
    frappe.cache().set_value(key, codes, expires_in_sec=3600)
    return codes
