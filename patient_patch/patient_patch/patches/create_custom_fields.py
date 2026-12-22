import frappe


FIELD_CONFIGS = [
    # Sales Invoice
    {
        "dt": "Sales Invoice",
        "fieldname": "custom_patient_encounter",
        "fieldtype": "Link",
        "label": "Patient Encounter",
        "options": "Patient Encounter",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice",
        "fieldname": "custom_is_prescription_invoice",
        "fieldtype": "Check",
        "label": "Prescription Invoice",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice",
        "fieldname": "custom_prescription_invoice_type",
        "fieldtype": "Select",
        "label": "Prescription Invoice Type",
        "options": "Original\nReplacement",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice",
        "fieldname": "custom_previous_prescription_invoice",
        "fieldtype": "Link",
        "label": "Previous Prescription Invoice",
        "options": "Sales Invoice",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice",
        "fieldname": "custom_prescription_sync_hash",
        "fieldtype": "Data",
        "label": "Prescription Sync Hash",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Sales Invoice Item
    {
        "dt": "Sales Invoice Item",
        "fieldname": "custom_drug_prescription_row_id",
        "fieldtype": "Data",
        "label": "Drug Prescription Row ID",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice Item",
        "fieldname": "custom_medication_request",
        "fieldtype": "Link",
        "label": "Medication Request",
        "options": "Medication Request",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Sales Invoice Item",
        "fieldname": "custom_patient_encounter",
        "fieldtype": "Link",
        "label": "Patient Encounter",
        "options": "Patient Encounter",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Patient Encounter
    {
        "dt": "Patient Encounter",
        "fieldname": "custom_latest_pharmacy_invoice",
        "fieldtype": "Link",
        "label": "Latest Pharmacy Invoice",
        "options": "Sales Invoice",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Patient Encounter",
        "fieldname": "custom_last_prescription_sync_hash",
        "fieldtype": "Data",
        "label": "Last Prescription Sync Hash",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Patient Encounter",
        "fieldname": "custom_prescription_invoice_status",
        "fieldtype": "Data",
        "label": "Prescription Invoice Status",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Drug Prescription
    {
        "dt": "Drug Prescription",
        "fieldname": "custom_is_billed",
        "fieldtype": "Check",
        "label": "Is Billed",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Drug Prescription",
        "fieldname": "custom_billed_sales_invoice",
        "fieldtype": "Link",
        "label": "Billed Sales Invoice",
        "options": "Sales Invoice",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Drug Prescription",
        "fieldname": "custom_billed_sales_invoice_item",
        "fieldtype": "Data",
        "label": "Billed Sales Invoice Item",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Patient
    {
        "dt": "Patient",
        "fieldname": "custom_patient_age",
        "fieldtype": "Data",
        "label": "Patient Age",
        "read_only": 0,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Patient Appointment
    {
        "dt": "Patient Appointment",
        "fieldname": "custom_jawaab_queue",
        "fieldtype": "Data",
        "label": "Jawaab Queue",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },
    {
        "dt": "Patient Appointment",
        "fieldname": "custom_position_in_queue",
        "fieldtype": "Data",
        "label": "Position In Queue",
        "read_only": 1,
        "hidden": 0,
        "allow_on_submit": 1,
    },

    # Healthcare Settings
    {
        "dt": "Healthcare Settings",
        "fieldname": "custom_openai_api_key",
        "fieldtype": "Password",
        "label": "OpenAI API Key",
        "read_only": 0,
        "hidden": 0,
        "allow_on_submit": 0,
    },

    # POS prescriptions (pharmacy POS profiles + dispensing)
    {
        "dt": "POS Profile",
        "fieldname": "custom_branch",
        "fieldtype": "Link",
        "label": "Branch",
        "options": "POS Profile",
        "insert_after": "company",
        "ignore_user_permissions": 1,
        "description": "Pharmacy only: the reception POS Profile (branch) whose prescriptions this pharmacy serves. Leave empty for non-pharmacy profiles.",
    },
    {
        "dt": "POS Profile",
        "fieldname": "custom_prescription_button",
        "fieldtype": "Check",
        "label": "Prescription Button",
        "insert_after": "custom_branch",
        "depends_on": "eval:doc.custom_branch",
        "description": "Show the purple Prescription button in POS Awesome.",
    },
    {
        "dt": "Patient Encounter",
        "fieldname": "custom_branch",
        "fieldtype": "Link",
        "label": "Branch",
        "options": "POS Profile",
        "read_only": 1,
        "allow_on_submit": 1,
        "in_standard_filter": 1,
        "ignore_user_permissions": 1,
        "insert_after": "company",
    },
    {
        "dt": "Patient Encounter",
        "fieldname": "custom_dispense_status",
        "fieldtype": "Select",
        "label": "Dispense Status",
        "options": "\nPending\nPartly Dispensed\nDispensed",
        "read_only": 1,
        "allow_on_submit": 1,
        "in_standard_filter": 1,
        "insert_after": "custom_branch",
    },
    {
        "dt": "Drug Prescription",
        "fieldname": "custom_dispensed_qty",
        "fieldtype": "Float",
        "label": "Dispensed Qty",
        "read_only": 1,
        "allow_on_submit": 1,
        "in_list_view": 0,
    },
    {
        "dt": "Healthcare Settings",
        "fieldname": "custom_disable_prescription_draft_invoice",
        "fieldtype": "Check",
        "label": "Stop Auto Draft Prescription Invoices",
        "description": "Turn on when pharmacies use the POS Prescription button instead of draft invoices.",
    },
    {
        "dt": "Healthcare Settings",
        "fieldname": "custom_patient_record_correctors",
        "fieldtype": "Table MultiSelect",
        "label": "Patient Record Correctors",
        "options": "Patient Record Corrector",
        "insert_after": "custom_disable_prescription_draft_invoice",
        "description": "Users allowed to correct a patient's name, date of birth and gender on the patient and all their past records.",
    },
    {
        "dt": "Healthcare Settings",
        "fieldname": "custom_lab_test_entry_mode",
        "fieldtype": "Select",
        "label": "Lab Test Entry on Encounter",
        "options": "Child Table\nCheckbox",
        "default": "Child Table",
        "insert_after": "custom_patient_record_correctors",
        "description": "Child Table: standard lab table. Checkbox: doctors tick lab tests grouped by department (same lab rows are created behind).",
    },
]


def _upsert_custom_field(cfg):
    cf_name = f"{cfg['dt']}-{cfg['fieldname']}"
    existing = frappe.db.exists("Custom Field", cf_name)

    if existing:
        doc = frappe.get_doc("Custom Field", cf_name)

        old_fieldtype = doc.fieldtype
        new_fieldtype = cfg.get("fieldtype")

        update_cfg = cfg.copy()
        if old_fieldtype != new_fieldtype:
            update_cfg["fieldtype"] = old_fieldtype

        for key, value in update_cfg.items():
            setattr(doc, key, value)

        doc.save(ignore_permissions=True)
    else:
        doc = frappe.get_doc({
            "doctype": "Custom Field",
            **cfg
        })
        doc.insert(ignore_permissions=True)


def execute():
    for cfg in FIELD_CONFIGS:
        _upsert_custom_field(cfg)

    # Lab / imaging / procedure sync stores the doctor's comment on Service Request.
    # Some healthcare versions have no such field: add it where missing.
    if frappe.db.exists("DocType", "Service Request") and not frappe.get_meta("Service Request").has_field("comment"):
        _upsert_custom_field({
            "dt": "Service Request",
            "fieldname": "comment",
            "fieldtype": "Small Text",
            "label": "Comment",
            "allow_on_submit": 1,
            "read_only": 0,
        })

    # doctor can add / remove lab tests on a submitted encounter (not once invoiced:
    # service_request_sync.block_invoiced_lab_removal)
    if frappe.db.exists("DocType", "Patient Encounter") and frappe.get_meta("Patient Encounter").has_field("lab_test_prescription"):
        from frappe.custom.doctype.property_setter.property_setter import make_property_setter as _mps
        _mps(
            "Patient Encounter", "lab_test_prescription", "allow_on_submit", 1, "Check",
            validate_fields_for_doctype=False,
        )

    # doctor can edit a lab test comment on a submitted encounter (synced to SR / Lab Test)
    if frappe.db.exists("DocType", "Lab Prescription") and frappe.get_meta("Lab Prescription").has_field("lab_test_comment"):
        from frappe.custom.doctype.property_setter.property_setter import make_property_setter as _mps
        _mps(
            "Lab Prescription", "lab_test_comment", "allow_on_submit", 1, "Check",
            validate_fields_for_doctype=False,
        )

    # doctor can add / remove procedures on a submitted encounter (like lab tests)
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter
    if frappe.db.exists("DocType", "Patient Encounter") and frappe.get_meta("Patient Encounter").has_field("procedure_prescription"):
        make_property_setter(
            "Patient Encounter", "procedure_prescription", "allow_on_submit", 1, "Check",
            validate_fields_for_doctype=False,
        )

    frappe.db.commit()