"""
POS prescriptions: pharmacies load doctor prescriptions into POS Awesome.

Flow
- Patient Encounter gets its branch (= reception POS Profile, e.g. DUM / SHRQ) automatically:
  appointment invoice POS profile -> receptionist's latest invoice POS profile -> patient's latest
  appointment invoice POS profile.
- Pharmacy POS Profiles have custom_branch (the reception POS Profile they serve) and
  custom_prescription_button. Only those see the purple Prescription button, and only their branch.
- Loading a prescription puts the patient's customer + remaining medicines in the cart. Each cart line
  carries custom_drug_prescription_row_id / custom_patient_encounter.
- Sales Invoice submit adds the sold qty to Drug Prescription.custom_dispensed_qty; cancel / return
  takes it back. Encounter custom_dispense_status = Pending / Partly Dispensed / Dispensed.
"""

from typing import Dict, List, Optional

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

from patient_patch.patient_patch.prescription_invoice import (
    calculate_prescription_qty,
    get_customer_from_patient,
    resolve_item_code,
)

PENDING, PARTLY, DISPENSED = "Pending", "Partly Dispensed", "Dispensed"


# --------------------------------------------------------------------------------------------
# Branch detection
# --------------------------------------------------------------------------------------------

def _is_reception_profile(pos_profile: Optional[str]) -> bool:
    """A reception (branch) profile is any POS Profile that is not itself a pharmacy."""
    if not pos_profile:
        return False
    return not frappe.db.get_value("POS Profile", pos_profile, "custom_branch")


def _user_recent_branch(user: Optional[str], days: int = 7) -> Optional[str]:
    """The reception POS profile this user invoiced with most recently."""
    if not user or user in ("Administrator", "Guest"):
        return None
    for (profile,) in frappe.db.sql(
        """select pos_profile from `tabSales Invoice`
        where owner=%s and ifnull(pos_profile,'')!='' and creation >= %s
        order by creation desc limit 20""",
        (user, add_days(nowdate(), -days)),
    ):
        if _is_reception_profile(profile):
            return profile
    return None


def detect_encounter_branch(doc) -> Optional[str]:
    appointment = doc.get("appointment")
    if appointment:
        appt = frappe.db.get_value(
            "Patient Appointment", appointment, ["ref_sales_invoice", "owner"], as_dict=True
        ) or {}
        if appt.get("ref_sales_invoice"):
            profile = frappe.db.get_value("Sales Invoice", appt.ref_sales_invoice, "pos_profile")
            if _is_reception_profile(profile):
                return profile
        # unpaid appointment: the POS profile the receptionist used most recently
        branch = _user_recent_branch(appt.get("owner"))
        if branch:
            return branch

    # no appointment: the patient's most recent appointment invoice (last 3 days)
    if doc.get("patient"):
        for (profile,) in frappe.db.sql(
            """select si.pos_profile from `tabPatient Appointment` a
            join `tabSales Invoice` si on si.name = a.ref_sales_invoice
            where a.patient=%s and a.appointment_date >= %s and ifnull(si.pos_profile,'')!=''
            order by a.appointment_date desc, a.creation desc limit 5""",
            (doc.patient, add_days(nowdate(), -3)),
        ):
            if _is_reception_profile(profile):
                return profile

    # last resort: the doctor's own most recent branch invoice (today first, then last 7 days)
    user = doc.get("owner") or frappe.session.user
    return _user_recent_branch(user, days=1) or _user_recent_branch(user, days=7)


def set_encounter_branch(doc, method=None):
    """Patient Encounter validate: fill custom_branch once, automatically."""
    if not doc.meta.has_field("custom_branch") or doc.get("custom_branch"):
        return
    try:
        branch = detect_encounter_branch(doc)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Prescription branch detection")
        branch = None
    if branch:
        doc.custom_branch = branch


# --------------------------------------------------------------------------------------------
# Prescription rows / status
# --------------------------------------------------------------------------------------------

def _row_prescribed_qty(row) -> float:
    try:
        qty, _note = calculate_prescription_qty(row)
    except Exception:
        qty = 0
    return flt(qty)


def get_prescription_lines(encounter_doc) -> List[Dict]:
    lines = []
    for row in encounter_doc.get("drug_prescription") or []:
        item_code = resolve_item_code((row.drug_code or row.drug_name or "").strip(), row.drug_name)
        prescribed = _row_prescribed_qty(row)
        dispensed = flt(row.get("custom_dispensed_qty"))
        lines.append(
            {
                "row_id": row.name,
                "idx": row.idx,
                "item_code": item_code,
                "item_name": (frappe.db.get_value("Item", item_code, "item_name") if item_code else None)
                or row.drug_name
                or row.drug_code,
                "dosage": row.get("dosage"),
                "period": row.get("period"),
                "comment": row.get("comment"),
                "prescribed_qty": prescribed,
                "dispensed_qty": dispensed,
                "remaining_qty": max(0, prescribed - dispensed),
            }
        )
    return lines


