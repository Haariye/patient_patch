// Lab tests as tick boxes on Patient Encounter (Healthcare Settings > Lab Test Entry = "Checkbox").
// Ticking adds / removes rows in the normal "lab_test_prescription" table, so everything
// downstream (service requests, billing, Lab Tests) works exactly as with the table.
(function () {
	const TABLE = "lab_test_prescription";
	const API = "patient_patch.patient_patch.lab_checkbox.get_lab_checkbox_setup";
	let setup = null;
	let setupAt = 0;

	const CSS = `
	.pp-lab-cb-on > :not(.pp-lab-cb){display:none !important}
	.pp-lab-cb{margin-top:4px}
	.pp-lab-cb .pp-top{display:flex;gap:8px;align-items:center;margin-bottom:8px;flex-wrap:wrap}
	.pp-lab-cb .pp-top input{flex:1 1 220px;height:30px;border:1px solid var(--border-color);border-radius:6px;padding:0 8px;font-size:12px;background:var(--control-bg)}
	.pp-lab-cb .pp-count{font-size:12px;color:var(--text-muted);white-space:nowrap}
	.pp-lab-cb .pp-sec{border:1px solid var(--border-color);border-radius:8px;padding:10px 12px;margin-bottom:8px}
	.pp-lab-cb .pp-sec-title{font-weight:700;font-size:12px;text-transform:uppercase;color:var(--heading-color);margin-bottom:6px}
	.pp-lab-cb .pp-grid{display:grid;gap:0 18px;align-items:start}
	.pp-lab-cb .pp-col{min-width:0}
	.pp-lab-cb .pp-more-btn{display:flex;align-items:center;gap:6px;width:100%;justify-content:center;border:1px dashed var(--border-color);background:var(--control-bg);border-radius:8px;padding:6px;font-size:12.5px;font-weight:600;color:var(--text-color);cursor:pointer;margin-bottom:8px}
	.pp-lab-cb .pp-more-btn:hover{border-color:var(--primary);color:var(--primary)}
	.pp-lab-cb .pp-more .pp-sec{max-height:60vh;overflow:auto}
	.pp-lab-cb .pp-dept{margin-bottom:10px}
	.pp-lab-cb .pp-empty{color:var(--text-muted);font-size:12px;text-align:center;padding:8px}
	.pp-lab-cb .pp-dept h6{font-weight:700;font-size:12px;text-transform:uppercase;margin:0 0 4px;border-bottom:1px solid var(--border-color);padding-bottom:2px;color:var(--heading-color)}
	.pp-lab-cb label.pp-t{display:flex;gap:6px;align-items:flex-start;font-size:12.5px;margin:0;padding:1px 0;cursor:pointer;line-height:1.35}
	.pp-lab-cb label.pp-t input{margin-top:2px;flex:none}
	.pp-lab-cb label.pp-t.on{font-weight:600;color:var(--primary)}
	.pp-lab-cb.ro label.pp-t{cursor:default}
	.pp-lab-cb .pp-extra{font-size:12px;margin-top:6px;color:var(--text-muted)}
	.pp-lab-cb .pp-cmt{display:none;margin-left:4px;cursor:pointer;color:var(--text-muted);vertical-align:middle;line-height:1}
	.pp-lab-cb label.pp-t.on .pp-cmt{display:inline-block}
	.pp-lab-cb .pp-cmt.has{color:var(--primary)}
	.pp-lab-cb .pp-cmt:hover{color:var(--primary)}
	`;

	function addCss() {
		if (document.getElementById("pp-lab-cb-css")) return;
		const st = document.createElement("style");
		st.id = "pp-lab-cb-css";
		st.textContent = CSS;
		document.head.appendChild(st);
	}

	async function getSetup() {
		if (setup && Date.now() - setupAt < 60000) return setup;
		const r = await frappe.call({ method: API });
		setup = (r && r.message) || { mode: "Child Table" };
		setupAt = Date.now();
		return setup;
	}

	const field = (frm) => frm.fields_dict && frm.fields_dict[TABLE];
	const rows = (frm) => frm.doc[TABLE] || [];

	function editable(frm) {
		if (frm.doc.docstatus === 0) return frm.has_perm("write");
		if (frm.doc.docstatus === 1) {
			const df = frappe.meta.get_docfield(frm.doctype, TABLE, frm.doc.name);
			return !!(df && df.allow_on_submit);
		}
		return false;
	}

	function teardown(frm) {
		const f = field(frm);
		if (!f) return;
		f.$wrapper.removeClass("pp-lab-cb-on");
		f.$wrapper.find(".pp-lab-cb").remove();
	}

	async function render(frm) {
		const f = field(frm);
		if (!f) return;
		const s = await getSetup();
		if (s.mode !== "Checkbox") {
			teardown(frm);
			return;
		}
		addCss();
		wrapGridRefresh(frm);

		const esc = frappe.utils.escape_html;
		const ro = !editable(frm);
		const commonCodes = new Set((s.common || []).map((t) => t.code));
		const total = (s.groups || []).reduce((n, g) => n + g.tests.length, 0);
		const html = `
			<div class="pp-lab-cb${ro ? " ro" : ""}">
				<div class="pp-top">
					<input type="text" class="pp-find" placeholder="${__("Find lab test")}">
					<span class="pp-count"></span>
				</div>
				<div class="pp-common"></div>
				<button type="button" class="pp-more-btn"></button>
				<div class="pp-more" style="display:none"></div>
				<div class="pp-extra"></div>
			</div>`;

		f.$wrapper.find(".pp-lab-cb").remove();
		f.$wrapper.addClass("pp-lab-cb-on").append(html);
		const $box = f.$wrapper.find(".pp-lab-cb");
		// keep the table's own paste / key handlers away from this box
		$box.on("paste keydown keyup", (e) => e.stopPropagation());

		const testHtml = (t) =>
			`<label class="pp-t" data-code="${esc(t.code)}"><input type="checkbox" ${ro ? "disabled" : ""}> <span>${esc(
				t.label,
			)}<a class="pp-cmt" title="${__("Comment")}">${frappe.utils.icon("es-line-chat-alt", "xs")}</a></span></label>`;

		const nCols = () => {
			const w = $box.width() || 900;
			return w >= 900 ? 4 : w >= 600 ? 3 : 2;
		};

		// split items into n columns of (almost) equal height, filling top-to-bottom
		const gridHtml = (cols) =>
			`<div class="pp-grid" style="grid-template-columns:repeat(${cols.length},minmax(0,1fr))">${cols
				.map((c) => `<div class="pp-col">${c}</div>`)
				.join("")}</div>`;

		function balanceTests(tests, n) {
			const per = Math.ceil(tests.length / n) || 1;
			const cols = [];
			for (let i = 0; i < n; i++) cols.push(tests.slice(i * per, (i + 1) * per).map(testHtml).join(""));
			return cols;
		}

		function balanceDepts(groups, n) {
			// header counts as 2 lines; a department may continue in the next column ("cont.")
			const lines = groups.reduce((x, g) => x + 2 + g.tests.length, 0);
			const target = Math.ceil(lines / n);
			const cols = Array.from({ length: n }, () => []);
			let c = 0;
			let used = 0;
			groups.forEach((g) => {
				let i = 0;
				let first = true;
				while (i < g.tests.length) {
					if (c < n - 1 && used >= target) {
						c++;
						used = 0;
					}
					let room = c === n - 1 ? Infinity : target - used - 2;
					if (room < 2 && c < n - 1) {
						// not enough room for a header + 2 tests: start in the next column
						c++;
						used = 0;
						room = c === n - 1 ? Infinity : target - 2;
					}
					const chunk = g.tests.slice(i, i + Math.max(room, 1));
					cols[c].push(
						`<div class="pp-dept"><h6>${esc(g.department)}${first ? "" : ` <small>(${__("cont.")})</small>`}</h6>${chunk
							.map(testHtml)
							.join("")}</div>`,
					);
					used += 2 + chunk.length;
					i += chunk.length;
					first = false;
				}
			});
			return cols.map((x) => x.join(""));
		}

		let moreOpen = false;
		function paint() {
			const q = ($box.find(".pp-find").val() || "").trim().toLowerCase();
			const match = (t) => !q || (t.label || "").toLowerCase().includes(q) || t.code.toLowerCase().includes(q);
			const n = nCols();

			const common = (s.common || []).filter(match);
			$box.find(".pp-common").html(
				common.length
					? `<div class="pp-sec"><div class="pp-sec-title">${__("Common Tests")}</div>${gridHtml(balanceTests(common, n))}</div>`
					: "",
			);

			const groups = (s.groups || [])
				.map((g) => ({ department: g.department, tests: g.tests.filter(match) }))
				.filter((g) => g.tests.length);
			const shown = groups.reduce((x, g) => x + g.tests.length, 0);
			const open = moreOpen || !!q;
			$box.find(".pp-more-btn")
				.toggle(!q)
				.html(`${open ? "▴" : "▾"} ${open ? __("Hide tests") : __("More tests")} (${total})`);
			$box.find(".pp-more")
				.toggle(open)
				.html(
					open
						? shown
							? `<div class="pp-sec">${gridHtml(balanceDepts(groups, n))}</div>`
							: `<div class="pp-empty">${__("No lab test found")}</div>`
						: "",
				);
			syncTicks(frm);
		}

		// open "More tests" if a ticked test is not in Common Tests
		moreOpen = rows(frm).some((r) => r.lab_test_code && !commonCodes.has(r.lab_test_code));
		$box.on("click", ".pp-more-btn", (e) => {
			e.preventDefault();
			moreOpen = !moreOpen;
			paint();
		});
		let typing;
		$box.on("input", ".pp-find", () => {
			clearTimeout(typing);
			typing = setTimeout(paint, 150);
		});
		let lastCols = 0;
		const onResize = frappe.utils.debounce(() => {
			if (!document.body.contains($box[0])) return $(window).off("resize", onResize);
			if (nCols() !== lastCols) {
				lastCols = nCols();
				paint();
			}
		}, 200);
		$(window).on("resize", onResize);

		$box.on("click", ".pp-cmt", function (e) {
			// inside a <label>: stop the click from toggling the checkbox
			e.preventDefault();
			e.stopPropagation();
			editComment(frm, this.closest("label.pp-t").getAttribute("data-code"));
		});

		$box.on("change", "label.pp-t input", function (e) {
			e.stopPropagation();
			const code = this.closest("label.pp-t").getAttribute("data-code");
			if (this.checked) addTest(frm, code);
			else removeTest(frm, code, this);
		});

		lastCols = nCols();
		paint();
	}

	function syncTicks(frm) {
		const f = field(frm);
		if (!f) return;
		const $box = f.$wrapper.find(".pp-lab-cb");
		if (!$box.length) return;
		const chosen = new Set(rows(frm).map((r) => r.lab_test_code).filter(Boolean));
		const shown = new Set();
		const comments = {};
		rows(frm).forEach((r) => {
			if (r.lab_test_code && r.lab_test_comment) comments[r.lab_test_code] = r.lab_test_comment;
		});
		((setup && setup.groups) || []).forEach((g) => g.tests.forEach((t) => shown.add(t.code)));
		$box.find("label.pp-t").each(function () {
			const code = this.getAttribute("data-code");
			const on = chosen.has(code);
			this.classList.toggle("on", on);
			this.querySelector("input").checked = on;
			const c = this.querySelector(".pp-cmt");
			if (c) {
				c.classList.toggle("has", !!comments[code]);
				c.title = comments[code] || __("Add comment");
			}
		});
		$box.find(".pp-count").text(__("{0} selected", [chosen.size]));
		// rows the grid cannot show (e.g. disabled / non-billable template, observation rows)
		const extra = rows(frm)
			.filter((r) => !r.lab_test_code || !shown.has(r.lab_test_code))
			.map((r) => r.lab_test_name || r.lab_test_code || r.observation_template)
			.filter(Boolean);
		$box.find(".pp-extra").html(
			extra.length ? `${__("Also ordered")}: ${extra.map(frappe.utils.escape_html).join(", ")}` : "",
		);
	}

	function commentEditable(frm) {
		if (!editable(frm)) return false;
		if (frm.doc.docstatus === 0) return true;
		const df = frappe.meta.get_docfield("Lab Prescription", "lab_test_comment", frm.doc.name);
		return !!(df && df.allow_on_submit);
	}

	function editComment(frm, code) {
		const row = rows(frm).find((r) => r.lab_test_code === code);
		if (!row) return;
		const can = commentEditable(frm);
		const d = new frappe.ui.Dialog({
			title: __("Comment") + ": " + (row.lab_test_name || code),
			fields: [
				{
					fieldname: "comment",
					fieldtype: "Small Text",
					label: __("Lab Test Comment"),
					default: row.lab_test_comment || "",
					read_only: can ? 0 : 1,
				},
			],
			primary_action_label: can ? __("Save") : __("Close"),
			primary_action(v) {
				if (can) {
					const val = (v.comment || "").trim();
					if (val !== (row.lab_test_comment || "")) {
						frappe.model.set_value(row.doctype, row.name, "lab_test_comment", val);
						frm.dirty();
						syncTicks(frm);
					}
				}
				d.hide();
			},
		});
		d.show();
	}

	function addTest(frm, code) {
		if (rows(frm).some((r) => r.lab_test_code === code)) return syncTicks(frm);
		const row = frm.add_child(TABLE);
		frappe.model.set_value(row.doctype, row.name, "lab_test_code", code);
		frm.refresh_field(TABLE);
		frm.dirty();
	}

	function removeTest(frm, code, input) {
		const hits = rows(frm).filter((r) => r.lab_test_code === code);
		if (!hits.length) return syncTicks(frm);
		const doRemove = () => {
			const grid = field(frm).grid;
			hits.forEach((r) => {
				const gr = grid && grid.grid_rows_by_docname && grid.grid_rows_by_docname[r.name];
				if (gr) gr.remove();
				else frappe.model.clear_doc(r.doctype, r.name);
			});
			frm.refresh_field(TABLE);
			frm.dirty();
		};
		if (hits.some((r) => r.invoiced || r.lab_test_created)) {
			input.checked = true;
			syncTicks(frm);
			frappe.msgprint(__("This lab test is already invoiced or in the lab. It cannot be removed."));
		} else {
			doRemove();
		}
	}

	// keep ticks right whenever anything (other scripts, order sets) refreshes the table
	function wrapGridRefresh(frm) {
		const grid = field(frm) && field(frm).grid;
		if (!grid || grid.__pp_wrapped) return;
		const orig = grid.refresh;
		grid.refresh = function () {
			const out = orig.apply(this, arguments);
			syncTicks(frm);
			return out;
		};
		grid.__pp_wrapped = true;
	}

	frappe.ui.form.on("Patient Encounter", {
		refresh(frm) {
			render(frm);
		},
		lab_test_prescription_add(frm) {
			syncTicks(frm);
		},
		lab_test_prescription_remove(frm) {
			syncTicks(frm);
		},
	});

	frappe.ui.form.on("Lab Prescription", {
		lab_test_code(frm) {
			syncTicks(frm);
		},
	});
})();
