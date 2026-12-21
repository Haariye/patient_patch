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

	const livePosProfile = () => {
		const ext = window.posa_external || {};
		return (ext.getPosProfile && ext.getPosProfile()) || null;
	};

	async function loadSettings() {
		const pos_profile = livePosProfile() || (await call("get_current_pos_profile"));
		if (!pos_profile) return { enabled: 0 };
		const s = (await call("get_pos_prescription_settings", { pos_profile })) || {};
		return { ...s, pos_profile };
	}

	// ---------- button ----------
	function injectButton() {
		if (!settings || !settings.enabled) return;
		const shell = document.querySelector(".customer-input-wrapper .customer-field-shell");
		if (!shell || shell.querySelector(".pp-rx-btn")) return;
		// same line as the customer field, on its right
		shell.style.display = "flex";
		shell.style.alignItems = "center";
		shell.style.gap = "6px";
		const field = shell.querySelector(".customer-autocomplete");
		if (field) {
			field.style.flex = "1 1 auto";
			field.style.minWidth = "0";
		}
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
		if (field && field.nextSibling) shell.insertBefore(btn, field.nextSibling);
		else shell.appendChild(btn);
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

	const CSS = `
	.pp-rx{font-size:13px}
	.pp-rx-tabs{display:inline-flex;background:#f3e5f5;border-radius:8px;padding:3px;margin-bottom:10px}
	.pp-rx-tabs button{border:none;background:transparent;color:${PURPLE};font-weight:600;padding:5px 14px;border-radius:6px;font-size:13px}
	.pp-rx-tabs button.active{background:${PURPLE};color:#fff}
	.pp-rx-bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
	.pp-rx-search{flex:1 1 220px;position:relative}
	.pp-rx-search input{width:100%;height:34px;border:1px solid #d9d9e3;border-radius:8px;padding:0 10px 0 32px;font-size:13px;background:#fafafe}
	.pp-rx-search input:focus{outline:none;border-color:${PURPLE};box-shadow:0 0 0 2px #e1bee7}
	.pp-rx-search span{position:absolute;left:10px;top:7px;color:#9e9e9e}
	.pp-rx-bar select,.pp-rx-bar input[type=date]{height:34px;border:1px solid #d9d9e3;border-radius:8px;padding:0 8px;font-size:13px;background:#fff}
	.pp-rx-bar label{display:flex;align-items:center;gap:4px;margin:0;color:#555;font-size:12px;white-space:nowrap}
	.pp-rx-list{max-height:52vh;overflow:auto;display:flex;flex-direction:column;gap:6px}
	.pp-rx-card{display:flex;align-items:center;gap:10px;border:1px solid #eee;border-radius:8px;padding:8px 10px;cursor:pointer;transition:background .15s}
	.pp-rx-card:hover{background:#faf5fc;border-color:#e1bee7}
	.pp-rx-card .who{flex:1;min-width:0}
	.pp-rx-card .who b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
	.pp-rx-card .who small{color:#888}
	.pp-rx-card .meta{color:#666;font-size:12px;text-align:right;white-space:nowrap}
	.pp-rx-card .open{background:${PURPLE};color:#fff;border:none;border-radius:6px;padding:4px 12px;font-weight:600;font-size:12px}
	.pp-rx-empty{color:#999;text-align:center;padding:24px 0}
	`;

	async function openDialog() {
		// always follow the profile the POS is using right now
		const live = livePosProfile();
		if (live && settings && live !== settings.pos_profile) {
			settings = await loadSettings();
			if (dialog) {
				dialog.$wrapper.remove();
				dialog = null;
			}
			if (!settings.enabled) {
				document.querySelectorAll(".pp-rx-btn").forEach((b) => b.remove());
				frappe.msgprint(__("Prescriptions are not enabled for POS Profile {0}.", [live]));
				return;
			}
		}
		if (!dialog) buildDialog();
		dialog.show();
		setTimeout(() => $search().focus(), 200);
		refreshList();
	}

	const $root = () => dialog.fields_dict.body.$wrapper;
	const $search = () => $root().find(".pp-rx-search input");

	function buildDialog() {
		if (!document.getElementById("pp-rx-css")) {
			const st = document.createElement("style");
			st.id = "pp-rx-css";
			st.textContent = CSS;
			document.head.appendChild(st);
		}
		dialog = new frappe.ui.Dialog({
			title: __("Prescriptions") + (settings.branch ? ` · ${settings.branch}` : ""),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
		});
		const periods = ["Today", "Yesterday", "Last 3 Days", "This Week", "This Month", "Last 30 Days", "Custom"];
		$root().html(`
			<div class="pp-rx">
				<div class="pp-rx-tabs">
					<button type="button" data-tab="prescription">${__("Prescription")}</button>
					<button type="button" data-tab="inpatient">${__("Inpatient Order")}</button>
					<button type="button" data-tab="patient">${__("Find Patient")}</button>
				</div>
				<div class="pp-rx-bar">
					<div class="pp-rx-search"><span>&#9783;</span>
						<input type="text" placeholder="${__("Scan barcode or search patient / ID")}"></div>
					<select class="pp-rx-period">${periods.map((p) => `<option value="${p}">${__(p)}</option>`).join("")}</select>
					<input type="date" class="pp-rx-from" style="display:none">
					<input type="date" class="pp-rx-to" style="display:none">
					<label><input type="checkbox" class="pp-rx-disp"> ${__("Dispensed")}</label>
				</div>
				<div class="pp-rx-list"></div>
			</div>`);

		const r = $root();
		r.on("click", "button[data-tab]", (e) => {
			tab = e.currentTarget.getAttribute("data-tab");
			paintTabs();
			$search().val("").focus();
			refreshList();
		});
		let typing;
		r.on("input", ".pp-rx-search input", () => {
			if (tab !== "patient") return;
			clearTimeout(typing);
			typing = setTimeout(refreshList, 350);
		});
		r.on("click", ".pp-pt-card", (e) => {
			e.preventDefault();
			e.stopPropagation();
			const c = e.currentTarget;
			pickPatient(c.getAttribute("data-customer"), c.getAttribute("data-name"));
		});
		r.on("change", ".pp-rx-period", () => {
			const custom = r.find(".pp-rx-period").val() === "Custom";
			r.find(".pp-rx-from,.pp-rx-to").toggle(custom);
			refreshList();
		});
		r.on("change", ".pp-rx-from,.pp-rx-to,.pp-rx-disp", refreshList);
		r.on("keydown", ".pp-rx-search input", (e) => {
			if (e.key !== "Enter") return;
			e.preventDefault();
			const v = ($search().val() || "").trim();
			if (v && tab === "prescription" && /^[A-Z]+-ENC-/i.test(v)) {
				$search().val("");
				openPrescription(v);
			} else {
				refreshList();
			}
		});
		r.on("click", ".pp-rx-card", (e) => {
			e.preventDefault();
			e.stopPropagation();
			openPrescription(e.currentTarget.getAttribute("data-open"));
		});
		paintTabs();
	}

	function paintTabs() {
		const r = $root();
		r.find("button[data-tab]").each(function () {
			this.classList.toggle("active", this.getAttribute("data-tab") === tab);
		});
		const isPatient = tab === "patient";
		r.find(".pp-rx-period,.pp-rx-disp").closest("select,label").toggle(!isPatient);
		if (isPatient) r.find(".pp-rx-from,.pp-rx-to").hide();
		else r.find(".pp-rx-from,.pp-rx-to").toggle(r.find(".pp-rx-period").val() === "Custom");
		$search().attr(
			"placeholder",
			isPatient ? __("Patient name, mobile or ID") : __("Scan barcode or search patient / ID"),
		);
	}

	async function renderPatients($list) {
		const q = ($search().val() || "").trim();
		if (q.length < 2) {
			$list.html(`<div class="pp-rx-empty">${__("Type at least 2 letters of the name, mobile or patient ID.")}</div>`);
			return;
		}
		$list.html(`<div class="pp-rx-empty">${__("Searching...")}</div>`);
		const rows = (await call("find_patients", { pos_profile: settings.pos_profile, search: q })) || [];
		if (q !== ($search().val() || "").trim()) return; // user kept typing
		if (!rows.length) {
			$list.html(`<div class="pp-rx-empty">${__("No patient found.")}</div>`);
			return;
		}
		const esc = frappe.utils.escape_html;
		$list.html(
			rows
				.map((p) => {
					const ok = !!p.customer;
					return `<div class="${ok ? "pp-pt-card " : ""}pp-rx-card" ${ok ? "" : 'style="opacity:.55;cursor:not-allowed"'}
						data-customer="${esc(p.customer || "")}" data-name="${esc(p.customer_name || p.patient_name || "")}">
					<div class="who"><b>${esc(p.patient_name || p.name)}</b>
						<small>${esc(p.name)}${p.uid ? " · " + esc(p.uid) : ""}${p.sex ? " · " + esc(__(p.sex)) : ""}</small></div>
					<div class="meta">${esc(p.mobile || "")}</div>
					${ok ? `<button type="button" class="open">${__("Select")}</button>` : `<span class="indicator-pill gray">${__("No customer")}</span>`}
				</div>`;
				})
				.join(""),
		);
	}

	async function pickPatient(customer, name) {
		const ext = window.posa_external || {};
		if (!customer) return;
		if (!ext.setCustomer) {
			frappe.msgprint(__("POS is not ready. Please reload the POS page."));
			return;
		}
		await ext.setCustomer(customer, name);
		dialog.hide();
		frappe.show_alert({ message: __("Customer set: {0}", [name || customer]), indicator: "green" });
	}

	function dateArgs() {
		const r = $root();
		const period = r.find(".pp-rx-period").val() || "Today";
		if (period === "Custom") {
			const t = frappe.datetime.get_today();
			return [r.find(".pp-rx-from").val() || t, r.find(".pp-rx-to").val() || t];
		}
		return periodRange(period);
	}

	async function refreshList() {
		if (!dialog) return;
		const r = $root();
		const $list = r.find(".pp-rx-list");
		if (tab === "patient") return renderPatients($list);
		const [from_date, to_date] = dateArgs();
		const args = {
			pos_profile: settings.pos_profile,
			from_date,
			to_date,
			search: ($search().val() || "").trim(),
			show_dispensed: r.find(".pp-rx-disp").is(":checked") ? 1 : 0,
		};
		$list.html(`<div class="pp-rx-empty">${__("Loading...")}</div>`);
		const rows = (await call(tab === "prescription" ? "get_prescriptions" : "get_inpatient_orders", args)) || [];
		if (!rows.length) {
			const msg = tab === "inpatient" ? __("No inpatient orders yet.") : __("No prescriptions found.");
			$list.html(`<div class="pp-rx-empty">${msg}</div>`);
			return;
		}
		const pill = (s) => {
			const c = s === "Dispensed" ? "green" : s === "Partly Dispensed" ? "orange" : "blue";
			return `<span class="indicator-pill ${c}">${__(s)}</span>`;
		};
		const esc = frappe.utils.escape_html;
		$list.html(
			rows
				.map(
					(row) => `<div class="pp-rx-card" data-open="${row.name}">
					<div class="who"><b>${esc(row.patient_name || row.patient)}</b>
						<small>${row.name} · ${esc(row.practitioner_name || "")}</small></div>
					<div class="meta">${frappe.datetime.str_to_user(row.encounter_date)} ${(row.encounter_time || "").slice(0, 5)}<br>
						${row.medicines} ${__("medicines")}</div>
					<div>${pill(row.dispense_status)}${row.branch ? "" : ` <span class="indicator-pill gray">${__("No branch")}</span>`}</div>
					<button type="button" class="open">${__("Open")}</button>
				</div>`,
				)
				.join(""),
		);
	}

	let opening = false;
	async function openPrescription(encounter) {
		if (opening) return;
		opening = true;
		try {
			await _openPrescription(encounter);
		} finally {
			setTimeout(() => (opening = false), 400);
		}
	}

	async function _openPrescription(encounter) {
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
		const confirmDlg = new frappe.ui.Dialog({
			title: __("Load prescription"),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
			primary_action_label: __("Load to cart"),
			primary_action: () => {
				confirmDlg.hide();
				setTimeout(() => loadIntoCart(rx), 300);
			},
			secondary_action_label: __("Back"),
			secondary_action: () => {
				confirmDlg.hide();
				setTimeout(() => dialog && dialog.show(), 300);
			},
		});
		confirmDlg.fields_dict.body.$wrapper.html(
			`<div class="pp-rx"><b>${frappe.utils.escape_html(rx.patient_name)}</b> — ${frappe.utils.escape_html(rx.practitioner_name || "")}
			 <span class="text-muted">(${rx.encounter})</span>
			 <table class="table table-sm" style="margin-top:8px"><thead><tr><th>${__("Medicine")}</th><th>${__("Dosage")}</th><th style="text-align:right">${__("Qty")}</th></tr></thead><tbody>${lines}</tbody></table>${missing}</div>`,
		);
		confirmDlg.get_primary_btn().css({ background: PURPLE, borderColor: PURPLE });
		// one pop-up at a time: close the list, then show this box
		if (dialog) dialog.hide();
		setTimeout(() => confirmDlg.show(), 300);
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

	setInterval(async () => {
		const live = livePosProfile();
		if (!live || !settings || live === settings.pos_profile) return;
		settings = await loadSettings();
		if (dialog) {
			dialog.$wrapper.remove();
			dialog = null;
		}
		document.querySelectorAll(".pp-rx-btn").forEach((b) => b.remove());
		injectButton();
	}, 3000);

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
		const rt = (frappe.get_route && frappe.get_route()) || [];
		if (!["posapp", "pos"].includes(rt[0])) return;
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
