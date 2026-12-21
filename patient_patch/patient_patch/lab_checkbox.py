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
    return {
        "mode": "Checkbox",
        "groups": [{"department": d, "tests": t} for d, t in ordered],
    }
