# Inpatient Diagnosis History — Install & Usage

A custom **Frappe Script Report** under the **Patient Patch** app
(`patient_patch.patient_patch.report.inpatient_diagnosis_history`)
for ERPNext Healthcare. It lists **Inpatient Records** for a configurable
period and dimension set, with a rich dashboard, printable A4-landscape
report, and one-click AI summary for a single patient.

Companion to the **Outpatient Patient Diagnosis History** report.

---

## 1. Files in this drop

```
patient_patch/patient_patch/report/
└── inpatient_diagnosis_history/
    ├── __init__.py
    ├── inpatient_diagnosis_history.json     # Report doctype
    ├── inpatient_diagnosis_history.py       # Server-side
    ├── inpatient_diagnosis_history.js       # Client-side
    └── INSTALL.md                           # This file
patient_patch/patient_patch/report/__init__.py
patient_patch/patient_patch/patches/__init__.py
```

Drop into your existing `patient_patch` app. Module is **`Patient Patch`**
to match `modules.txt`.

---

## 2. Install

```bash
cd /path/to/frappe-bench
# Copy files preserving structure above.
bench --site <yoursite> migrate
bench --site <yoursite> clear-cache
bench restart
```

Access via **Reports → Inpatient Diagnosis History**, or:

```
/app/query-report/Inpatient Diagnosis History
```

---

## 3. Filters

| Filter | Type | Notes |
|---|---|---|
| **From Date** *(required)* | Date | Defaults to one month ago |
| **To Date** *(required)* | Date | Defaults to today |
| **Date Basis** | Select | `Admission Date` *(default)* / `Discharge Date` / `Scheduled Date`. Controls which datetime the From/To window applies to. |
| **Status** | MultiSelectList | `Admission Scheduled`, `Admitted`, `Discharge Scheduled`, `Discharged` *(default)*, `Cancelled`. **Default is Discharged.** |
| **Primary Doctor** | Link → `Healthcare Practitioner` | Attending physician on admission |
| **Discharge Doctor** | Link → `Healthcare Practitioner` | Physician who signed the discharge |
| **Patient** | Link → `Patient` | Filters to one patient. Enables the AI Summary button. |
| **Medical Department** | Link → `Medical Department` | e.g. PEDIATRIC, INTERNAL |
| **Diagnosis** | Link → `Diagnosis` | Matches admission diagnosis **or** discharge diagnosis child rows |
| **Discharge Condition** | Select | Improved / Same / Deteriorated / Deceased / Referred / Cured |
| **City** | Link → `Address` | `Patient.custom_city` is a Link to Address; the picked Address ID is compared directly. Print chip shows the resolved city label. |
| **Age Groups** | MultiSelectList | `0–12 mo` *(babies)*, `1–5 yr`, `6–17 yr`, `18–30 yr`, `31–45 yr`, `46–60 yr`, `60+` |
| **Sex** | Select | Male / Female / Other / Prefer not to say |
| **Min LOS (days)** | Float | Filter out stays shorter than this |
| **Max LOS (days)** | Float | Filter out stays longer than this |
| **Group By** | Select | Day / Month / Year for trend charts |

---

## 4. Columns (one row per Inpatient Record)

Inpatient #, Status *(colour-coded)*, Admitted, Discharged, LOS (days) *(colour-coded ≥11 amber, ≥21 red)*, Patient ID, Patient Name, Age *(babies highlighted)*, Sex, City, Department, Primary Doctor, Discharge Doctor, Admission Diagnosis, Discharge Diagnosis, Chief Complaints, Discharge Condition, Room(s), Unbilled *(red if >0)*.

---

## 5. Toolbar buttons

### Download Report
Builds a polished **A4 landscape** HTML report on the server and opens it in
a new tab. Auto-triggers `window.print()`. Contains:

- brand header (company from Global Defaults)
- active-filter chips (period, date basis, status, department, etc.)
- 6 KPI cards: Total Admissions, Discharged, Currently Admitted, Avg LOS, 30-day Readmissions, Total Unbilled
- five panels: Top Discharge Diagnoses, Top Primary Doctors, Length of Stay, Discharge Conditions, Departments
- detail table with one row per inpatient record
- print-safe: no cards splitting mid-page, table header repeats per page

### Get AI Summary  *(visible only when a single Patient is selected)*
Calls the OpenAI Responses API (same key/path as `clinical_intel_ai.py`) with a
compact, factual context built from that patient's inpatient stays in the
selected date window. Returns a short bullet summary covering stays, chief
complaints, admission diagnosis, procedures/labs, discharge diagnosis,
prescriptions, discharge condition, follow-up, and overall trajectory.

Hidden unless exactly one patient is selected in the filter.

---

## 6. Dashboard (rendered above the table)

- **Header strip**: status pills, period, total admissions, unique patients, avg LOS, 30-day readmissions, total unbilled
- **Admissions vs Discharges** trend line (Day/Month/Year per Group By)
- **Sex Distribution** donut
- **Length of Stay Distribution** bar (`< 1 day`, `1–2 d`, `3–5 d`, `6–10 d`, `11–20 d`, `21+ d`)
- **Age Groups** bar
- **Top Discharge Diagnoses** bar
- **Discharge Conditions** donut
- **Rankings**: Top Discharge Diagnoses (with patients/adm/%), Top Primary Doctors, Top Departments, Discharge Conditions, Top Rooms/Beds
- **Doctors — Unique Patients (Top 10)** full-width bar

---

## 7. AI key configuration

Same as the outpatient report (in priority order):

1. `Healthcare Settings → custom_openai_api_key`
2. `site_config.json → openai_api_key`
3. `OPENAI_API_KEY` environment variable

---

## 8. Field & schema compatibility (defensive)

`_resolve_schema()` verifies each optional field exists in **both** DocType
meta and the actual DB column (via `frappe.db.has_column`). This prevents
"Unknown column" crashes on sites where a custom field was declared but
never actually materialised in the database.

| Logical field | Tries (in order) |
|---|---|
| Patient city | `custom_city`, `city` |
| IP discharge diagnosis child | `custom_diagnosis_on_discharge`, `diagnosis_on_discharge` |
| IP discharge medication child | `custom_discharge_medication`, `discharge_medication` |
| IP chief complaint child | `chief_complaint`, `custom_chief_complaint` |
| IP discharge condition | `custom_discharge_condition`, `discharge_condition` |

---

## 9. Whitelisted endpoints

Namespaced under
`patient_patch.patient_patch.report.inpatient_diagnosis_history.inpatient_diagnosis_history`:

| Method | Purpose |
|---|---|
| `get_print_html` | Returns the standalone A4-landscape HTML report |
| `generate_inpatient_period_summary` | Returns the AI bullet summary for one patient |

---

## 10. Roles

- System Manager
- Healthcare Administrator
- Physician
- Healthcare Practitioner
- Nursing User

---

## 11. Notes on data model

The Inpatient Record uses two diagnosis child tables — the standard
`diagnosis` (admission) plus this app's `custom_diagnosis_on_discharge`.
The report shows both columns and the Diagnosis filter matches either.

Length of stay is computed from `admitted_datetime` and `discharge_datetime`;
for currently-admitted patients it uses `NOW()` instead. Purely scheduled
records (no admission yet) have no LOS.

30-day readmissions = same patient admitted more than once in the window
with any two consecutive admissions ≤30 days apart.
