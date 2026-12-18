// Copyright (c) 2026, Dagaar and contributors
// For license information, please see license.txt
//
// Inpatient Diagnosis History — client side
// -----------------------------------------
// Filters and toolbar buttons for the Inpatient Diagnosis History script report.
//
// The dashboard charts above the table are streamed in by the Python side
// via the `message` HTML payload — this file does NOT render those charts;
// it only configures filters, the formatter, and the page-level toolbar
// buttons (Download Report, Get AI Summary).

const PYTHON_PATH =
    "patient_patch.patient_patch.report.inpatient_diagnosis_history" +
    ".inpatient_diagnosis_history";

const STATUS_OPTIONS = [
    { value: "Admission Scheduled", description: __("Scheduled admission (not yet admitted)") },
    { value: "Admitted",            description: __("Currently in the ward") },
    { value: "Discharge Scheduled", description: __("Scheduled discharge (still in ward)") },
    { value: "Discharged",          description: __("Discharged (default)") },
    { value: "Cancelled",           description: __("Cancelled record") },
];

const DEFAULT_STATUSES = ["Discharged"];

frappe.query_reports["Inpatient Diagnosis History"] = {
    filters: [
        {
            fieldname: "from_date",
            label: __("From Date"),
            fieldtype: "Date",
            default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
            reqd: 1,
        },
        {
            fieldname: "to_date",
            label: __("To Date"),
            fieldtype: "Date",
            default: frappe.datetime.get_today(),
            reqd: 1,
        },
        {
            fieldname: "date_basis",
            label: __("Date Basis"),
            fieldtype: "Select",
            options: ["Admission Date", "Discharge Date", "Scheduled Date"].join("\n"),
            default: "Admission Date",
        },
        // STATUS — multi-select. Default is Discharged.
        {
            fieldname: "statuses",
            label: __("Status"),
            fieldtype: "MultiSelectList",
            default: DEFAULT_STATUSES,
            get_data: function () {
                return STATUS_OPTIONS;
            },
        },
        {
            fieldname: "primary_practitioner",
            label: __("Primary Doctor"),
            fieldtype: "Link",
            options: "Healthcare Practitioner",
        },
        {
            fieldname: "discharge_practitioner",
            label: __("Discharge Doctor"),
            fieldtype: "Link",
            options: "Healthcare Practitioner",
        },
        {
            fieldname: "patient",
            label: __("Patient"),
            fieldtype: "Link",
            options: "Patient",
            on_change: function () {
                _ipd_refresh_buttons();
                frappe.query_report.refresh();
            },
        },
        {
            fieldname: "medical_department",
            label: __("Medical Department"),
            fieldtype: "Link",
            options: "Medical Department",
        },
        {
            fieldname: "diagnosis",
            label: __("Diagnosis"),
            fieldtype: "Link",
            options: "Diagnosis",
        },
        {
            fieldname: "discharge_condition",
            label: __("Discharge Condition"),
            fieldtype: "Select",
            options: [
                "",
                "Improved",
                "Same",
                "Deteriorated",
                "Deceased",
                "Referred",
                "Cured",
            ].join("\n"),
        },
        {
            fieldname: "city",
            label: __("City"),
            fieldtype: "Link",
            options: "Address",
        },
        {
            fieldname: "age_groups",
            label: __("Age Groups"),
            fieldtype: "MultiSelectList",
            get_data: function () {
                return [
                    { value: "0–12 mo",  description: __("Babies under 1 year") },
                    { value: "1–5 yr",   description: "" },
                    { value: "6–17 yr",  description: "" },
                    { value: "18–30 yr", description: "" },
                    { value: "31–45 yr", description: "" },
                    { value: "46–60 yr", description: "" },
                    { value: "60+",      description: "" },
                ];
            },
        },
        {
            fieldname: "sex",
            label: __("Sex"),
            fieldtype: "Select",
            options: ["", "Male", "Female", "Other", "Prefer not to say"].join("\n"),
        },
        {
            fieldname: "min_los_days",
            label: __("Min LOS (days)"),
            fieldtype: "Float",
        },
        {
            fieldname: "max_los_days",
            label: __("Max LOS (days)"),
            fieldtype: "Float",
        },
        {
            fieldname: "group_by",
            label: __("Group By"),
            fieldtype: "Select",
            options: ["Day", "Month", "Year"].join("\n"),
            default: "Month",
        },
    ],

    formatter: function (value, row, column, data, default_formatter) {
        value = default_formatter(value, row, column, data);

        if (data && column.fieldname === "status") {
            const s = String(data.status || "");
            let bg = "#e2e8f0", fg = "#334155";
            if (s === "Discharged")             { bg = "#d1fae5"; fg = "#065f46"; }
            else if (s === "Admitted")          { bg = "#fef3c7"; fg = "#92400e"; }
            else if (s === "Admission Scheduled") { bg = "#dbeafe"; fg = "#1e40af"; }
            else if (s === "Discharge Scheduled") { bg = "#e0e7ff"; fg = "#3730a3"; }
            else if (s === "Cancelled")         { bg = "#fee2e2"; fg = "#991b1b"; }
            value = `<span style="background:${bg};color:${fg};padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600">${frappe.utils.escape_html(s)}</span>`;
        }

        if (data && column.fieldname === "age_display" && data.age_display) {
            const v = String(data.age_display);
            if (v.endsWith("mo")) {
                value = `<span style="background:#fff8e1;border-radius:3px;padding:0 4px">${v}</span>`;
            }
        }

        if (data && column.fieldname === "los_days" && data.los_days !== undefined && data.los_days !== null) {
            const los = parseFloat(data.los_days);
            if (los >= 21) {
                value = `<span style="color:#c0392b;font-weight:600">${value}</span>`;
            } else if (los >= 11) {
                value = `<span style="color:#e67e22;font-weight:600">${value}</span>`;
            }
        }

        if (data && column.fieldname === "unbilled_balance") {
            const ub = parseFloat(data.unbilled_balance || 0);
            if (ub > 0) {
                value = `<span style="color:#c0392b;font-weight:600">${value}</span>`;
            }
        }

        return value;
    },

    onload: function (report) {
        report.page.add_inner_button(__("Download Report"), function () {
            _ipd_download_report();
        });

        report.page._ipd_ai_button_added = false;
        _ipd_refresh_buttons();
    },

    after_datatable_render: function () {
        _ipd_refresh_buttons();
    },
};


