"""
Keep Service Requests (and draft Sales Invoices) in sync with the lab / imaging
rows of a submitted Patient Encounter.

Flow covered:
- Encounter submit: healthcare creates SRs for lab rows, then re-saves the encounter
  (on_update_after_submit) -> we create/link SRs for imaging rows and any row left without one.
- Doctor edits the submitted encounter later (adds / removes rows, edits comments):
  * added row   -> new SR (or adopt an unlinked SR made by the old imaging server script)
                   + appended to the patient's draft invoice that already bills this encounter
  * removed row -> SR not invoiced: cancelled and removed from draft invoices
                   SR invoiced    : kept, warning shown (needs credit note / manual review)
  * comment     -> copied to the SR and to the draft Lab Test (if any)
- Sales Invoice validate: refuses items that point to a cancelled Service Request.
"""

import frappe
from frappe import _
from frappe.utils import cint

IMAGING_TABLE = "custom_imaging_order"

# table -> how its rows map to a Service Request
TABLES = {
    "lab_test_prescription": {
        "code": "lab_test_code", "comment": "lab_test_comment", "template_dt": "Lab Test Template",
        "child_dt": "Lab Prescription", "result_dt": "Lab Test",
    },
    IMAGING_TABLE: {
        "code": "lab_test_code", "comment": "lab_test_comment", "template_dt": "Lab Test Template",
        "child_dt": "Lab Prescription", "result_dt": "Lab Test",
    },
    "procedure_prescription": {
        "code": "procedure", "comment": "comments", "template_dt": "Clinical Procedure Template",
        "child_dt": "Procedure Prescription", "result_dt": "Clinical Procedure",
    },
}


# ---------------------------------------------------------------- helpers
def imaging_handled_by_server_script():
    """Old sites create imaging SRs with a Server Script. While it is enabled we don't touch imaging rows."""
    return bool(
        frappe.get_all(
            "Server Script",
            filters={
                "reference_doctype": "Patient Encounter",
                "disabled": 0,
                "script": ["like", f"%{IMAGING_TABLE}%"],
            },
            limit=1,
        )
    )


def active_tables(doc):
    tables = [t for t in TABLES if doc.meta.has_field(t)]
    if IMAGING_TABLE in tables and imaging_handled_by_server_script():
        tables.remove(IMAGING_TABLE)
    return tables


def get_rows(doc, tables):
    rows = []
    for t in tables:
        cfg = TABLES[t]
        for row in doc.get(t) or []:
            if row.get(cfg["code"]) and not row.get("observation_template"):
                rows.append((row, cfg))
    return rows


def find_unlinked_sr(doc, cfg, template, used):
    """SR made outside the encounter flow (old imaging server script): no order_group, same patient/template/date."""
    for sr in frappe.get_all(
        "Service Request",
        filters={
            "patient": doc.patient,
            "template_dt": cfg["template_dt"],
            "template_dn": template,
            "order_date": doc.encounter_date,
            "docstatus": 1,
            "order_group": ["is", "not set"],
        },
        pluck="name",
        order_by="creation asc",
    ):
        if sr in used or frappe.db.exists(cfg["child_dt"], {"service_request": sr}):
            continue
        return sr
    return None


def create_sr(doc, row, cfg):
    template = frappe.get_doc(cfg["template_dt"], row.get(cfg["code"]))
    order = doc.get_order_details(template, row)
    order.insert(ignore_permissions=True, ignore_mandatory=True)
    order.submit()
    return order.name


