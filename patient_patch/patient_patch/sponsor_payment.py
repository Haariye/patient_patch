"""Sponsor (bulk) payment: one Journal Entry that settles many patient invoices of a
sponsor (customer group), each line linked to its Sales Invoice so invoices become
Paid / Partly Paid. Optional sponsor discount goes to a write-off account.

Big entries (> BACKGROUND_ROWS invoices) are created / submitted in a background job
so the browser does not time out.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

BACKGROUND_ROWS = 300


def _check_perm():
    if not frappe.has_permission("Journal Entry", "create"):
        frappe.throw(_("Not permitted to create Journal Entries."), frappe.PermissionError)


@frappe.whitelist()
def get_sponsor_defaults(company):
    _check_perm()
    c = frappe.get_cached_doc("Company", company)
    return {
        "currency": c.default_currency,
        "write_off_account": c.write_off_account,
        "cost_center": c.cost_center or frappe.db.get_value(
            "Cost Center", {"company": company, "is_group": 0}, "name"
        ),
    }


@frappe.whitelist()
def get_sponsor_invoices(company, customer_group=None, customer=None, from_date=None, to_date=None, pos_profile=None):
    """Unpaid submitted Sales Invoices of a sponsor. outstanding_amount already has
    discounts, returns (credit notes) and earlier payments taken off."""
    _check_perm()
    if not customer_group and not customer:
        frappe.throw(_("Select a Customer Group or a Customer."))

    cond = ["si.docstatus = 1", "si.company = %(company)s", "si.outstanding_amount > 0", "si.is_return = 0"]
    params = {"company": company}
    if customer_group:
        lft, rgt = frappe.db.get_value("Customer Group", customer_group, ["lft", "rgt"])
        cond.append(
            "c.customer_group in (select name from `tabCustomer Group` where lft >= %(lft)s and rgt <= %(rgt)s)"
        )
        params.update(lft=lft, rgt=rgt)
    if customer:
        cond.append("si.customer = %(customer)s")
        params["customer"] = customer
    if from_date:
        cond.append("si.posting_date >= %(from_date)s")
        params["from_date"] = getdate(from_date)
    if to_date:
        cond.append("si.posting_date <= %(to_date)s")
        params["to_date"] = getdate(to_date)
    if pos_profile:
        cond.append("si.pos_profile = %(pos_profile)s")
        params["pos_profile"] = pos_profile

    company_currency = frappe.get_cached_value("Company", company, "default_currency")
    rows = frappe.db.sql(
        f"""select si.name, si.posting_date, si.customer, si.customer_name, si.patient, si.patient_name,
                si.debit_to, si.grand_total, si.outstanding_amount, si.pos_profile,
                coalesce(si.party_account_currency, si.currency) as currency
            from `tabSales Invoice` si
            join `tabCustomer` c on c.name = si.customer
            where {' and '.join(cond)}
            order by si.posting_date asc, si.name asc""",
        params,
        as_dict=True,
    )
    other = [r for r in rows if r.currency != company_currency]
    rows = [r for r in rows if r.currency == company_currency]
    return {"invoices": rows, "skipped_other_currency": len(other)}


def _build_accounts(company, invoices, values):
    """Return JE account rows. invoices: [{name, settle}] (settle = amount cleared on the invoice)."""
    disc_pct = flt(values.get("discount_percent"))
    cost_center = values.get("cost_center")
    precision = 2
    names = [i["name"] for i in invoices]
    meta = {
        r.name: r
        for r in frappe.get_all(
            "Sales Invoice",
            filters={"name": ["in", names], "docstatus": 1, "company": company},
            fields=["name", "customer", "debit_to", "outstanding_amount"],
            limit_page_length=0,
        )
    }
    accounts, cash_total, disc_total = [], 0.0, 0.0
    for inv in invoices:
        m = meta.get(inv["name"])
        if not m:
            frappe.throw(_("Sales Invoice {0} is not a submitted invoice of {1}.").format(inv["name"], company))
        settle = flt(inv["settle"], precision)
        if settle <= 0:
            continue
        if settle - flt(m.outstanding_amount, precision) > 0.005:
            frappe.throw(
                _("Sales Invoice {0}: amount {1} is more than its outstanding {2}. Reload the invoices.").format(
                    m.name, settle, m.outstanding_amount
                )
            )
        disc = flt(settle * disc_pct / 100, precision)
        cash_total += settle - disc
        disc_total += disc
        accounts.append(
            {
                "account": m.debit_to,
                "party_type": "Customer",
                "party": m.customer,
                "credit_in_account_currency": settle,
                "reference_type": "Sales Invoice",
                "reference_name": m.name,
                "cost_center": cost_center,
            }
        )
    if not accounts:
        frappe.throw(_("Nothing to pay."))

    cash_total, disc_total = flt(cash_total, precision), flt(disc_total, precision)
    accounts.append(
        {
            "account": values["payment_account"],
            "debit_in_account_currency": cash_total,
            "cost_center": cost_center,
        }
    )
    if disc_total > 0:
        if not values.get("write_off_account"):
            frappe.throw(_("Select the Discount (Write Off) Account."))
        accounts.append(
            {
                "account": values["write_off_account"],
                "debit_in_account_currency": disc_total,
                "cost_center": cost_center,
            }
        )
    return accounts, cash_total, disc_total


def _make_je(company, invoices, values, submit=False):
    accounts, cash_total, disc_total = _build_accounts(company, invoices, values)
    acc_type = frappe.get_cached_value("Account", values["payment_account"], "account_type")
    je = frappe.new_doc("Journal Entry")
    je.company = company
    je.voucher_type = "Bank Entry" if acc_type == "Bank" else "Cash Entry"
    je.posting_date = values.get("posting_date") or nowdate()
    je.cheque_no = values.get("reference_no") or None
    je.cheque_date = values.get("reference_date") or (je.posting_date if values.get("reference_no") else None)
    if je.voucher_type == "Bank Entry" and not je.cheque_no:
        frappe.throw(_("Reference Number is required for a Bank payment."))
    sponsor = values.get("customer_group") or values.get("customer")
    je.user_remark = values.get("remark") or _("Sponsor payment: {0} ({1} invoices{2})").format(
        sponsor, len(accounts) - (2 if disc_total else 1), _(", discount {0}%").format(values.get("discount_percent")) if disc_total else ""
    )
    for a in accounts:
        je.append("accounts", a)
    je.flags.ignore_permissions = False
    je.insert()
    if submit:
        je.submit()
    return je


@frappe.whitelist()
def create_sponsor_journal_entry(company, invoices, values):
    """invoices: JSON [{name, settle}]; values: JSON dialog values.
    Small: created now (draft). Big: created in the background, user notified."""
    _check_perm()
    invoices = json.loads(invoices) if isinstance(invoices, str) else invoices
    values = json.loads(values) if isinstance(values, str) else values
    values = frappe._dict(values)
    if not values.get("payment_account"):
        frappe.throw(_("Select the Payment Account."))

    if len(invoices) <= BACKGROUND_ROWS:
        je = _make_je(company, invoices, values, submit=bool(cint(values.get("submit_now"))))
        return {"name": je.name, "queued": 0}

    frappe.enqueue(
        "patient_patch.patient_patch.sponsor_payment._background_create",
        queue="long",
        timeout=3600,
        company=company,
        invoices=invoices,
        values=values,
        submit=cint(values.get("submit_now")),
        user=frappe.session.user,
    )
    return {"name": None, "queued": 1, "count": len(invoices)}


def _background_create(company, invoices, values, submit, user):
    frappe.set_user(user)
    try:
        je = _make_je(company, invoices, frappe._dict(values), submit=bool(submit))
        frappe.db.commit()
        msg = _("Sponsor payment {0} {1} ({2} invoices).").format(
            je.name, _("submitted") if submit else _("created as draft"), len(invoices)
        )
        indicator = "green"
    except Exception:
        frappe.db.rollback()
        frappe.log_error(title="Sponsor payment failed")
        msg, indicator = _("Sponsor payment failed. See Error Log."), "red"
    frappe.publish_realtime(
        "msgprint", {"message": msg, "indicator": indicator, "title": _("Sponsor Payment")}, user=user
    )


@frappe.whitelist()
def submit_in_background(journal_entry):
    """Submit a large draft Journal Entry in the background (avoids browser time-out)."""
    je = frappe.get_doc("Journal Entry", journal_entry)
    je.check_permission("submit")
    if je.docstatus != 0:
        frappe.throw(_("Journal Entry is not a draft."))
    frappe.enqueue(
        "patient_patch.patient_patch.sponsor_payment._background_submit",
        queue="long",
        timeout=3600,
        journal_entry=journal_entry,
        user=frappe.session.user,
    )
    return 1


def _background_submit(journal_entry, user):
    frappe.set_user(user)
    try:
        je = frappe.get_doc("Journal Entry", journal_entry)
        je.submit()
        frappe.db.commit()
        msg, indicator = _("Journal Entry {0} submitted.").format(journal_entry), "green"
    except Exception:
        frappe.db.rollback()
        frappe.log_error(title=f"Background submit failed: {journal_entry}")
        msg, indicator = _("Journal Entry {0} could not be submitted. See Error Log.").format(journal_entry), "red"
    frappe.publish_realtime(
        "msgprint", {"message": msg, "indicator": indicator, "title": _("Sponsor Payment")}, user=user
    )