def compute_status(lines: List[Dict]) -> Optional[str]:
    lines = [l for l in lines if l["prescribed_qty"] > 0]
    if not lines:
        return None
    if all(l["dispensed_qty"] <= 0 for l in lines):
        return PENDING
    if all(l["remaining_qty"] <= 0 for l in lines):
        return DISPENSED
    return PARTLY


def update_encounter_status(encounter_name: str):
    if not frappe.db.exists("Patient Encounter", encounter_name):
        return
    doc = frappe.get_doc("Patient Encounter", encounter_name)
    status = compute_status(get_prescription_lines(doc))
    frappe.db.set_value(
        "Patient Encounter", encounter_name, "custom_dispense_status", status, update_modified=False
    )


def refresh_status_on_encounter(doc, method=None):
    """Encounter submit / doctor edit after submit: keep the dispense status right."""
    if doc.meta.has_field("custom_dispense_status"):
        update_encounter_status(doc.name)


# --------------------------------------------------------------------------------------------
# Sales Invoice hooks (POS invoices created from a prescription)
# --------------------------------------------------------------------------------------------

def _rx_items(doc):
    return [i for i in (doc.get("items") or []) if i.get("custom_drug_prescription_row_id")]


def link_invoice_to_encounter(doc, method=None):
    """Sales Invoice before_validate: copy the encounter from the cart lines to the invoice."""
    items = _rx_items(doc)
    if not items or not doc.meta.has_field("custom_patient_encounter"):
        return
    if not doc.get("custom_patient_encounter"):
        doc.custom_patient_encounter = items[0].get("custom_patient_encounter")


def _apply_dispense(doc, sign: int):
    touched = set()
    for item in _rx_items(doc):
        row_id = item.custom_drug_prescription_row_id
        if not frappe.db.exists("Drug Prescription", row_id):
            continue
        qty = abs(flt(item.get("stock_qty") or item.qty))
        frappe.db.sql(
            """update `tabDrug Prescription`
            set custom_dispensed_qty = greatest(0, ifnull(custom_dispensed_qty, 0) + %s)
            where name = %s""",
            (sign * qty, row_id),
        )
        parent = frappe.db.get_value("Drug Prescription", row_id, "parent")
        if parent:
            touched.add(parent)
    for enc in touched:
        update_encounter_status(enc)


def on_submit_sales_invoice(doc, method=None):
    # a return gives medicine back, a normal sale takes it
    _apply_dispense(doc, -1 if cint(doc.get("is_return")) else 1)


def on_cancel_sales_invoice(doc, method=None):
    _apply_dispense(doc, 1 if cint(doc.get("is_return")) else -1)


# --------------------------------------------------------------------------------------------
# POS API
# --------------------------------------------------------------------------------------------

def _get_pharmacy_profile(pos_profile: str) -> Dict:
    prof = frappe.db.get_value(
        "POS Profile", pos_profile, ["name", "custom_branch", "custom_prescription_button"], as_dict=True
    )
    if not prof or not prof.custom_branch or not cint(prof.custom_prescription_button):
        frappe.throw(_("POS Profile {0} is not set up for prescriptions.").format(pos_profile))
    return prof


@frappe.whitelist()
def get_pos_prescription_settings(pos_profile: Optional[str] = None) -> Dict:
    """Tells the POS whether to show the purple button."""
    if not pos_profile:
        return {"enabled": 0}
    prof = frappe.db.get_value(
        "POS Profile", pos_profile, ["custom_branch", "custom_prescription_button"], as_dict=True
    ) or {}
    return {
        "enabled": 1 if (prof.get("custom_branch") and cint(prof.get("custom_prescription_button"))) else 0,
        "branch": prof.get("custom_branch"),
    }


@frappe.whitelist()
def get_prescriptions(
    pos_profile: str,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    search: Optional[str] = None,
    show_dispensed: int = 0,
) -> List[Dict]:
    prof = _get_pharmacy_profile(pos_profile)
    from_date = getdate(from_date or nowdate())
    to_date = getdate(to_date or nowdate())

    conditions = ["e.docstatus = 1", "ifnull(e.custom_branch, '') in (%(branch)s, '')", "e.encounter_date between %(from)s and %(to)s"]
    # only prescriptions created under this flow (status set on submit); older ones were sold the old way
    conditions.append("ifnull(e.custom_dispense_status, '') != ''")
    if not cint(show_dispensed):
        conditions.append("e.custom_dispense_status != 'Dispensed'")
    values = {"branch": prof.custom_branch, "from": from_date, "to": to_date}
    if search:
        conditions.append("(e.name like %(s)s or e.patient like %(s)s or e.patient_name like %(s)s)")
        values["s"] = f"%{search.strip()}%"

    return frappe.db.sql(
        f"""select e.name, e.patient, e.patient_name, e.practitioner_name, e.encounter_date,
            e.encounter_time, ifnull(e.custom_dispense_status, 'Pending') as dispense_status,
            ifnull(e.custom_branch, '') as branch,
            count(d.name) as medicines
        from `tabPatient Encounter` e
        join `tabDrug Prescription` d on d.parent = e.name and d.parenttype = 'Patient Encounter'
        where {' and '.join(conditions)}
        group by e.name
        order by e.encounter_date desc, e.encounter_time desc
        limit 300""",
        values,
        as_dict=True,
    )


