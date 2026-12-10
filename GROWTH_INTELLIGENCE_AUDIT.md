# Growth Intelligence: architecture audit and feasibility (Phases 1-3)

Status: **audit only. No application code was changed.** Date of audit: 11 Nov 2026.
Source file inspected: `Calling Sheet.ods` (file dated 22 Oct 2026), read from a scratch copy. It was not copied into the repository
(it holds operator names, mobile numbers and emails; keep it out of git). The Google Sheets URL in the brief was left as a placeholder.

## 1. What already exists

| Area | Finding |
|---|---|
| Diagnosis | **Rule-based, no AI** (`server/diagnosis.py`, agent-side checks). Nothing in diagnosis calls Nemotron or Claude. |
| Nemotron | Only an **optional provider for the email-drafting assistant** (`server/campaigns/ai/nvidia.py`, switched by `CAMPAIGN_AI_PROVIDER=nvidia`). Used nowhere else. |
| Claude | **Already built in** as the default provider: `anthropic==2.3.0`, model `claude-opus-5-5`, key from `ANTHROPIC_API_KEY` (server environment only). Includes privacy scrubbing (`redaction.py`), reply validation, telemetry, a 56-case golden test set and an "AI quality" page. |
| Diagnosis Outcomes | Live (`learning.py`, `routes_learning.py`). Records and describes only. |
| Growth Platform | Already merged into the dashboard at `/growth` (`server/growth_platform/`): targeting, 8-touch drip (days 1, 3, 6, 9, 12, 16, 20, 24), order page. Storage is `csps.json` + `state.json` files, **not SQLite**. |
| Calling Sheet importer | `growth_platform/import_calling_sheet.py` already reads the "Calling Sheet New" tab (commission, transactions, mATM, passbook, login days, statuses). It reads only a subset and does **not** read income bracket, growth/degrow labels, slab, targets, achievements or calling status. |
| Eligibility rules | In `growth_platform/core/config.py`: affordability bands by latest full-month commission: STRONG >= 15,000, MID >= 5,000, LOW >= 1,000, REVIVE below. `BLOCKED_FOR`: MATM blocked for REVIVE; PRINTER (Rs 38,350) blocked for REVIVE and LOW. Matches your stated rules. |
| Festival email eligibility | `campaigns/eligibility.py`: active, valid email, not suppressed, device gap verified. Separate from the drip. |
| Device Monitor DB | 31 tables. **No transaction, commission or income tables.** Join key available: `csps.csp_id`; `terminal_registry` has terminal ID and LHO (empty until imported). |

## 2. Findings that change the plan