# ---------------------------------------------------------------- encounter sync
def sync_encounter_service_requests(doc, method=None):
    if doc.doctype != "Patient Encounter" or doc.docstatus != 1:
        return

    tables = active_tables(doc)
    used, created, cancelled, kept_invoiced = set(), [], [], []

    # 1. every row must point to a live SR of the same template
    for row, cfg in get_rows(doc, tables):
        code = row.get(cfg["code"])
        comment = row.get(cfg["comment"]) or None
        sr_name = row.get("service_request")
        if sr_name:
            sr = frappe.db.get_value(
                "Service Request", sr_name, ["docstatus", "template_dn", "comment"], as_dict=True
            )
            if sr and sr.docstatus == 1 and sr.template_dn == code:
                used.add(sr_name)
                if (sr.comment or None) != comment:
                    frappe.db.set_value("Service Request", sr_name, "comment", comment, update_modified=False)
                    if cfg["result_dt"] == "Lab Test":
                        sync_lab_test_comment(sr_name, comment)
                continue

        sr_name = find_unlinked_sr(doc, cfg, code, used)
        if sr_name:
            frappe.db.set_value(
                "Service Request",
                sr_name,
                {"order_group": doc.name, "source_doc": "Patient Encounter", "comment": comment},
                update_modified=False,
            )
        else:
            sr_name = create_sr(doc, row, cfg)
            created.append(sr_name)
        row.db_set("service_request", sr_name, update_modified=False)
        used.add(sr_name)

    # 2. SRs of this encounter that no longer have a row = removed by the doctor
    template_dts = {TABLES[t]["template_dt"] for t in tables}
    for sr in frappe.get_all(
        "Service Request",
        filters={"order_group": doc.name, "template_dt": ["in", list(template_dts)], "docstatus": 1},
        fields=["name", "billing_status", "template_dt", "template_dn"],
    ):
        if sr.name in used:
            continue
        # imaging SRs are only ours to cancel when we manage imaging rows
        if sr.template_dt == "Lab Test Template" and IMAGING_TABLE not in tables and is_imaging_template(sr.template_dn):
            continue
        result_dt = "Clinical Procedure" if sr.template_dt == "Clinical Procedure Template" else "Lab Test"
        if sr.billing_status == "Pending" and not frappe.db.exists(
            result_dt, {"service_request": sr.name, "docstatus": ["<", 2]}
        ):
            remove_sr_from_draft_invoices(sr.name)
            sr_doc = frappe.get_doc("Service Request", sr.name)
            sr_doc.flags.ignore_permissions = True
            sr_doc.cancel()
            cancelled.append(f"{sr.name} ({sr.template_dn})")
        else:
            kept_invoiced.append(f"{sr.name} ({sr.template_dn}, {sr.billing_status})")

    # 3. new SRs go into the draft invoice that already bills this encounter
    if created:
        add_srs_to_draft_invoice(doc, created)

    if cancelled:
        frappe.msgprint(_("Cancelled removed orders: {0}").format(", ".join(cancelled)), alert=True)
    if kept_invoiced:
        msg = _("Removed orders already invoiced / in progress, not cancelled: {0}. Review the invoice (credit note) and lab tests / procedures.").format(
            ", ".join(kept_invoiced)
        )
        frappe.msgprint(msg, indicator="orange")
        if not frappe.db.exists(
            "Comment",
            {"reference_doctype": doc.doctype, "reference_name": doc.name, "content": msg},
        ):
            doc.add_comment("Comment", msg)


def block_invoiced_lab_removal(doc, method=None):
    """Patient Encounter before_update_after_submit: a lab test that is already invoiced
    (or whose Lab Test exists) cannot be removed from a submitted encounter."""
    before = doc.get_doc_before_save()
    if not before:
        return
    now_rows = {r.name for r in (doc.get("lab_test_prescription") or [])}
    blocked = []
    for row in before.get("lab_test_prescription") or []:
        if row.name in now_rows or not row.get("service_request"):
            continue
        sr = frappe.db.get_value(
            "Service Request", row.service_request, ["billing_status", "docstatus"], as_dict=True
        )
        if not sr or sr.docstatus != 1:
            continue
        has_result = frappe.db.exists("Lab Test", {"service_request": row.service_request, "docstatus": ["<", 2]})
        if sr.billing_status != "Pending" or has_result:
            blocked.append(row.lab_test_name or row.lab_test_code)
    if blocked:
        frappe.throw(
            _("Cannot remove lab tests that are already invoiced or in the lab: {0}").format(", ".join(blocked)),
            title=_("Lab test already invoiced"),
        )


def is_imaging_template(template):
    group = frappe.db.get_value("Lab Test Template", template, "lab_test_group")
    return (group or "").upper() in ("IMAGING", "MRI")


def sync_lab_test_comment(sr_name, comment):
    for lt in frappe.get_all("Lab Test", filters={"service_request": sr_name, "docstatus": 0}, pluck="name"):
        frappe.db.set_value("Lab Test", lt, "lab_test_comment", comment, update_modified=False)