// ---------------------------------------------------------------------------
// Toolbar button helpers
// ---------------------------------------------------------------------------

function _ipd_get_filters_safe() {
    if (!frappe.query_report) return {};
    return frappe.query_report.get_filter_values() || {};
}

function _ipd_refresh_buttons() {
    const report = frappe.query_report;
    if (!report || !report.page) return;

    const f = _ipd_get_filters_safe();
    const has_one_patient = !!(f.patient && String(f.patient).trim());

    if (has_one_patient) {
        if (!report.page._ipd_ai_button_added) {
            report.page.add_inner_button(__("Get AI Summary"), function () {
                _ipd_show_ai_summary_dialog();
            }, __("AI"));
            report.page._ipd_ai_button_added = true;
        }
        const $btn = report.page.inner_toolbar.find('button:contains("Get AI Summary")');
        if ($btn && $btn.length) $btn.parent().show();
    } else {
        if (report.page._ipd_ai_button_added) {
            const $btn = report.page.inner_toolbar.find('button:contains("Get AI Summary")');
            if ($btn && $btn.length) $btn.parent().hide();
        }
    }
}


function _ipd_download_report() {
    const f = _ipd_get_filters_safe();
    if (!f.from_date || !f.to_date) {
        frappe.msgprint(__("Please select From Date and To Date first."));
        return;
    }

    frappe.dom.freeze(__("Building printable report…"));

    frappe.call({
        method: PYTHON_PATH + ".get_print_html",
        args: { filters: JSON.stringify(f) },
        callback: function (r) {
            frappe.dom.unfreeze();
            const html = r && r.message;
            if (!html) {
                frappe.msgprint(__("Could not build the printable report."));
                return;
            }
            const w = window.open("", "_blank", "width=1200,height=800");
            if (!w) {
                frappe.msgprint(
                    __("Pop-up blocked. Please allow pop-ups for this site to download the report.")
                );
                return;
            }
            w.document.open();
            w.document.write(html);
            w.document.close();
        },
        error: function () {
            frappe.dom.unfreeze();
        },
    });
}


