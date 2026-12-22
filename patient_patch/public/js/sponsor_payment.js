// Journal Entry > Create > Sponsor Payment: pay many patient invoices of a sponsor at once.
// Every journal line is linked to its Sales Invoice, so invoices become Paid / Partly Paid.
(function () {
	const API = "patient_patch.patient_patch.sponsor_payment.";
	const BIG = 300;

	frappe.ui.form.on("Journal Entry", {
		refresh(frm) {
			if (frm.doc.docstatus === 0) {
				frm.add_custom_button(__("Sponsor Payment"), () => openDialog(frm), __("Create"));
			}
			if (!frm.is_new() && frm.doc.docstatus === 0 && (frm.doc.accounts || []).length > BIG) {
				frm.add_custom_button(__("Submit in Background"), () => {
					frappe.confirm(__("Submit this Journal Entry in the background? You will get a message when done."), () =>
						frappe
							.call({ method: API + "submit_in_background", args: { journal_entry: frm.doc.name } })
							.then(() => frappe.show_alert({ message: __("Submitting in background..."), indicator: "blue" })),
					);
				});
			}
		},
	});

	const money = (v) => format_currency(v || 0);
	const r2 = (v) => Math.round((v || 0) * 100) / 100;

	async function openDialog(frm) {
		const company = frm.doc.company || frappe.defaults.get_user_default("Company");
		if (!company) return frappe.msgprint(__("Set the Company first."));
		const defs = (await frappe.call({ method: API + "get_sponsor_defaults", args: { company } })).message || {};
		let invoices = [];

		const d = new frappe.ui.Dialog({
			title: __("Sponsor Payment"),
			size: "extra-large",
			fields: [
				{ fieldname: "customer_group", fieldtype: "Link", options: "Customer Group", label: __("Sponsor (Customer Group)") },
				{ fieldname: "customer", fieldtype: "Link", options: "Customer", label: __("Or one Customer") },
				{ fieldtype: "Column Break" },
				{ fieldname: "from_date", fieldtype: "Date", label: __("Invoices From") },
				{ fieldname: "to_date", fieldtype: "Date", label: __("Invoices To"), default: frappe.datetime.get_today() },
				{ fieldtype: "Column Break" },
				{ fieldname: "pos_profile", fieldtype: "Link", options: "POS Profile", label: __("Branch (POS Profile)") },
				{ fieldname: "load", fieldtype: "Button", label: __("Load Invoices"), click: () => loadInvoices() },
				{ fieldtype: "Section Break" },
				{ fieldname: "list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Payment") },
				{
					fieldname: "mode",
					fieldtype: "Select",
					label: __("Pay"),
					options: ["All selected invoices", "Fixed amount (oldest first)"].join("\n"),
					default: "All selected invoices",
					onchange: () => paint(),
				},
				{ fieldname: "fixed_amount", fieldtype: "Currency", label: __("Amount Received"), depends_on: "eval:doc.mode=='Fixed amount (oldest first)'", onchange: () => paint() },
				{ fieldname: "discount_percent", fieldtype: "Percent", label: __("Sponsor Discount %"), default: 0, onchange: () => paint() },
				{
					fieldname: "write_off_account",
					fieldtype: "Link",
					options: "Account",
					label: __("Discount (Write Off) Account"),
					default: defs.write_off_account,
					depends_on: "eval:doc.discount_percent>0",
					get_query: () => ({ filters: { company, is_group: 0 } }),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "payment_account",
					fieldtype: "Link",
					options: "Account",
					label: __("Paid To (Bank / Cash)"),
					reqd: 1,
					get_query: () => ({ filters: { company, is_group: 0, account_type: ["in", ["Bank", "Cash"]] } }),
				},
				{
					fieldname: "cost_center",
					fieldtype: "Link",
					options: "Cost Center",
					label: __("Cost Center"),
					default: defs.cost_center,
					get_query: () => ({ filters: { company, is_group: 0 } }),
				},
				{ fieldname: "posting_date", fieldtype: "Date", label: __("Posting Date"), default: frappe.datetime.get_today() },
				{ fieldtype: "Column Break" },
				{ fieldname: "reference_no", fieldtype: "Data", label: __("Reference No (cheque / transfer)") },
				{ fieldname: "reference_date", fieldtype: "Date", label: __("Reference Date"), default: frappe.datetime.get_today() },
				{ fieldname: "remark", fieldtype: "Small Text", label: __("Remark") },
				{ fieldname: "submit_now", fieldtype: "Check", label: __("Submit right away (big payments run in background)") },
			],
			primary_action_label: __("Create Journal Entry"),
			primary_action: () => create(),
		});

		const $list = d.fields_dict.list.$wrapper;
		$list.html(`<div class="text-muted" style="padding:12px 0">${__("Choose a sponsor and click Load Invoices.")}</div>`);

		async function loadInvoices() {
			const v = d.get_values(true);
			if (!v.customer_group && !v.customer) return frappe.msgprint(__("Select a Sponsor (Customer Group) or a Customer."));
			const r = await frappe.call({
				method: API + "get_sponsor_invoices",
				args: { company, customer_group: v.customer_group, customer: v.customer, from_date: v.from_date, to_date: v.to_date, pos_profile: v.pos_profile },
				freeze: true,
				freeze_message: __("Loading invoices..."),
			});
			const m = r.message || {};
			invoices = (m.invoices || []).map((x) => ({ ...x, sel: true, settle: 0 }));
			if (m.skipped_other_currency) {
				frappe.show_alert({ message: __("{0} invoices in another currency were left out.", [m.skipped_other_currency]), indicator: "orange" });
			}
			render();
		}

		// ----- allocation -----
		function allocate() {
			const v = d.get_values(true) || {};
			const disc = Math.min(Math.max(flt(v.discount_percent), 0), 100) / 100;
			let budget = v.mode === "Fixed amount (oldest first)" ? flt(v.fixed_amount) : Infinity;
			invoices.forEach((x) => (x.settle = 0));
			for (const x of invoices) {
				if (!x.sel) continue;
				if (budget === Infinity) {
					x.settle = x.outstanding_amount;
					continue;
				}
				if (budget <= 0) break;
				const need = r2(x.outstanding_amount * (1 - disc));
				if (budget >= need) {
					x.settle = x.outstanding_amount;
					budget = r2(budget - need);
				} else {
					x.settle = disc < 1 ? Math.floor((budget / (1 - disc)) * 100) / 100 : 0;
					budget = 0;
				}
			}
			const sel = invoices.filter((x) => x.settle > 0);
			const settle = r2(sel.reduce((s, x) => s + x.settle, 0));
			const discount = r2(sel.reduce((s, x) => s + r2(x.settle * disc), 0));
			return { sel, settle, discount, cash: r2(settle - discount), left: budget === Infinity ? 0 : budget };
		}

		function render() {
			if (!invoices.length) {
				$list.html(`<div class="text-muted" style="padding:12px 0">${__("No unpaid invoices found.")}</div>`);
				return;
			}
			const esc = frappe.utils.escape_html;
			$list.html(`
				<div class="pp-sp-sum" style="display:flex;gap:18px;flex-wrap:wrap;margin:4px 0 8px;font-size:13px"></div>
				<div style="max-height:45vh;overflow:auto;border:1px solid var(--border-color);border-radius:8px">
				<table class="table table-sm" style="margin:0;font-size:12.5px">
					<thead style="position:sticky;top:0;background:var(--fg-color);z-index:1"><tr>
						<th style="width:30px"><input type="checkbox" class="pp-sp-all" checked></th>
						<th>${__("Invoice")}</th><th>${__("Date")}</th><th>${__("Patient")}</th><th>${__("Customer")}</th>
						<th class="text-right">${__("Total")}</th><th class="text-right">${__("Outstanding")}</th><th class="text-right">${__("Pay")}</th>
					</tr></thead>
					<tbody>${invoices
						.map(
							(x, i) => `<tr data-i="${i}">
						<td><input type="checkbox" class="pp-sp-row" ${x.sel ? "checked" : ""}></td>
						<td><a href="/app/sales-invoice/${encodeURIComponent(x.name)}" target="_blank">${esc(x.name)}</a></td>
						<td>${frappe.datetime.str_to_user(x.posting_date)}</td>
						<td>${esc(x.patient_name || x.patient || "")}</td>
						<td>${esc(x.customer_name || x.customer)}</td>
						<td class="text-right">${money(x.grand_total)}</td>
						<td class="text-right">${money(x.outstanding_amount)}</td>
						<td class="text-right pp-sp-pay"></td></tr>`,
						)
						.join("")}</tbody>
				</table></div>`);
			$list.find(".pp-sp-all").on("change", function () {
				invoices.forEach((x) => (x.sel = this.checked));
				$list.find(".pp-sp-row").prop("checked", this.checked);
				paint();
			});
			$list.on("change", ".pp-sp-row", function () {
				invoices[+this.closest("tr").getAttribute("data-i")].sel = this.checked;
				paint();
			});
			paint();
		}

		function paint() {
			if (!invoices.length) return;
			const a = allocate();
			$list.find("tbody tr").each(function () {
				const x = invoices[+this.getAttribute("data-i")];
				const partly = x.settle > 0 && x.settle < x.outstanding_amount;
				this.querySelector(".pp-sp-pay").innerHTML = x.settle
					? `${money(x.settle)}${partly ? ` <span class="indicator-pill orange">${__("Part")}</span>` : ""}`
					: "";
			});
			const selCount = invoices.filter((x) => x.sel).length;
			$list.find(".pp-sp-sum").html(`
				<span>${__("Invoices")}: <b>${a.sel.length}</b> / ${selCount} ${__("selected")}</span>
				<span>${__("Cleared on invoices")}: <b>${money(a.settle)}</b></span>
				<span>${__("Discount")}: <b>${money(a.discount)}</b></span>
				<span>${__("Cash / Bank")}: <b>${money(a.cash)}</b></span>
				${a.left > 0 ? `<span class="text-warning">${__("Not used")}: <b>${money(a.left)}</b></span>` : ""}`);
		}

		async function create() {
			const v = d.get_values();
			if (!v) return;
			if (!invoices.length) return frappe.msgprint(__("Load the invoices first."));
			const a = allocate();
			if (!a.sel.length) return frappe.msgprint(__("Nothing to pay."));
			if (flt(v.discount_percent) > 0 && !v.write_off_account) return frappe.msgprint(__("Select the Discount (Write Off) Account."));
			const msg = __("Create a Journal Entry for {0} invoices: cleared {1}, discount {2}, received {3}?", [
				a.sel.length,
				money(a.settle),
				money(a.discount),
				money(a.cash),
			]);
			frappe.confirm(msg, async () => {
				const r = await frappe.call({
					method: API + "create_sponsor_journal_entry",
					args: {
						company,
						invoices: a.sel.map((x) => ({ name: x.name, settle: x.settle })),
						values: v,
					},
					freeze: true,
					freeze_message: __("Creating Journal Entry..."),
				});
				const m = r.message || {};
				d.hide();
				if (m.queued) {
					frappe.msgprint(
						__("{0} invoices: the Journal Entry is being created in the background. You will get a message when it is ready.", [m.count]),
					);
				} else if (m.name) {
					frappe.set_route("Form", "Journal Entry", m.name);
				}
			});
		}

		d.show();
	}
})();