# ---------------------------------------------------------------- draft invoices
def draft_invoices_with_sr(sr_names):
    return frappe.get_all(
        "Sales Invoice Item",
        filters={"reference_dt": "Service Request", "reference_dn": ["in", sr_names], "docstatus": 0},
        pluck="parent",
        distinct=True,
    )


def remove_sr_from_draft_invoices(sr_name):
    for inv_name in draft_invoices_with_sr([sr_name]):
        inv = frappe.get_doc("Sales Invoice", inv_name)
        keep = [i for i in inv.items if not (i.reference_dt == "Service Request" and i.reference_dn == sr_name)]
        if not keep:
            inv.add_comment("Comment", _("Service Request {0} was cancelled by the doctor; it was the only item.").format(sr_name))
            continue
        inv.set("items", keep)
        inv.flags.ignore_permissions = True
        inv.save()
        inv.add_comment("Comment", _("Removed cancelled Service Request {0} (doctor changed the order).").format(sr_name))


def add_srs_to_draft_invoice(doc, sr_names):
    encounter_srs = frappe.get_all(
        "Service Request", filters={"order_group": doc.name, "name": ["not in", sr_names]}, pluck="name"
    )
    if not encounter_srs:
        return
    drafts = draft_invoices_with_sr(encounter_srs)
    if not drafts:
        return  # no draft yet: cashier picks them up with "Get Items From > Healthcare Services"

    inv = frappe.get_doc("Sales Invoice", drafts[0])
    for sr_name in sr_names:
        sr = frappe.db.get_value("Service Request", sr_name, ["template_dt", "template_dn", "quantity"], as_dict=True)
        item, billable = frappe.db.get_value(sr.template_dt, sr.template_dn, ["item", "is_billable"])
        if not cint(billable) or not item:
            continue
        inv.append(
            "items",
            {
                "item_code": item,
                "qty": sr.quantity or 1,
                "reference_dt": "Service Request",
                "reference_dn": sr_name,
            },
        )
    inv.set_missing_item_details()
    inv.flags.ignore_permissions = True
    inv.save()
    inv.add_comment("Comment", _("Added new orders from {0}: {1}").format(doc.name, ", ".join(sr_names)))


# ---------------------------------------------------------------- invoice guard
def validate_sales_invoice_service_requests(doc, method=None):
    if doc.docstatus != 0 and doc.get("_action") != "submit":
        return
    bad = []
    for item in doc.get("items") or []:
        if item.get("reference_dt") == "Service Request" and item.get("reference_dn"):
            if frappe.db.get_value("Service Request", item.reference_dn, "docstatus") == 2:
                bad.append(f"Row {item.idx}: {item.item_code} ({item.reference_dn})")
    if bad:
        frappe.throw(
            _("These items were cancelled by the doctor, remove them:<br>{0}").format("<br>".join(bad)),
            title=_("Cancelled Orders"),
        )


# ---------------------------------------------------------------- one-time backfill
def link_existing_imaging_requests(dry_run=1):
    """Link old imaging SRs (made by the server script) to their encounter rows.
    bench --site <site> execute patient_patch.patient_patch.service_request_sync.link_existing_imaging_requests --kwargs "{'dry_run': 0}"
    """
    linked = []
    encounters = frappe.get_all(
        "Lab Prescription",
        filters={"parentfield": IMAGING_TABLE, "service_request": ["is", "not set"], "docstatus": 1},
        pluck="parent",
        distinct=True,
    )
    for enc in encounters:
        doc = frappe.get_doc("Patient Encounter", enc)
        used = set()
        for row in doc.get(IMAGING_TABLE) or []:
            if row.service_request or not row.lab_test_code:
                continue
            sr = find_unlinked_sr(doc, TABLES[IMAGING_TABLE], row.lab_test_code, used)
            if not sr:
                continue
            used.add(sr)
            linked.append(f"{enc}:{row.lab_test_code}->{sr}")
            if not cint(dry_run):
                frappe.db.set_value(
                    "Service Request", sr,
                    {"order_group": enc, "source_doc": "Patient Encounter", "comment": row.lab_test_comment},
                    update_modified=False,
                )
                row.db_set("service_request", sr, update_modified=False)
    if not cint(dry_run):
        frappe.db.commit()
    print(("DRY RUN " if cint(dry_run) else "") + f"{frappe.local.site}: linked {len(linked)}")
    for l in linked:
        print(" ", l)
