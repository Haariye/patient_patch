"""Correct a patient's name / date of birth / gender on the patient and on all
of their past records (appointments, encounters, lab tests, invoices, ...),
plus the linked Customer, Contact and Address.

Records stay linked by Patient ID; only the copied display fields change.
Every run is logged in "Patient Record Correction" and shown on the Patient form.
Allowed: Administrator and users listed in Healthcare Settings >
Patient Record Correctors.
"""

import json
import re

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


def _check_allowed():
    if not can_correct():
        frappe.throw(_("You are not allowed to correct patient records."), frappe.PermissionError)


def _age_str(dob, on_date):
    age = relativedelta(getdate(on_date), getdate(dob))
    if age.years < 0:
        return None
    return f'{age.years} {_("Year(s)")} {age.months} {_("Month(s)")} {age.days} {_("Day(s)")}'


def _patient_links():
    """(meta, link fieldname) pairs pointing to Patient, real tables only."""
    rows = frappe.db.sql(
        """select parent, fieldname from `tabDocField` where fieldtype='Link' and options='Patient'
        union select dt, fieldname from `tabCustom Field` where fieldtype='Link' and options='Patient'"""
    )
    out = []
    for dt, field in rows:
        if dt in ("Patient", "Patient Record Correction"):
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


def _previous_names(patient, current):
    names = set(
        frappe.get_all("Patient Record Correction", filters={"patient": patient}, pluck="old_name")
    )
    for content in frappe.get_all(
        "Comment",
        filters={
            "reference_doctype": "Patient",
            "reference_name": patient,
            "content": ["like", "Patient records corrected by%"],
        },
        pluck="content",
    ):
        m = re.search(r"Name: (.+?) → ", content or "")
        if m:
            names.add(m.group(1).strip())
    return [n for n in names if n and n != current]


def _replace_title(dt, where_sql, params, old_names, new_name):
    """Replace old patient names inside the document title."""
    if not old_names or not frappe.get_meta(dt).has_field("title"):
        return
    for old in old_names:
        frappe.db.sql(
            f"update `tab{dt}` set title=replace(title, %s, %s) where {where_sql} and title like %s",
            (old, new_name, *params, f"%{old}%"),
        )


def _rename_customer_id(pdoc, customer, old_names, new_name, add):
    """Rename the customer ID too when it is just the patient's old name."""
    lowered = {n.strip().lower() for n in old_names}
    if customer.strip().lower() not in lowered or not new_name:
        return customer
    if frappe.db.exists("Customer", new_name):
        return customer  # name already taken by another customer: keep ID
    from frappe.model.rename_doc import rename_doc

    rename_doc(
        doctype="Customer", old=customer, new=new_name,
        ignore_permissions=True, show_alert=False, rebuild_search=False,
    )
    pdoc.customer = new_name
    add("Customer ID renamed", 1)
    return new_name


def _count(dt, field, value, extra=""):
    return frappe.db.sql(f"select count(*) from `tab{dt}` where `{field}`=%s{extra}", value)[0][0]