function _ipd_show_ai_summary_dialog() {
    const f = _ipd_get_filters_safe();
    if (!f.patient) {
        frappe.msgprint(__("Select a single Patient to generate an AI summary."));
        return;
    }
    if (!f.from_date || !f.to_date) {
        frappe.msgprint(__("Please select From Date and To Date first."));
        return;
    }

    const dialog = new frappe.ui.Dialog({
        title: __("Inpatient AI Summary — {0}", [f.patient]),
        size: "large",
        fields: [
            {
                fieldname: "info_html",
                fieldtype: "HTML",
                options: `
                    <div style="padding:8px 0;color:#607080;font-size:12px">
                        <b>${__('Patient')}:</b> ${frappe.utils.escape_html(f.patient)} &nbsp;·&nbsp;
                        <b>${__('Period')}:</b> ${frappe.utils.escape_html(f.from_date)}
                            → ${frappe.utils.escape_html(f.to_date)}
                        &nbsp;·&nbsp;
                        <b>${__('Date basis')}:</b>
                        ${frappe.utils.escape_html(f.date_basis || 'Admission Date')}
                    </div>
                `,
            },
            {
                fieldname: "summary_html",
                fieldtype: "HTML",
                options: `
                    <div id="ipd-ai-summary-body" style="
                        padding: 18px; min-height: 180px;
                        background: #f8fafc; border: 1px solid #e2e8f0;
                        border-radius: 8px; font-size: 13px; line-height: 1.7;
                        white-space: pre-wrap;">
                        <div style="color:#94a3b8">${__('Generating summary…')}</div>
                    </div>
                `,
            },
        ],
        primary_action_label: __("Copy to Clipboard"),
        primary_action: function () {
            const text = dialog.$wrapper.find("#ipd-ai-summary-body").text() || "";
            navigator.clipboard.writeText(text).then(
                () => frappe.show_alert({ message: __("Copied"), indicator: "green" }),
                () => frappe.msgprint(__("Could not copy."))
            );
        },
    });

    dialog.show();
    dialog.disable_primary_action();

    frappe.call({
        method: PYTHON_PATH + ".generate_inpatient_period_summary",
        args: {
            patient: f.patient,
            from_date: f.from_date,
            to_date: f.to_date,
            statuses: JSON.stringify(f.statuses || DEFAULT_STATUSES),
            date_basis: f.date_basis || "Admission Date",
        },
        callback: function (r) {
            const $body = dialog.$wrapper.find("#ipd-ai-summary-body");
            const msg = r && r.message;
            if (!msg || !msg.success) {
                $body.html(
                    `<div style="color:#c0392b">${frappe.utils.escape_html(
                        (msg && msg.message) || __("Failed to generate summary.")
                    )}</div>`
                );
                return;
            }
            const safe = frappe.utils.escape_html(msg.summary || "");
            $body.html(safe);
            dialog.enable_primary_action();
        },
        error: function () {
            const $body = dialog.$wrapper.find("#ipd-ai-summary-body");
            $body.html(
                `<div style="color:#c0392b">${__("Network or server error.")}</div>`
            );
        },
    });
}
