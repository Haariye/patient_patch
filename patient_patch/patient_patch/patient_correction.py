"""Correct a patient's name / date of birth / gender on the patient and on all
of their past records (appointments, encounters, lab tests, invoices, ...).

Records stay linked by Patient ID; only the copied display fields change.
Allowed: Administrator and users listed in Healthcare Settings >
Patient Record Correctors.
"""

import frappe
from dateutil.relativedelta import relativedelta
from frappe import _
from frappe.utils import getdate

DATE_FIELDS = (
    "encounter_date",
    "appointment_date",
    "posting_date",
    "start_date",
    "result_date",
    "date",
    "transaction_date",
)


def _allowed_users():
    if not frappe.db.exists("DocType", "Patient Record Corrector"):
        return []
    return frappe.get_all(
        "Patient Record Corrector",
        filters={"parent": "Healthcare Settings", "parentfield": "custom_patient_record_correctors"},
        pluck="user",
    )


@frappe.whitelist()
def can_correct():
    return frappe.session.user == "Administrator" or frappe.session.user in _allowed_users()


def _age_str(dob, on_date):
    age = relativedelta(getdate(on_date), getdate(dob))
    if age.years < 0:
        return None
    return f'{age.years} {_("Year(s)")} {age.months} {_("Month(s)")} {age.days} {_("Day(s)")}'


def _patient_links():
    """(doctype, link fieldname) pairs pointing to Patient, real tables only."""
    rows = frappe.db.sql(
        """select parent, fieldname from `tabDocField` where fieldtype='Link' and options='Patient'
        union select dt, fieldname from `tabCustom Field` where fieldtype='Link' and options='Patient'"""
    )
    out = []
    for dt, field in rows:
        if dt == "Patient":
            continue
        try:
            meta = frappe.get_meta(dt)
        except Exception:
            continue
        if meta.issingle or getattr(meta, "is_virtual", 0) or not frappe.db.table_exists(dt):
            continue
        out.append((meta, field))
    return out


def _fields_for(meta, link):
    name_f, dob_f, sex_f, age_f = [], [], [], []
    for d in meta.fields:
        if d.fieldtype in ("Section Break", "Column Break", "Tab Break", "Table", "Table MultiSelect"):
            continue
        fetch = (d.fetch_from or "").strip()
        if fetch == f"{link}.patient_name" or d.fieldname == "patient_name":
            name_f.append(d.fieldname)
        elif fetch == f"{link}.dob" or d.fieldname in ("patient_birth_date",):
            dob_f.append(d.fieldname)
        elif fetch == f"{link}.sex" or d.fieldname in ("patient_sex", "patient_gender"):
            sex_f.append(d.fieldname)
        elif d.fieldname == "patient_age" and d.fieldtype in ("Data", "Small Text"):
            age_f.append(d.fieldname)
    return name_f, dob_f, sex_f, age_f


@frappe.whitelist()
def correct_patient_records(patient, first_name, middle_name=None, last_name=None, dob=None, sex=None):
    if not can_correct():
        frappe.throw(_("You are not allowed to correct patient records."), frappe.PermissionError)

    first_name = (first_name or "").strip()
    if not first_name:
        frappe.throw(_("First Name is required."))

    pdoc = frappe.get_doc("Patient", patient)
    old = {"name": pdoc.patient_name, "dob": pdoc.dob, "sex": pdoc.sex}

    pdoc.first_name = first_name
    pdoc.middle_name = (middle_name or "").strip() or None
    pdoc.last_name = (last_name or "").strip() or None
    pdoc.dob = getdate(dob) if dob else None
    if sex:
        pdoc.sex = sex
    pdoc.flags.ignore_permissions = True
    pdoc.flags.ignore_mandatory = True
    pdoc.save()

    new_name, new_dob, new_sex = pdoc.patient_name, pdoc.dob, pdoc.sex
    name_changed = (old["name"] or "") != (new_name or "")
    dob_changed = getdate(old["dob"]) != getdate(new_dob) if (old["dob"] or new_dob) else False
    sex_changed = (old["sex"] or "") != (new_sex or "")

    counts = {}
    for meta, link in _patient_links():
        name_f, dob_f, sex_f, age_f = _fields_for(meta, link)
        sets, vals = [], []
        if name_changed:
            for f in name_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_name)
        if dob_changed:
            for f in dob_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_dob)
        if sex_changed:
            for f in sex_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_sex)

        n = 0
        if sets:
            frappe.db.sql(
                f"update `tab{meta.name}` set {', '.join(sets)} where `{link}`=%s",
                tuple(vals) + (patient,),
            )
            n = frappe.db.sql(f"select count(*) from `tab{meta.name}` where `{link}`=%s", patient)[0][0]

        if dob_changed and new_dob and age_f:
            date_f = next((f for f in DATE_FIELDS if meta.has_field(f)), None)
            cols = "name, creation" + (f", `{date_f}`" if date_f else "")
            for row in frappe.db.sql(
                f"select {cols} from `tab{meta.name}` where `{link}`=%s", patient, as_dict=True
            ):
                age = _age_str(new_dob, row.get(date_f) or row.creation)
                if age:
                    for f in age_f:
                        frappe.db.sql(
                            f"update `tab{meta.name}` set `{f}`=%s where name=%s", (age, row.name)
                        )
            n = n or frappe.db.sql(f"select count(*) from `tab{meta.name}` where `{link}`=%s", patient)[0][0]

        if n:
            counts[meta.name] = counts.get(meta.name, 0) + n

    # linked customer name on invoices / payments (only if this customer belongs to this patient alone)
    if name_changed and pdoc.customer and not frappe.db.exists(
        "Patient", {"customer": pdoc.customer, "name": ["!=", patient]}
    ):
        frappe.db.set_value("Customer", pdoc.customer, "customer_name", new_name, update_modified=False)
        for dt, cust_f, name_fld, extra in (
            ("Sales Invoice", "customer", "customer_name", ""),
            ("Payment Entry", "party", "party_name", " and party_type='Customer'"),
        ):
            frappe.db.sql(
                f"update `tab{dt}` set `{name_fld}`=%s where `{cust_f}`=%s{extra}",
                (new_name, pdoc.customer),
            )

    changes = []
    if name_changed:
        changes.append(f"Name: {old['name']} → {new_name}")
    if dob_changed:
        changes.append(f"DOB: {old['dob'] or '-'} → {new_dob or '-'}")
    if sex_changed:
        changes.append(f"Gender: {old['sex'] or '-'} → {new_sex or '-'}")
    total = sum(counts.values())
    if changes:
        pdoc.add_comment(
            "Info",
            _("Patient records corrected by {0}. {1}. Records updated: {2}").format(
                frappe.session.user, "; ".join(changes), total
            ),
        )
    frappe.db.commit()
    return {"changes": changes, "counts": counts, "total": total}