@frappe.whitelist()
def get_prescription(pos_profile: str, encounter: str) -> Dict:
    prof = _get_pharmacy_profile(pos_profile)
    encounter = (encounter or "").strip()
    if not frappe.db.exists("Patient Encounter", encounter):
        frappe.throw(_("Prescription {0} not found.").format(encounter))

    doc = frappe.get_doc("Patient Encounter", encounter)
    if doc.docstatus != 1:
        frappe.throw(_("Prescription {0} is not submitted by the doctor yet.").format(encounter))
    if doc.get("custom_branch") and doc.custom_branch != prof.custom_branch:
        frappe.throw(
            _("Prescription {0} belongs to branch {1}, not {2}.").format(
                encounter, doc.custom_branch, prof.custom_branch
            )
        )

    if not doc.get("custom_dispense_status"):
        frappe.throw(_("Prescription {0} is from before the POS prescription system and was handled the old way.").format(encounter))

    lines = get_prescription_lines(doc)
    remaining = [l for l in lines if l["remaining_qty"] > 0 and l["item_code"]]
    missing = [l["item_name"] for l in lines if l["remaining_qty"] > 0 and not l["item_code"]]
    customer = get_customer_from_patient(doc.patient)

    return {
        "encounter": doc.name,
        "patient": doc.patient,
        "patient_name": doc.patient_name,
        "practitioner_name": doc.get("practitioner_name"),
        "encounter_date": doc.encounter_date,
        "customer": customer,
        "customer_name": frappe.db.get_value("Customer", customer, "customer_name") if customer else None,
        "status": compute_status(lines) or PENDING,
        "fully_dispensed": 1 if lines and not remaining and not missing else 0,
        "items": remaining,
        "missing_items": missing,
    }


@frappe.whitelist()
def get_inpatient_orders(pos_profile: str, **kwargs) -> List[Dict]:
    """Placeholder: nurse medication orders from inpatient Progress Notes (not built yet)."""
    _get_pharmacy_profile(pos_profile)
    return []


@frappe.whitelist()
def find_patients(pos_profile: str, search: str = "") -> List[Dict]:
    """Server-side patient search for pharmacy POS (name, mobile, patient ID / UID).
    Lets the pharmacist pick a patient's customer without loading all patients into POS."""
    _get_pharmacy_profile(pos_profile)
    q = (search or "").strip()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    start = f"{q}%"
    digits = "".join(ch for ch in q if ch.isdigit())
    mobile_cond = ""
    params = {"like": like, "start": start}
    if len(digits) >= 4:
        mobile_cond = " or p.mobile like %(mob)s or p.phone like %(mob)s"
        params["mob"] = f"%{digits}%"
    return frappe.db.sql(
        f"""select p.name, p.patient_name, p.mobile, p.uid, p.sex, p.dob, p.customer,
                c.customer_name
            from `tabPatient` p
            left join `tabCustomer` c on c.name = p.customer
            where p.status != 'Disabled'
              and (p.name like %(start)s or p.uid like %(start)s or p.patient_name like %(like)s{mobile_cond})
            order by (p.name = %(start)s or p.uid = %(start)s) desc, p.modified desc
            limit 20""",
        params,
        as_dict=True,
    )


@frappe.whitelist()
def get_current_pos_profile() -> Optional[str]:
    """POS profile of the user's open POS Awesome shift."""
    rows = frappe.get_all(
        "POS Opening Shift",
        filters={"user": frappe.session.user, "status": "Open", "docstatus": 1},
        fields=["pos_profile"],
        order_by="creation desc",
        limit=1,
    )
    return rows[0].pos_profile if rows else None


def pp_rx_barcode(value: str, height_mm: float = 10) -> str:
    """Jinja helper for print formats: Code 128 barcode <img> of the prescription (encounter) ID,
    readable by normal 1D barcode scanners. Usage: {{ pp_rx_barcode(doc.name) | safe }}"""
    import base64
    import io

    from barcode import Code128
    from barcode.writer import SVGWriter

    if not value:
        return ""
    buf = io.BytesIO()
    Code128(str(value), writer=SVGWriter()).write(
        buf,
        options={"module_height": height_mm, "module_width": 0.25, "quiet_zone": 2, "font_size": 8, "text_distance": 3},
    )
    data = base64.b64encode(buf.getvalue()).decode()
    return f'<img src="data:image/svg+xml;base64,{data}" alt="{frappe.utils.escape_html(value)}" style="height:{height_mm * 1.6:.0f}mm;width:auto">'