def _propagate(pdoc, do_name, do_dob, do_sex, old_names=None):
    """Copy the patient's current name/dob/sex to all linked records. Returns {doctype: count}."""
    patient = pdoc.name
    new_name, new_dob, new_sex = pdoc.patient_name, pdoc.dob, pdoc.sex
    old_names = [n for n in (old_names or []) if n and n != new_name]
    old_name = old_names[0] if old_names else None
    counts = {}

    def add(label, n):
        if n:
            counts[label] = counts.get(label, 0) + n

    # 1. every record linked to the patient
    for meta, link in _patient_links():
        name_f, dob_f, sex_f, age_f = _fields_for(meta, link)
        sets, vals = [], []
        if do_name:
            for f in name_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_name)
        if do_dob:
            for f in dob_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_dob)
        if do_sex and new_sex:
            for f in sex_f:
                sets.append(f"`{f}`=%s")
                vals.append(new_sex)
        touched = False
        if do_name and old_names and meta.has_field("title"):
            _replace_title(meta.name, f"`{link}`=%s", (patient,), old_names, new_name)
            touched = True
        if sets:
            frappe.db.sql(
                f"update `tab{meta.name}` set {', '.join(sets)} where `{link}`=%s",
                tuple(vals) + (patient,),
            )
            touched = True

        if do_dob and new_dob and age_f:
            date_f = next((f for f in DATE_FIELDS if meta.has_field(f)), None)
            cols = "name, creation" + (f", `{date_f}` as d" if date_f else "")
            for row in frappe.db.sql(
                f"select {cols} from `tab{meta.name}` where `{link}`=%s", patient, as_dict=True
            ):
                age = _age_str(new_dob, row.get("d") or row.creation)
                if age:
                    for f in age_f:
                        frappe.db.sql(f"update `tab{meta.name}` set `{f}`=%s where name=%s", (age, row.name))
            touched = True

        if touched:
            add(meta.name, _count(meta.name, link, patient))

    if not do_name:
        return counts

    # 2. linked customer (only if it belongs to this patient alone)
    customer = pdoc.customer
    own_customer = bool(customer) and not frappe.db.exists(
        "Patient", {"customer": customer, "name": ["!=", patient]}
    )
    if own_customer:
        customer = _rename_customer_id(pdoc, customer, old_names, new_name, add)
        frappe.db.set_value("Customer", customer, "customer_name", new_name, update_modified=False)
        add("Customer", 1)
        frappe.db.sql("update `tabSales Invoice` set customer_name=%s where customer=%s", (new_name, customer))
        _replace_title("Sales Invoice", "customer=%s", (customer,), old_names, new_name)
        add("Sales Invoice (customer)", _count("Sales Invoice", "customer", customer))
        frappe.db.sql(
            "update `tabPayment Entry` set party_name=%s where party_type='Customer' and party=%s",
            (new_name, customer),
        )
        _replace_title("Payment Entry", "party_type='Customer' and party=%s", (customer,), old_names, new_name)
        add("Payment Entry", _count("Payment Entry", "party", customer, " and party_type='Customer'"))
        for dt, cust_f in (
            ("Sales Order", "customer"),
            ("Delivery Note", "customer"),
            ("POS Invoice", "customer"),
            ("Quotation", "party_name"),
        ):
            if not frappe.db.table_exists(dt):
                continue
            meta = frappe.get_meta(dt)
            if not (meta.has_field("customer_name") and meta.has_field(cust_f)):
                continue
            extra = " and quotation_to='Customer'" if dt == "Quotation" else ""
            frappe.db.sql(
                f"update `tab{dt}` set customer_name=%s where `{cust_f}`=%s{extra}", (new_name, customer)
            )
            _replace_title(dt, f"`{cust_f}`=%s{extra}", (customer,), old_names, new_name)
            add(dt, _count(dt, cust_f, customer, extra))

    # 3. contacts and addresses linked to the patient (or its own customer)
    link_names = [("Patient", patient)] + ([("Customer", customer)] if own_customer else [])
    cond = " or ".join(["(link_doctype=%s and link_name=%s)"] * len(link_names))
    params = tuple(v for pair in link_names for v in pair)

    contacts = frappe.db.sql_list(
        f"select distinct parent from `tabDynamic Link` where parenttype='Contact' and ({cond})", params
    )
    parts = [pdoc.first_name, pdoc.middle_name, pdoc.last_name]
    for c in contacts:
        frappe.db.set_value(
            "Contact",
            c,
            {
                "first_name": pdoc.first_name,
                "middle_name": pdoc.middle_name,
                "last_name": pdoc.last_name,
                "full_name": " ".join([p for p in parts if p]),
            },
            update_modified=False,
        )
        add("Contact", 1)
    if contacts:
        ph = ", ".join(["%s"] * len(contacts))
        frappe.db.sql(
            f"update `tabSales Invoice` set contact_display=%s where contact_person in ({ph})",
            (new_name, *contacts),
        )

    addresses = frappe.db.sql_list(
        f"select distinct parent from `tabDynamic Link` where parenttype='Address' and ({cond})", params
    )
    for a in addresses:
        title = frappe.db.get_value("Address", a, "address_title")
        if not title or (old_name and title.strip().lower() == old_name.strip().lower()):
            frappe.db.set_value("Address", a, "address_title", new_name, update_modified=False)
            add("Address", 1)

    frappe.db.sql(
        f"update `tabDynamic Link` set link_title=%s where ({cond})", (new_name, *params)
    )
    return counts


