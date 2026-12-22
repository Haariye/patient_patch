app_name = "patient_patch"
app_title = "Patient Patch"
app_publisher = "Dagaar"
app_description = "Patient Patch"
app_email = "info.dagaar@gmail.com"
app_license = "mit"

app_include_js = [
    "/assets/patient_patch/js/patient_quickentry_patch.js",
    "pos_prescription.bundle.js",
]

jinja = {
    "methods": ["patient_patch.patient_patch.pos_prescription.pp_rx_barcode"],
}

doctype_js = {
    "Patient Appointment": ["public/js/patient_appointment_ui.js", "public/js/visit_detail.js"],
    "Patient Encounter": ["public/js/patient_encounter_ui.js", "public/js/lab_checkbox_grid.js"],
    "Patient": "public/js/patient_correction.js",
    "Journal Entry": "public/js/sponsor_payment.js",
}

doc_events = {
    "Patient Encounter": {
        "validate": "patient_patch.patient_patch.pos_prescription.set_encounter_branch",
        "before_update_after_submit": "patient_patch.patient_patch.service_request_sync.block_invoiced_lab_removal",
        "on_submit": [
            "patient_patch.patient_patch.prescription_invoice.on_submit_patient_encounter",
            "patient_patch.patient_patch.pos_prescription.refresh_status_on_encounter",
        ],
        "on_update_after_submit": [
            "patient_patch.patient_patch.prescription_invoice.on_update_after_submit_patient_encounter",
            "patient_patch.patient_patch.service_request_sync.sync_encounter_service_requests",
            "patient_patch.patient_patch.pos_prescription.refresh_status_on_encounter",
        ],
        "on_cancel": "patient_patch.patient_patch.prescription_invoice.on_cancel_patient_encounter",
    },
    "Lab Test": {
        "before_insert": "patient_patch.patient_patch.lab_test_comment.before_insert_lab_test",
    },
    "Sales Invoice": {
        "before_validate": [
            "patient_patch.patient_patch.prescription_invoice.before_validate_sales_invoice",
            "patient_patch.patient_patch.pos_prescription.link_invoice_to_encounter",
        ],
        "validate": "patient_patch.patient_patch.service_request_sync.validate_sales_invoice_service_requests",
        "before_submit": "patient_patch.patient_patch.prescription_invoice.before_submit_sales_invoice",
        "on_submit": [
            "patient_patch.patient_patch.prescription_invoice.on_submit_sales_invoice",
            "patient_patch.patient_patch.pos_prescription.on_submit_sales_invoice",
        ],
        "on_cancel": "patient_patch.patient_patch.pos_prescription.on_cancel_sales_invoice",
    },
}

# Ensure missing custom fields are created on fresh install and also re-applied
# safely during migrate/update without touching existing data values.
after_install = "patient_patch.patient_patch.patches.create_custom_fields.execute"
after_migrate = ["patient_patch.patient_patch.patches.create_custom_fields.execute"]

fixtures = [
    {
        "doctype": "Print Format",
        "filters": [["name", "=", "Medical Report Print"]],
    }
]