1. **"Replace Nemotron" is mostly configuration.** Unset `CAMPAIGN_AI_PROVIDER`, set `ANTHROPIC_API_KEY`. I could not see the server `.env`, so which provider is live now is unconfirmed.
2. **Claude subscription cannot be the production engine.** Per Anthropic's current docs, subscription OAuth login is for Claude Code and Anthropic's own apps; anything running as a service should use a Console API key or a supported cloud provider ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [authentication](https://code.claude.com/docs/en/authentication)). The repo already uses the API-key pattern. Keep Claude Code CLI for development only.
3. **The existing sheet importer relies on "Anyone with the link can view"** (public export URL, sheet ID hard-coded in the file). That contradicts the requirement to keep the sheet private. It should be replaced by a read-only Google service account.
4. **The importer would fail on this file.** It looks for a header `CSP Code` and for the current month's columns (today = Nov 2026 -> "October'26"). This file has `CSP ID` and covers July-September. Either the live sheet changed layout or the file is older; the importer fails loudly by design.
5. **The file is stale.** Last login date in it is 2 Sep 2026; call-log columns end 3 Sep. September is a partial month (about 2-3 days).
6. **No time overlap with diagnosis history yet.** Diagnosis outcomes only exist since agent 2.3.0 (Oct-Nov 2026). The sheet's business data ends early Sep. Correlation is impossible until the live sheet is refreshed.
7. **Coverage gap.** The sheet has 535 CSPs; the monitor has about 53 agent installs and 13 PCs reporting outcomes. Diagnosis-to-business correlation can only cover that subset. Overlap of CSP IDs is **not verified** (needs a CSP-code list from the production database).
8. **Data is monthly only.** No daily transactions, no failed-transaction counts, no transaction value, no terminal ID. So: no 30/60/90-day windows, no confirmed failure analysis, and before/during/after comparisons are monthly at best. Anything stronger must be labelled "suspected".
9. **The +/-2 day drip exclusion is not in the code.** It remains a proposal, not an approved rule.
10. **"mATM deduction" tabs are not per-transaction deductions.** They show Rs 8,500 deductions with refund dates, which looks like device-cost recovery. There is no gross vs net commission data in the file.

## 3. Tab purposes (verified)

| Tab | Rows x cols | Purpose | Use for analytics |
|---|---|---|---|
| Calling Sheet New | 537 x 284 | CSP master + monthly metrics + targets + call log. Values only, no formulas. | **Primary** |
| Slab | 8 x 6 | Incentive per unit by scheme and slab (Slab-1 to Super Slab), monthly extra incentive (Rs 1,200 to 5,000), avg-balance commission rate 0.85-1.0. **Thresholds to qualify are not in the tab.** | Reference; needs thresholds |
| Amit Sheet | 436 x 14 | Support log (issue type, productivity type, status) + mATM injection/dispatch | Useful operational enrichment |
| Team wise calling Summary | 290 x 38 | Team call counts per day since Jan 2026 (has formulas) | Team-level only, not CSP-level |
| Team KPI | 28 x 21 | RM portfolio summary (formulas). Totals (183/176/158) differ from main sheet (191/180/164): based on an earlier month | Benchmarks, with date caveat |
| Sheet75 | 2 x 2 | Two incentive values (PMSBY 9, APY 5), unlabelled | Not usable without clarification |
| mATM deduction | 21 x 7 | Device deduction and refund tracking | Not commission data |
| GPS Dongle Status | 1000 x 28 | GPS deployment; commission is **Feb'25**; contains `#REF!`/`#NAME?` errors from a missing lookup sheet | Not reliable as is |
| mATM deducted data | 49 x 6 | CSP-wise Rs 8,500 deductions and refund remarks | Same as above |
| RBO 2 Ludhiana | 11 x 11 | 10-CSP subset with July PMSBY counts | Regional subset |
| Recently Deleted | 30 x 106 | Deleted CSPs (remark "Deleted") | Exclude from active analysis |
| Updating Sheet | 206 x 9 | AI coaching messages to CSPs (header says "Employee ID" but holds CSP IDs). Status "Demo Sent", 24 Jul 2026 | Message history; contains names and mobiles |

## 4. Main-sheet data dictionary (key fields)

Header row is the 2nd row; row 1 holds merged group labels that are **offset** from the column headers (for example the "Targets Aug 2026" group label sits at column 81 while its first column, "mATM Transaction Monthly", is at 80). Never map by position.

| Field (header text) | Meaning (as established) | Type | Quality notes |
|---|---|---|---|
| CSP ID | Operator code, `1A######` | text | 535 unique, 0 duplicates; 2 blank rows and 1 text row to skip |
| CSP Category | Basic / Silver / Bronze / Gold (Diamond appears in Team KPI) | text | 8 blank |
| Relationship Manager, Circle (LHO), District, State | Hierarchy | text | 2 blank. 3 RMs; LHOs include Patna, Chandigarh, Lucknow, New Delhi |
| Terminal Status | Active 492 / Inactive 44 | text | |
| Inactivity Days Aug'26 / Sep'26 | Text such as "3 Days inactive", "No transaction data" | text | needs parsing; 29 "No transaction data" |
| Total Transaction Count Jul/Aug/Sep'26 | All-service transactions per month | number | Sep partial (max 361). Exact scope of "total" not stated |
| mATM Transaction Count Jul/Aug/Sep'26 | mATM transactions | number | 340 of 536 are zero in July; Sep partial |
| mATM Status (Yes/No) | Has mATM | text | 520 filled; Yes 299 |
| MTD / FTD Passbook printing count | Month-to-date / for-the-day prints | number | most zero; Sep partial |
| Passbook Printer Status | Has printer | text | 520 filled; Yes 113 |
| Total Login Day (Aug'26, Sep'26) | Days logged in | number | Aug max 31; Sep max 2 |
| CSP Commission Apr'26-Aug'26 | Monthly commission in rupees | number | A few cells are text with Indian grouping ("1,00,390.77") and need parsing. Gross vs net not stated |
| "Sep'26 Target" (commission block) | Target | number | Totals identical to Aug: looks copied. Confirm |
| CSP Income bracket Apr-Jul | Bands such as "Rs 10K-25K" | text | Derived label |
| Growth/Degrowth from last month Apr-Jul | Grow / Degrow / Stable | text | **Definition unknown**, values pasted (no formula). Must be recomputed and compared before reuse |
| Growth Streak, CSP Score | Streak and score | number | **Definition unknown** |
| Total Accounts / Total Balance / Avg Balance | Account base | number / text with Rs | Total Balance looks rounded; 54 blank |
| Slab (Jul, Aug, Sep'26) | CSP's achieved slab | text | Computed outside the file. Sep is all "No Slab" (partial month) |
| Targets / MTD / FTD achievement groups | Scheme targets and achievement (ReKYC, PMJJBY, PMSBY, PMJDY, APY, passbook, DFS slab, inoperative, leads, RD, FD) | number | Sep has no mATM target column |
| Calling Status / Type / Count / Owner / Remarks per day | Daily call log, 3 Aug to 3 Sep | text | Mostly empty; "Calling Count" summary columns are empty |
| Eligiblity, Handheld Device, mATM Inactive Reason, Avg Balance Comm. | Present as headers | - | **Entirely empty** |

## 5. Data not available (needed for the full vision)

* Daily or weekly transaction counts, failed vs successful transactions, transaction value.
* Terminal ID per CSP (needed to use the LHO terminal mapping).
* Gross commission, deductions, refunds and net commission as separate fields.
* Slab qualification thresholds.
* The definition of growth/degrowth, streak, score and income bracket.
* Fresh data after early September.
* A production CSP-code list (or access to it) to measure overlap with agent installs.

## 6. Architecture changes needed

1. **Provider:** set the AI provider to Anthropic by configuration. Remove `nvidia.py` only after you confirm nobody uses it.
2. **Secure sheet access:** Google Cloud service account with read-only scope on that one sheet (shared to the service account, never public), key kept as a server secret; or, if Google access is not approved, a scheduled upload with the same validation.
3. **Ingestion tables in SQLite:** snapshot header (time, source, row count, status, hash), per-CSP monthly metrics keyed by (csp_code, month, snapshot), sync log. Header-text resolver with a stored data dictionary; fail loudly on unknown layouts.
4. **Analytics module** (pure Python/SQL): month-over-month change, active-day normalisation using login days, slab proximity, flags. Parsing of Indian-grouped numbers and "N Days inactive".
5. **Correlation module** limited to CSPs with agents; evidence levels: confirmed / suspected / correlation / no-device-issue / insufficient data.
6. **Recommendations:** a table with status workflow and audit trail; Claude only writes the explanation from pseudonymised aggregates; eligibility is checked by the **existing** Growth Platform engine (`BLOCKED_FOR`), never re-implemented.
7. **Growth Opportunities** pages in the existing console (sidebar item, CSP profile section), same styling.
8. **Outcome tracking:** baseline and after-period comparison labelled "observed change", not "caused by".

## 7. Recommended sequence

1. Decisions below.
2. AI provider switch + confirm the Anthropic key on the server (small, safe).
3. Secure sheet sync + snapshots + data dictionary + validation (no UI yet).
4. Analytics + Growth Opportunities page using sheet data only (works for all 535 CSPs).
5. CSP profile page; device and diagnosis panel for CSPs with agents.
6. Correlation (needs fresh sheet data overlapping agent history).
7. Recommendations, approval workflow, Claude explanations, Growth Platform eligibility check.
8. Outcome measurement.

## 8. Decisions and inputs needed

1. Is the live sheet still the one in `import_calling_sheet.py`, and will you (or the sheet owner) share it with a read-only service account? Who creates the Google Cloud project?
2. Which provider is running in production now (Anthropic or NVIDIA)? Is an Anthropic Console API key available for the server?
3. Meaning of: Growth/Degrow, Growth Streak, CSP Score, "Sep'26 Target", whether commission is gross or net, and the slab qualification thresholds.
4. Can ops provide daily or weekly mATM transactions with failures (the earlier mATM transaction report idea), and terminal IDs?
5. A list of CSP codes that currently have an agent (codes only), to measure overlap.
6. Is the importer's current layout (CSP Code header, current-month columns) what the live sheet uses today?
7. Confirm the +/-2 day drip exclusion is **not** approved yet.

## 9. Progress log

### Step 1 built: sheet ingestion (11 Nov 2026), not yet deployed

* New: `server/growth_intel/ingest.py` (header-text column finder, group-label disambiguation, validation, snapshots, freshness),
  `server/growth_intel/sources.py` (xlsx and ods readers, bounded and read-only), three tables in `schema.sql`
  (`gi_snapshots`, `gi_csp_profile`, `gi_csp_monthly`), `server/tests/test_growth_intel.py` (15 tests).
* Stores: CSP code, category, RM, LHO, state, district, terminal / mATM / printer / GPS status, total accounts, last login, and five monthly
  metrics (total transactions, mATM transactions, passbook prints, login days, commission). **No names, phones or emails.**
* Behaviour: an unreadable layout raises and is recorded as a failed snapshot, and the previous good snapshot stays in use. Identical content is
  recorded as "unchanged". Blank values are missing (never zero). Partial months are flagged from the newest login date. Freshness is reported;
  data over 35 days old is marked stale.
* Checked against the real reference file (scratch copy only, nothing stored): 534 CSPs read, 3 rows skipped, 16 metric columns found. Column
  totals equal the raw totals once the skipped rows are excluded.
* **Data-quality finding:** the main sheet has two rows with no CSP code, one of them labelled "Other issue", that carry transaction counts
  (July total 617 and 2,523). They are excluded from per-CSP analysis, so per-CSP counts do not add up to the sheet's raw column totals.
* Full server suite: 560 tests pass.
* Still open for this step: the Google Sheets service-account reader, an admin upload route, a sync schedule and an admin screen showing
  data age. These need the decisions in section 8.

### Step 2 built: analytics and the Growth Opportunities pages (11 Nov 2026), not yet deployed

* New: `growth_intel/analytics.py` (trend maths, device context, opportunity rules, overview), `growth_intel/cli.py` (the import tool),
  `routes_growth_intel.py`, `templates/growth_opportunities.html`, `templates/growth_csp.html`, a sidebar entry (administrators only),
  `tests/test_growth_analytics.py` (25 tests with the ingestion tests: 40 in total).
* Pages: `/growth-opportunities` (freshness banner, overview tiles, filters, table, CSV) and `/growth-opportunities/csp/<code>` (operator,
  suggestions with evidence, month-by-month bars, device monitor panel). Admin only; read-only; no message is sent and no offer is made.
* Rules, all deterministic: only complete months are compared; +/-10% is growing/declining; small bases are "too small to judge"; per login
  day when login days exist for both months, otherwise "monthly total" and the row says working days could not be checked; a device issue is
  a "possible link" only if it began on or before the sheet's newest date; missing is never zero; bands reuse the Growth Platform's.
* Opportunity types: Customer Engagement, Device Reliability, Transaction Recovery, Micro-ATM Transaction Growth, Passbook Printing Growth,
  Commission Improvement, Operational Support, Income Growth, Sustain Growth. No hardware pitches and no slab opportunities (thresholds unknown).
* Tried on the reference file (throw-away database): 534 CSPs; transactions growing 73, stable 172, declining or stopped 213; 48 High,
  253 Medium and 86 Low primary suggestions. With no agents in that database, no device links appeared.

#### Importing a sheet on the server (until the Google service account exists)

```
docker compose cp "Calling Sheet.xlsx" app:/tmp/CallingSheet.xlsx
docker compose exec app python -m growth_intel.cli /tmp/CallingSheet.xlsx --dry-run     # check only
docker compose exec app python -m growth_intel.cli /tmp/CallingSheet.xlsx               # store a snapshot
docker compose exec app rm /tmp/CallingSheet.xlsx
```
(`app` is the compose service name; use the name shown by `docker compose ps` if it differs.)

### Change (11 Nov 2026): moved inside Diagnosis Outcomes

The separate "Growth Opportunities" sidebar page was removed at the owner's request. The same content is now a **"Business growth" tab inside
Diagnosis Outcomes** (`/diagnosis-outcomes?view=growth`), next to the original "Problems" view, which is unchanged.

* Administrators only. A read-only RM / DC account that asks for the tab gets the normal Problems page; the CSV and per-CSP pages return 403 for them.
* Addresses: tab `/diagnosis-outcomes?view=growth`, CSV `/diagnosis-outcomes/growth.csv`, per-CSP `/diagnosis-outcomes/growth/<code>`.
  The first address, `/growth-opportunities`, redirects to the tab.
* A PC's own page (`/csp/<code>`) shows a "Business growth for this CSP" link for administrators when the sheet has that CSP.
* New shared module `growth_intel/views.py`; the template is now the partial `templates/growth_tab.html`; `templates/growth_opportunities.html` was deleted.

### AI-written explanations on the Business growth tab (11 Nov 2026), human-run, not automatic

The dashboard never calls a model. An administrator runs three steps; the explanation only rewords the rules' suggestion.

1. Server: `python -m growth_intel.notes_cli export --out /tmp/facts.json` writes the High-priority CSPs as numbers only under opaque
   references (no CSP code, name, phone, email, RM or place).
2. Own PC: `python tools\growth_ai_wording.py facts.json --out notes.json [--limit 2]` asks the signed-in Claude Code CLI to word each one.
   Each answer is checked: every number must come from the facts; promises, forecasts, claimed causes, offers, markup and personal data are
   refused (one retry with the reason, then listed as refused). Refuses to run inside a container.
3. Server: `python -m growth_intel.notes_cli import /tmp/notes.json` re-checks every explanation against the current data and stores the good
   ones in `gi_ai_notes`, tied to the snapshot's content hash. Newer data hides them automatically.

Shown on the tab, the per-CSP page and in the CSV, labelled "AI explanation ... checked automatically". Code: `growth_intel/aiwording.py`,
`growth_intel/notes_cli.py`, `tools/growth_ai_wording.py`, `campaigns/ai/claude_cli.py` (`complete`). The permanent alternative is an API key
on the server, which would replace steps 1 to 3 without changing the page.

### Change (12 Nov 2026): Fleet CSPs only, and "has the agent helped?"

* The Business growth tab, its CSV, the per-CSP page and the AI export now cover **only CSPs on the Fleet page** (a row in `csps`). The other CSPs in the
  sheet are no longer listed; they are used only, as an unnamed group, for the agent-impact comparison below. The tile shows how many Fleet CSPs there
  are and how many are not found in the sheet.
* **Has the agent helped?** (`analytics.impact_*`): for each Fleet CSP, the average of up to 3 complete months before the agent's first month
  (`csps.first_seen`) against every complete month after it. The start month and any incomplete month are left out. The summary compares the
  median change of Fleet CSPs with the median change of the other CSPs over the same months (the other CSPs use the median agent start month); it is shown
  only with at least 5 Fleet and 20 other CSPs with usable figures. It is labelled an observed difference, not proof of cause.
* Today the sheet's last complete month (August) is before the agents started (October), so the page says "Not measurable yet". For agents that started in
  October the first honest answer needs a complete November in the sheet, i.e. an import in early December.
* The 53 AI explanations stay valid: Fleet High-priority CSPs are a subset of them (same sheet content hash).

### Change (12 Nov 2026): the AI writes the suggested action and the explanation (Fable 5.2 through the Claude CLI)

* For every Fleet CSP that has a suggestion, the Claude CLI (run by an administrator on their own PC; `--model claude-fable-5-2` works) writes a **suggested action**
  and an **explanation**, including what the agent comparison shows. CODE still computes every number, the priority, the opportunity category and the agent
  before/after figures; the model cannot change them. Both texts are checked on the PC and again at import (numbers must come from the facts; promises,
  forecasts, claimed causes, offers, markup and personal data are refused). The rules' own sentence stays on the page under "Rules' baseline".
* Facts file format 2 adds an `agent` block (start date, whether it can be measured yet, this CSP's before/after, Fleet-vs-others medians). Old files are refused.
* `gi_ai_notes.action_text` added (migrated automatically on start).
* One-command PC scripts (not tested against the live server): `tools/push_sheet.ps1 <file>` loads a downloaded sheet; `tools/refresh_ai.ps1 [-Model ...] [-Limit n]`
  runs export, write and import. Daily automatic loading of the sheet needs a Google service account (read-only) and is not built yet.

### AI guidance for the four devices (12 Nov 2026): how to resolve problems, and more ways to detect them

Same human-run pattern as the business suggestions (the dashboard never calls a model). Code: `server/guidance.py`, `tools/guidance_ai.py`,
`tools/refresh_guidance.ps1`, table `ai_guidance`, tabs inside Diagnosis Outcomes (administrators only).

1. **How to resolve** each diagnosed problem (Problems tab, "How to resolve (AI)"): `fix_type` is one of vendor_hardware / operator_action / software_fix /
   needs_more_information. A hardware fault is marked "contact the company's vendor", gets at most 3 quick confirming checks and a message to give the vendor,
   and no do-it-yourself repair. The rules' own `category` is enforced: a "hardware" problem must be vendor_hardware, and vendor_hardware is refused for
   software, driver, configuration or consumable problems. Anything else gets 2 to 6 plain-language steps. Steps with commands, links, registry/BIOS changes,
   turning off antivirus or firewall, reinstalling Windows, OTP/password requests, or percentages are refused.
2. **Detection ideas** (new "Detection ideas" tab): 3 to 5 extra read-only checks per device, written knowing what the agent can read and which checks
   it already has (`tools/guidance_ai.py` reads the agent's own check list from `agent/diagnostics.py`). Ideas that read customer data, fingerprint
   data, the screen, or change/delete anything are refused. A person presses Accept or Reject; that only records a decision (who, when, a note).
   Rejected and accepted ideas are kept and not offered again. Nothing changes in any agent until someone builds, signs and releases the check.
3. What leaves the server: problem codes, rule-written descriptions (scrubbed) and aggregate counts. No CSP code, name, phone, email or per-PC evidence.
4. Checked on the PC and again at import. Tried with the real CLI and `claude-fable-5-2` on sample problems: 2 guides and 20 ideas, none refused.

Commands: server `python -m guidance export --out /tmp/guidance_facts.json` and `python -m guidance import /tmp/guidance_result.json`; PC
`powershell -ExecutionPolicy Bypass -File tools\refresh_guidance.ps1 [-Model claude-fable-5-2] [-Limit 2]` does all four steps.
Guidance is English only and visible to administrators only (read-only RM/DC accounts do not see it).
