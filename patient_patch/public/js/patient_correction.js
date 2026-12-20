// "Correct Records": fix name / DOB / gender on the patient and all past records,
// plus a history box of earlier corrections with an "Update Again" button.
frappe.ui.form.on("Patient", {
	refresh(frm) {
		if (frm.is_new()) return;
		frappe.call({
			method: "patient_patch.patient_patch.patient_correction.get_corrections",
			args: { patient: frm.doc.name },
			callback(r) {
				const m = r.message || {};
				const rows = m.rows || [];
				if (m.can_correct) {
					frm.add_custom_button(__("Correct Records"), () => open_correction(frm));
				}
				if (rows.length) render_history(frm, rows, m.can_correct);
			},
		});
	},
});

function esc(v) {
	return frappe.utils.escape_html(v == null || v === "" ? "-" : String(v));
}

function change_line(label, a, b) {
	if ((a || "") === (b || "")) return "";
	return `<div><span class="text-muted">${label}:</span> <s>${esc(a)}</s> → <b>${esc(b)}</b></div>`;
}

function render_history(frm, rows, can_correct) {
	const items = rows
		.map((r) => {
			const lines = r.note
				? `<div class="text-muted">${esc(r.note)}</div>`
				: r.action === "Update Again"
					? `<div class="text-muted">${__("Re-applied current details to all records")}</div>`
					: change_line(__("Name"), r.old_name, r.new_name) +
					  change_line(__("DOB"), r.old_dob, r.new_dob) +
					  change_line(__("Gender"), r.old_sex, r.new_sex);
			return `<div style="padding:8px 0;border-bottom:1px solid var(--border-color)">
				<div style="display:flex;justify-content:space-between;gap:8px">
					<b>${esc(__(r.action))}</b>
					<span class="text-muted small">${esc(frappe.datetime.str_to_user(r.creation))} · ${esc(r.corrected_by)}${r.records_updated == null ? "" : ` · ${r.records_updated} ${__("records")}`}</span>
				</div>${lines}</div>`;
		})
		.join("");

	const btn = can_correct
		? `<button class="btn btn-xs btn-default pp-update-again" style="margin-top:8px">${__("Update Again")}</button>`
		: "";

	const html = `<div class="pp-corrections" style="max-height:260px;overflow:auto">${items}</div>${btn}`;
	const section = frm.dashboard.add_section(html, __("Record Corrections"));
	frm.dashboard.show();

	$(section)
		.find(".pp-update-again")
		.on("click", () => {
			frappe.confirm(
				__("Apply this patient's current name, DOB and gender to all records again?"),
				() => {
					frappe.call({
						method: "patient_patch.patient_patch.patient_correction.update_again",
						args: { patient: frm.doc.name },
						freeze: true,
						freeze_message: __("Updating records..."),
						callback(r) {
							const m = r.message || {};
							frappe.show_alert({
								message: `${__("Records updated")}: ${m.total || 0}`,
								indicator: "green",
							});
							frm.reload_doc();
						},
					});
				}
			);
		});
}

function open_correction(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Correct Patient Records"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<div class="text-muted small" style="margin-bottom:8px">${__(
					"Updates this patient and ALL past records (appointments, encounters, lab tests, invoices, customer, contact...). Patient ID stays the same."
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
								message: `${m.changes.map(esc).join("<br>")}<br><br>${__("Records updated")}: <b>${m.total}</b>`,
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