def _log(pdoc, action, old, counts):
    log = frappe.get_doc(
        {
            "doctype": "Patient Record Correction",
            "patient": pdoc.name,
            "patient_name": pdoc.patient_name,
            "action": action,
            "corrected_by": frappe.session.user,
            "records_updated": sum(counts.values()),
            "old_name": old.get("name"),
            "new_name": pdoc.patient_name,
            "old_dob": old.get("dob"),
            "new_dob": pdoc.dob,
            "old_sex": old.get("sex"),
            "new_sex": pdoc.sex,
            "details": json.dumps(counts, ensure_ascii=False),
        }
    )
    log.insert(ignore_permissions=True)
    return log


@frappe.whitelist()
def correct_patient_records(patient, first_name, middle_name=None, last_name=None, dob=None, sex=None):
    _check_allowed()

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

    name_changed = (old["name"] or "") != (pdoc.patient_name or "")
    dob_changed = (getdate(old["dob"]) if old["dob"] else None) != (getdate(pdoc.dob) if pdoc.dob else None)
    sex_changed = (old["sex"] or "") != (pdoc.sex or "")

    changes = []
    if name_changed:
        changes.append(f"Name: {old['name']} → {pdoc.patient_name}")
    if dob_changed:
        changes.append(f"DOB: {old['dob'] or '-'} → {pdoc.dob or '-'}")
    if sex_changed:
        changes.append(f"Gender: {old['sex'] or '-'} → {pdoc.sex or '-'}")
    if not changes:
        return {"changes": [], "counts": {}, "total": 0}

    counts = _propagate(
        pdoc, name_changed, dob_changed, sex_changed,
        old_names=[old["name"]] + _previous_names(patient, pdoc.patient_name),
    )
    _log(pdoc, "Correction", old, counts)
    frappe.db.commit()
    return {"changes": changes, "counts": counts, "total": sum(counts.values())}


@frappe.whitelist()
def update_again(patient):
    """Re-apply the patient's current name/DOB/gender to every linked record."""
    _check_allowed()
    pdoc = frappe.get_doc("Patient", patient)
    counts = _propagate(
        pdoc, True, bool(pdoc.dob), bool(pdoc.sex),
        old_names=_previous_names(patient, pdoc.patient_name),
    )
    cur = {"name": pdoc.patient_name, "dob": pdoc.dob, "sex": pdoc.sex}
    _log(pdoc, "Update Again", cur, counts)
    frappe.db.commit()
    return {"counts": counts, "total": sum(counts.values())}


@frappe.whitelist()
def get_corrections(patient):
    if not frappe.has_permission("Patient", "read", patient):
        return {"rows": [], "can_correct": False}
    rows = frappe.get_all(
        "Patient Record Correction",
        filters={"patient": patient},
        fields=[
            "name", "creation", "action", "corrected_by", "records_updated",
            "old_name", "new_name", "old_dob", "new_dob", "old_sex", "new_sex",
        ],
        order_by="creation desc",
        limit=50,
    )
    # corrections made before the log existed were saved only as comments
    for c in frappe.get_all(
        "Comment",
        filters={
            "reference_doctype": "Patient",
            "reference_name": patient,
            "comment_type": "Info",
            "content": ["like", "Patient records corrected by%"],
            "creation": ["<", rows[-1].creation] if rows else ["is", "set"],
        },
        fields=["creation", "owner", "content"],
        order_by="creation desc",
    ):
        rows.append(
            frappe._dict(
                action="Correction", creation=c.creation, corrected_by=c.owner,
                records_updated=None, note=c.content,
            )
        )
    return {"rows": rows, "can_correct": can_correct()}
