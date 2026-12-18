import frappe
from frappe.utils import cint


def get_prescription_comment(service_request, template):
    """Doctor's comment from the encounter's Lab Prescription row (lab or imaging table)."""
    if not service_request or not template:
        return None

    sr = frappe.db.get_value(
        "Service Request", service_request, ["order_group", "patient", "order_date", "comment"], as_dict=True
    )
    if not sr:
        return None
    if sr.comment:
        return sr.comment

    encounters = [sr.order_group] if sr.order_group else []
    if not encounters and sr.patient and sr.order_date:
        # Imaging orders (server script) have no encounter link: match patient + encounter date
        encounters = frappe.get_all(
            "Patient Encounter",
            filters={"patient": sr.patient, "encounter_date": sr.order_date, "docstatus": 1},
            pluck="name",
        )
    if not encounters:
        return None

    rows = frappe.get_all(
        "Lab Prescription",
        filters={
            "parenttype": "Patient Encounter",
            "parent": ["in", encounters],
            "lab_test_code": template,
            "lab_test_comment": ["is", "set"],
        },
        pluck="lab_test_comment",
        order_by="idx asc",
        limit=1,
    )
    return rows[0] if rows else None


def before_insert_lab_test(doc, method=None):
    if doc.get("lab_test_comment"):
        return
    comment = get_prescription_comment(doc.get("service_request"), doc.get("template"))
    if comment:
        doc.lab_test_comment = comment


def backfill_lab_test_comments(dry_run=1):
    """bench --site <site> execute patient_patch.patient_patch.lab_test_comment.backfill_lab_test_comments --kwargs "{'dry_run': 0}" """
    tests = frappe.get_all(
        "Lab Test",
        filters={"service_request": ["is", "set"], "docstatus": ["<", 2], "lab_test_comment": ["is", "not set"]},
        fields=["name", "service_request", "template", "lab_test_comment"],
    )
    updated = []
    for t in tests:
        if t.lab_test_comment:
            continue
        comment = get_prescription_comment(t.service_request, t.template)
        if comment:
            updated.append(t.name)
            if not cint(dry_run):
                frappe.db.set_value("Lab Test", t.name, "lab_test_comment", comment, update_modified=False)
    if not cint(dry_run):
        frappe.db.commit()
    print(("DRY RUN " if cint(dry_run) else "") + f"{frappe.local.site}: {len(updated)} lab test(s) {updated}")
