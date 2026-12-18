// POS Awesome: purple "Prescription" button next to the customer field.
// Lists the branch's doctor prescriptions (and, later, inpatient nurse orders) and loads one into the cart.
(function () {
	if (window.__pp_pos_rx_loaded) return;
	window.__pp_pos_rx_loaded = true;

	const API = "patient_patch.patient_patch.pos_prescription.";
	const PURPLE = "#7B1FA2";
	let settings = null; // { enabled, branch, pos_profile }
	let dialog = null;
	let tab = "prescription";

	const call = (method, args) =>
		frappe.call({ method: API + method, args: args || {} }).then((r) => r && r.message);

	async function loadSettings() {
		const pos_profile = await call("get_current_pos_profile");
		if (!pos_profile) return { enabled: 0 };
		const s = (await call("get_pos_prescription_settings", { pos_profile })) || {};
		return { ...s, pos_profile };
	}

	// ---------- button ----------
	function injectButton() {
		if (!settings || !settings.enabled) return;
		const wrapper = document.querySelector(".customer-input-wrapper");
		if (!wrapper || wrapper.querySelector(".pp-rx-btn")) return;
		wrapper.style.display = "flex";
		wrapper.style.alignItems = "center";
		wrapper.style.gap = "6px";
		const shell = wrapper.querySelector(".customer-field-shell");
		if (shell) shell.style.flex = "1 1 auto";
		const btn = document.createElement("button");
		btn.type = "button";
		btn.className = "pp-rx-btn";
		btn.title = __("Prescriptions");
		btn.innerHTML = `<span style="font-size:15px">&#8478;</span> ${__("Prescription")}`;
		Object.assign(btn.style, {
			background: PURPLE,
			color: "#fff",
			border: "none",
			borderRadius: "6px",
			padding: "0 12px",
			height: "40px",
			fontWeight: "600",
			whiteSpace: "nowrap",
			cursor: "pointer",
			flex: "0 0 auto",
		});
		btn.addEventListener("click", openDialog);
		wrapper.appendChild(btn);
	}

	// ---------- dialog ----------
	function periodRange(period) {
		const today = frappe.datetime.get_today();
		const add = frappe.datetime.add_days;
		switch (period) {
			case "Yesterday":
				return [add(today, -1), add(today, -1)];
			case "Last 3 Days":
				return [add(today, -2), today];
			case "This Week":
				return [frappe.datetime.week_start ? frappe.datetime.week_start() : add(today, -6), today];
			case "This Month":
				return [frappe.datetime.month_start(), today];
			case "Last 30 Days":
				return [add(today, -29), today];
			default:
				return [today, today];
		}
	}

	function openDialog() {
		if (!dialog) buildDialog();
		dialog.show();
		setTimeout(() => dialog.fields_dict.scan.$input && dialog.fields_dict.scan.$input.focus(), 200);
		refreshList();
	}

	function buildDialog() {
		dialog = new frappe.ui.Dialog({
			title: __("Prescriptions") + (settings.branch ? ` — ${settings.branch}` : ""),
			size: "extra-large",
			fields: [
				{ fieldtype: "HTML", fieldname: "tabs" },
				{
					fieldtype: "Data",
					fieldname: "scan",
					label: __("Scan Barcode / Search (patient, ID)"),
					description: __("Scan the prescription paper, or type a name and press Enter"),
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Select",
					fieldname: "period",
					label: __("Period"),
					options: ["Today", "Yesterday", "Last 3 Days", "This Week", "This Month", "Last 30 Days", "Custom"].join("\n"),
					default: "Today",
					onchange: () => {
						const custom = dialog.get_value("period") === "Custom";
						dialog.set_df_property("from_date", "hidden", !custom);
						dialog.set_df_property("to_date", "hidden", !custom);
						refreshList();
					},
				},
				{ fieldtype: "Column Break" },
				{ fieldtype: "Date", fieldname: "from_date", label: __("From"), hidden: 1, onchange: refreshList },
				{ fieldtype: "Date", fieldname: "to_date", label: __("To"), hidden: 1, onchange: refreshList },
				{ fieldtype: "Check", fieldname: "show_dispensed", label: __("Show dispensed"), onchange: refreshList },
				{ fieldtype: "Section Break" },
				{ fieldtype: "HTML", fieldname: "list" },
			],
		});

		const tabsHtml = `
			<div class="pp-rx-tabs" style="display:flex;gap:8px;margin-bottom:6px">
				<button type="button" data-tab="prescription" class="btn btn-sm">${__("Prescription")}</button>
				<button type="button" data-tab="inpatient" class="btn btn-sm">${__("Inpatient Order")}</button>
			</div>`;
		dialog.fields_dict.tabs.$wrapper.html(tabsHtml);
		dialog.fields_dict.tabs.$wrapper.on("click", "button[data-tab]", (e) => {
			tab = e.currentTarget.getAttribute("data-tab");
			paintTabs();
			refreshList();
		});
		paintTabs();

		dialog.fields_dict.scan.$input.on("keydown", (e) => {
			if (e.key !== "Enter") return;
			e.preventDefault();
			const v = (dialog.get_value("scan") || "").trim();
			if (!v) return refreshList();
			if (tab === "prescription" && /^[A-Z]+-ENC-/i.test(v)) {
				openPrescription(v);
				dialog.set_value("scan", "");
			} else {
				refreshList();
			}
		});

		dialog.fields_dict.list.$wrapper.on("click", "[data-open]", (e) => {
			openPrescription(e.currentTarget.getAttribute("data-open"));
		});
	}

	function paintTabs() {
		dialog.fields_dict.tabs.$wrapper.find("button[data-tab]").each(function () {
			const active = this.getAttribute("data-tab") === tab;
			this.style.background = active ? PURPLE : "#f3e5f5";
			this.style.color = active ? "#fff" : PURPLE;
			this.style.border = "none";
			this.style.fontWeight = "600";
		});
	}

	function dateArgs() {
		const period = dialog.get_value("period") || "Today";
		if (period === "Custom") {
			const t = frappe.datetime.get_today();
			return [dialog.get_value("from_date") || t, dialog.get_value("to_date") || t];
		}
		return periodRange(period);
	}

	async function refreshList() {
		if (!dialog) return;
		const $list = dialog.fields_dict.list.$wrapper;
		const [from_date, to_date] = dateArgs();
		const args = {
			pos_profile: settings.pos_profile,
			from_date,
			to_date,
			search: (dialog.get_value("scan") || "").trim(),
			show_dispensed: dialog.get_value("show_dispensed") ? 1 : 0,
		};
		$list.html(`<div class="text-muted" style="padding:12px">${__("Loading...")}</div>`);
		const rows = (await call(tab === "prescription" ? "get_prescriptions" : "get_inpatient_orders", args)) || [];
		if (!rows.length) {
			const msg = tab === "inpatient" ? __("No inpatient orders yet.") : __("No prescriptions found.");
			$list.html(`<div class="text-muted" style="padding:12px">${msg}</div>`);
			return;
		}
		const badge = (s) => {
			const c = s === "Dispensed" ? "green" : s === "Partly Dispensed" ? "orange" : "blue";
			return `<span class="indicator-pill ${c}">${__(s)}</span>`;
		};
		$list.html(`
			<div style="max-height:55vh;overflow:auto">
			<table class="table table-hover table-sm" style="margin:0">
				<thead><tr>
					<th>${__("Date")}</th><th>${__("Patient")}</th><th>${__("Doctor")}</th>
					<th>${__("Medicines")}</th><th>${__("Status")}</th><th></th>
				</tr></thead>
				<tbody>${rows
					.map(
						(r) => `<tr>
						<td>${frappe.datetime.str_to_user(r.encounter_date)} ${(r.encounter_time || "").slice(0, 5)}</td>
						<td><b>${frappe.utils.escape_html(r.patient_name || r.patient)}</b><br><small class="text-muted">${r.name}</small></td>
						<td>${frappe.utils.escape_html(r.practitioner_name || "")}</td>
						<td>${r.medicines}</td>
						<td>${badge(r.dispense_status)}${r.branch ? "" : ` <span class="indicator-pill gray">${__("No branch")}</span>`}</td>
						<td><button class="btn btn-xs" style="background:${PURPLE};color:#fff" data-open="${r.name}">${__("Open")}</button></td>
					</tr>`,
					)
					.join("")}</tbody>
			</table></div>`);
	}

	async function openPrescription(encounter) {
		let rx;
		try {
			rx = await call("get_prescription", { pos_profile: settings.pos_profile, encounter });
		} catch (e) {
			return;
		}
		if (!rx) return;
		if (rx.fully_dispensed) {
			frappe.msgprint({
				title: __("Prescription fully dispensed"),
				indicator: "red",
				message: __("All medicines of {0} were already given. The patient should visit the doctor to refill the prescription.", [
					`<b>${frappe.utils.escape_html(rx.patient_name)}</b>`,
				]),
			});
			return;
		}
		if (!rx.customer) {
			frappe.msgprint(__("Patient {0} has no linked customer.", [rx.patient]));
			return;
		}
		const lines = rx.items
			.map(
				(i) => `<tr><td>${frappe.utils.escape_html(i.item_name)}</td><td>${frappe.utils.escape_html(i.dosage || "")} ${frappe.utils.escape_html(i.period || "")}</td>
				<td style="text-align:right">${i.remaining_qty}${i.dispensed_qty ? ` <small class="text-muted">(${__("given")} ${i.dispensed_qty})</small>` : ""}</td></tr>`,
			)
			.join("");
		const missing = rx.missing_items.length
			? `<div class="text-danger" style="margin-top:6px">${__("Not found as items")}: ${rx.missing_items.map(frappe.utils.escape_html).join(", ")}</div>`
			: "";
		frappe.confirm(
			`<b>${frappe.utils.escape_html(rx.patient_name)}</b> — ${frappe.utils.escape_html(rx.practitioner_name || "")}
			 <span class="text-muted">(${rx.encounter})</span>
			 <table class="table table-sm" style="margin-top:8px"><thead><tr><th>${__("Medicine")}</th><th>${__("Dosage")}</th><th style="text-align:right">${__("Qty")}</th></tr></thead><tbody>${lines}</tbody></table>${missing}`,
			() => loadIntoCart(rx),
		);
	}

	async function loadIntoCart(rx) {
		const ext = window.posa_external || {};
		if (!ext.addItemByCode || !ext.setCustomer) {
			frappe.msgprint(__("POS is not ready. Please reload the POS page."));
			return;
		}
		await ext.setCustomer(rx.customer, rx.customer_name);
		const failed = [];
		for (const i of rx.items) {
			try {
				const added = await ext.addItemByCode(i.item_code, i.remaining_qty, {
					custom_drug_prescription_row_id: i.row_id,
					custom_patient_encounter: rx.encounter,
				});
				if (!added) failed.push(i.item_name);
			} catch (e) {
				failed.push(i.item_name);
			}
		}
		if (dialog) dialog.hide();
		if (failed.length) {
			frappe.msgprint({
				title: __("Some medicines were not added"),
				indicator: "orange",
				message: __("Not available in this POS (stock / price list)") + ":<br>" + failed.map(frappe.utils.escape_html).join("<br>"),
			});
		} else {
			frappe.show_alert({ message: __("Prescription {0} loaded", [rx.encounter]), indicator: "green" });
		}
	}

	// ---------- boot ----------
	async function boot() {
		const route = (frappe.get_route && frappe.get_route()) || [];
		if (!["posapp", "pos"].includes(route[0])) return;
		if (!settings) settings = await loadSettings();
		injectButton();
	}

	let pending = false;
	const observer = new MutationObserver(() => {
		if (pending || !settings || !settings.enabled) return;
		pending = true;
		requestAnimationFrame(() => {
			pending = false;
			if (!document.querySelector(".pp-rx-btn")) injectButton();
		});
	});
	observer.observe(document.body, { childList: true, subtree: true });
	if (frappe.router && frappe.router.on) frappe.router.on("change", boot);
	$(document).on("page-change", boot);
	setTimeout(boot, 500);
})();
