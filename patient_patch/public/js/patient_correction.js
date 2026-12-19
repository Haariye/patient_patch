// "Correct Records" button: fix name / DOB / gender on the patient and all past records.
frappe.ui.form.on("Patient", {
	refresh(frm) {
		if (frm.is_new()) return;
		frappe.call({
			method: "patient_patch.patient_patch.patient_correction.can_correct",
			callback(r) {
				if (!r.message) return;
				frm.add_custom_button(__("Correct Records"), () => open_correction(frm));
			},
		});
	},
});

function open_correction(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Correct Patient Records"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<div class="text-muted small" style="margin-bottom:8px">${__(
					"Updates this patient and ALL past records (appointments, encounters, lab tests, invoices...). Patient ID stays the same."
				)}</div>`,
			},
			{ fieldname: "first_name", fieldtype: "Data", label: __("First Name"), reqd: 1, default: frm.doc.first_name },
			{ fieldname: "middle_name", fieldtype: "Data", label: __("Middle Name"), default: frm.doc.middle_name },
			{ fieldname: "last_name", fieldtype: "Data", label: __("Last Name"), default: frm.doc.last_name },
			{ fieldtype: "Column Break" },
			{ fieldname: "dob", fieldtype: "Date", label: __("Date of Birth"), default: frm.doc.dob },
			{ fieldname: "sex", fieldtype: "Link", options: "Gender", label: __("Gender"), default: frm.doc.sex },
		],
		primary_action_label: __("Correct All Records"),
		primary_action(v) {
			frappe.confirm(__("Change this patient on all past records?"), () => {
				d.hide();
				frappe.call({
					method: "patient_patch.patient_patch.patient_correction.correct_patient_records",
					args: Object.assign({ patient: frm.doc.name }, v),
					freeze: true,
					freeze_message: __("Updating records..."),
					callback(r) {
						const m = r.message || {};
						if (!(m.changes || []).length) {
							frappe.show_alert({ message: __("Nothing changed"), indicator: "orange" });
						} else {
							frappe.msgprint({
								title: __("Records corrected"),
								indicator: "green",
								message: `${m.changes.join("<br>")}<br><br>${__("Records updated")}: <b>${m.total}</b>`,
							});
						}
						frm.reload_doc();
					},
				});
			});
		},
	});
	d.show();
}
