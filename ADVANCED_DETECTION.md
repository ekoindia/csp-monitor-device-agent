# Advanced device-failure detection (agent 2.4.0 + server)

Scope: Morpho server outages, micro-ATM PeriService, passbook-printer serial/terminal mapping, Epson software health,
PR2 setting / "PRT paper not present", and a fleet-wide Issues view. Everything extends the existing system. No second
monitoring system is added.

## 1. Existing architecture (what this builds on)

```
CSP PC                                   Server (Flask + SQLite, Docker on indev)
agent/device_health.py  Windows scans  ─┐
agent/deep_checks.py    RD service (11100-11120), GPS NMEA
agent/diagnostics.py    services, drivers, event log, printer state, print queue,
                        vendor-software inventory  → findings (code/state/evidence/actions)
agent/reporter.py  ── POST /api/report (X-API-Key per CSP) ──► server/api.py
                                                               ├─ csps (latest device state)
                                                               ├─ diagnosis.store → device_diagnosis + device_issues
                                                               │     (open / refresh / RESOLVE, one OPEN row per code:
                                                               │      no duplicates, resolution detected automatically)
                                                               ├─ software.py → admin-set required versions
                                                               └─ events / incidents
Dashboard: Fleet, CSP detail, Software, Diagnosis outcomes, Updates, Enrollments
```

Things already in place that this work reuses:
* **Issue lifecycle:** `device_issues` has one OPEN row per (CSP, device, code). It is refreshed on every report and
  RESOLVED once a check passes. That covers "no duplicate alerts" and "detect resolution".
* **Approved versions:** `software_requirements` holds them centrally. An admin edits them on the Software page, and
  every CSP is re-judged without an agent update.
* **Vendor-software watcher:** `diagnostics.WATCHED_SOFTWARE` reports installed / version / running / crash events
  (Application log 1000/1002). Service rules turn "stopped" and "crash events 7031/7034" into findings, with an
  operator-approved "Start it now".
* **Morpho RD READY / NOT READY:** read on every check and sent in the biometric status text. It was deliberately
  never treated as a fault on its own.
* **Workflow impact map:** `impact_map.py` gives potential impact only. It is never "confirmed" without outcome data.

## 2. Feasibility, per requested capability

| # | Capability | Detected directly | Needs logs | Needs driver/API | Needs central data | Not possible today (why) |
|---|---|---|---|---|---|---|
| 1 | Morpho outage | Per-CSP RD READY / NOT READY + time of change (already reported) | - | Morpho server health endpoint: none known | Fleet-wide correlation (server) | Confirming the Morpho server itself is down: no public status endpoint. So it is always labelled **Possible** outage. |
| 2 | PeriService version / running / crashes | Windows service state, the service program's file version, installed-programs entry, SCM crash events 7031/7034, Application crash 1000/1002 | PeriService's own log: **location and format unknown** | - | Approved version (Software page) | Correlation with real transaction failures: **no transaction data reaches the server**. Impact is shown as *potential*, never confirmed. |
| 3 | Printer serial ↔ terminal ID | USB serial number from the Windows device instance ID (USB printers only, when the printer exposes one) | - | LHO registry API: **no access/spec yet** | Terminal registry (CSV import now; API adapter ready) | The terminal ID is not known to the agent (the SBI kiosk app's config location is unknown). It comes from the registry import per CSP code. A serial/COM-port printer exposes no serial number. |
| 4 | Epson software health | Installed Epson software + version, Epson Windows services (stopped / crashing), program crashes | Epson utility logs: not standard | - | Which Epson component is *required* (admin sets it on the Software page) | Which exact Epson component drives barcode printing is **not confirmed**. It is watched generically and judged only once an admin activates it. "Barcode failure" cannot be confirmed without the banking app's logs. |
| 5a | PR2 setting | The Windows driver the passbook queue uses (PR2 / Olivetti emulation vs ESC/P2), plus Windows print-failure events | PrintService/Admin log (event 372 etc.) | Printer's *internal* emulation mode: only via Epson's settings utility / vendor SDK | Required emulation (setting, default PR2) | Reading the printer's front-panel emulation setting: Windows does not expose it, and sending raw status commands to the printer could disturb a live passbook print. |
| 5b | PRT paper not present | A print job waiting on the passbook printer with Windows' **paper-out** status (`StatusMask & 0x40`), or the printer's DetectedErrorState 4 while a job waits | - | - | - | A passbook printer with no passbook inserted reports "no paper" while **idle**, which is normal. It is flagged only when a job is actually waiting. |
| 6 | Unified issue record | All findings already carry code, severity, state, evidence, actions, confidence, status, first/last seen | - | - | CSP code, terminal ID, LHO (registry), serial (agent) | - |
| 7 | Transaction impact | - | - | Banking-app / switch transaction data | - | No transaction data is available, so impact is **potential** only. The planned mATM transaction sheet would make it *confirmed*. |

## 3. Implementation plan (module by module)

1. **Morpho outage (server only, works with the agents already deployed):** `server/outage.py`.
   * Each heartbeat derives the RD state (READY / NOT_READY / NO_ANSWER) and stores only *changes* (`rd_state_changes`).
   * It counts scanners that went **READY → NOT READY** inside a window while their agent is **online** and the scanner
     is **present**. Offline agents count as connectivity and are listed separately. Unplugged scanners are an individual
     fault and are not counted.
   * An alert opens only when the count ≥ `outage_min_scanners` **and** the share of monitored scanners ≥ `outage_min_percent`.
   * One OPEN alert at a time (`fleet_alerts`). It is updated, not duplicated, and resolved once enough scanners are
     READY again.
   * Thresholds are admin-editable (`detection_settings`).
2. **PeriService (agent + server):** a new watched program (service / installed-programs / file version / crash events)
   plus service-keyword rules (stopped, crashing, approved "Start it now").
   * The approved version lives on the Software page. It is seeded **inactive**, so nobody is judged until an admin
     enters the real version.
3. **Epson software:** Epson printer driver + Epson software as watched programs on the *printer*. Epson services feed
   the existing stopped/crashing rules, and Epson crash events are watched.
4. **Passbook printer (agent):**
   * Read the USB serial and the Windows driver/port.
   * Report the "PRT paper not present" finding (only with a waiting job).
   * Read Windows print-failure events and classify them.
   * Send printer **facts** to the server.
5. **Mapping + PR2 judgement (server):** `server/printer_checks.py`.
   * The terminal registry is imported as CSV (`csp_id, terminal_id, printer_serial, lho`).
   * An optional read-only LHO API adapter is included. An unreachable API means **cannot verify**, never "mismatch".
   * The required emulation check uses a setting.
6. **Unified issues + dashboard:** a new **Issues** page.
   * Filters: device, CSP, LHO, category, severity, date, status.
   * 8 summary counts, an outage banner, and a detail view per issue.
   * Each issue gains `impact` (confirmed / potential / none) and `device_serial`.
7. **Tests, Hindi text for the new messages, agent version 2.4.0.**

## 4. What is still needed from Eko / SBI / Epson (to finish the parts marked "not possible today")

* **PeriService:** the approved version number, and the location and format of its log file (if it writes one).
* **Epson:** which Epson component the barcode printing needs (its name in Programs and Features / Services).
* **LHO:** the terminal ID ↔ printer serial list (CSV export is enough), or API access with its request/response format.
* **Terminal ID on the PC:** where the SBI kiosk application stores the terminal ID (registry key or config file). The
  agent could then read it itself instead of relying on the import.
* **Transactions:** any feed of failed transactions per CSP (even the ops Google Sheet) to turn *potential* impact
  into *confirmed*.
* **Morpho:** any status/health URL for the Morpho/IDEMIA management server, to upgrade "Possible" to "Confirmed".

---

## 5. What was built (implementation report)

### Files created
| File | Purpose |
|---|---|
| `server/outage.py` | Morpho RD state tracking (changes only) and fleet-wide outage evaluation (open / widen / resolve). Per-CSP finding: *part of an outage* vs *individual scanner*. |
| `server/printer_checks.py` | Terminal registry (CSV import), serial ↔ terminal mapping validation, optional read-only LHO API adapter (`LHO_MAPPING_URL`), PR2 driver check. |
| `server/detection_config.py` | Admin-editable thresholds and the required passbook emulation (validated, audited). |
| `server/routes_issues.py`, `server/templates/issues.html` | **Issues** page: filters, 8 counts, outage panel, per-issue detail, settings, registry import. |
| `agent/tests/test_advanced_detection.py`, `server/tests/test_advanced_detection.py` | 22 + 33 new tests. |

### Files changed
* **Agent:**
  * `deep_checks.py`: reports `rd_state`.
  * `device_health.py`: USB serial of the passbook printer.
  * `diagnostics.py`: paper-out jobs, PrintService log, PR2 / unexplained failures, Epson software, PeriService watch, printer `facts`.
  * `version.py`: now 2.4.0.
* **Server:**
  * `api.py`: RD state → outage evaluation.
  * `diagnosis.py`: server-side findings, `impact`, `device_serial`.
  * `software.py`: PeriService and Epson programs, PeriService messages.
  * `db.py` / `schema.sql`: tables and columns.
  * `app.py`: page registration and banner.
  * `base.html`: nav link and banner.
  * `hindi.py`: Hindi for all new text.

### Detection logic, per issue
| Issue | How it is detected | Finding code(s) |
|---|---|---|
| Morpho outage | ≥ N scanners **and** ≥ P% of online Morpho scanners went READY → NOT READY within W minutes. Agents offline or scanners unplugged are excluded. Never-READY scanners are ignored. | fleet alert + `MORPHO_OUTAGE_SUSPECTED` per CSP |
| Individual scanner | READY earlier, NOT READY > 30 min, no outage open | `RD_NOT_READY_INDIVIDUAL` |
| PeriService outdated | Installed version (service program / installed programs) < approved version (Software page) | `SOFTWARE_OUTDATED_PERISERVICE`, "PeriService Outdated - Installed version: X \| Required version: Y" |
| PeriService crash / stopped | SCM events 7031/7034, auto-start service stopped, Application crash 1000/1002 | `SERVICE_STOPPED:…`, `SERVICE_CRASHING:…`, `SOFTWARE_CRASHED` |
| PeriService compatibility | Outdated **and** crashed in 7 days | `PERISERVICE_COMPAT_SUSPECTED` (confidence *possible*) |
| Printer mapping | Agent's USB serial vs registry / LHO serial for the CSP's terminal ID | `PRINTER_MAPPING_MISSING`, `…_MISMATCH`, `PRINTER_REGISTERED_OTHER_TERMINAL`, `PRINTER_SERIAL_UNREADABLE`, `PRINTER_MAPPING_UNVERIFIED` (LHO down / no terminal ID: low, never "wrong") |
| Epson software | Epson service installed but not running (only when the passbook printer is an Epson; scanner services excluded) | `EPSON_SOFTWARE_NOT_RUNNING`, or `SERVICE_STOPPED:…` (never both) |
| PR2 setting | (a) passbook queue driver is not PR2 / Olivetti (server, configurable); (b) Windows print-failure events mentioning PR2 / emulation | `PASSBOOK_EMULATION_MISMATCH`, `PASSBOOK_PR2_ERROR` |
| PRT paper not present | A job waiting on the passbook printer with Windows paper-out status (bit 0x40) or DetectedErrorState 4. With **no** job waiting it is only a note (normal while idle). | `PASSBOOK_PAPER_NOT_PRESENT` |
| Print failures, cause unknown | ≥ 2 Windows print failures in 24 h with no driver / spooler / state / software finding. If another finding explains them, only a note is added. | `PRINT_FAILURES_UNEXPLAINED` (category *unknown*) |

### Database changes (all additive, applied automatically on start-up)
* **New tables:**
  * `detection_settings`
  * `rd_state_changes`
  * `fleet_alerts`
  * `terminal_registry`
* **New columns:**
  * `csps.biometric_rd_state`
  * `csps.biometric_rd_since`
  * `device_issues.impact`
  * `device_issues.device_serial`

### API changes
* There are no new agent endpoints. `/api/report` accepts the extra optional fields:
  * `biometric.rd_state`
  * `diagnosis.printer.facts`
  * the new software keys
* Older agents keep working unchanged. Outage detection also reads their status text.
* New dashboard routes:
  * `GET /issues` (admin and read-only accounts)
  * `POST /issues/settings` (admin)
  * `POST /issues/registry` (admin)

### Dashboard changes
* An **Issues** item in the sidebar, visible to RMs too.
* A red banner on every page while a possible outage is open.
* The Software page now also lists PeriService and the two Epson items. They start *inactive* until the approved versions are entered.

### Tests (all passing)
* Agent: **420** tests (22 new).
* Server: **524** tests (33 new).
* Scenarios covered:
  * Simultaneous NOT READY.
  * One scanner.
  * Never-READY scanners.
  * Offline CSPs.
  * Changes spread over hours.
  * Alert de-duplication and resolution.
  * Configurable thresholds.
  * PeriService outdated / crashing / not yet configured.
  * Stopped PeriService service.
  * Mapping missing / mismatch / other terminal / unreadable serial.
  * LHO API down, and LHO API answering.
  * Epson software stopped / running / not duplicated / non-Epson printer.
  * PR2 driver and PR2 log error.
  * Paper not present vs idle vs offline.
  * Unexplained and explained print failures.
  * A broken server check never failing a heartbeat.
  * The end-to-end report → issue → Issues page → resolved flow.
  * The outage banner from real reports.
* Also run against a local server with sample heartbeats, viewed in English and Hindi.

## 6. Deployment
1. **Server:**
   * Copy the new and changed `server/` files listed above into the live app folder (back up first, as in
     `deploy_ui_redesign.txt`).
   * Restart the container. The tables are created on start.
   * Outage detection starts working at once for every agent already in the field.
2. **Software page:**
   * Enter the approved PeriService version and tick *Active*.
   * Do the same for the Epson items once their names and versions are confirmed.
3. **Issues page → Terminal registry:** import `csp_id,terminal_id,printer_serial,lho` from the LHO list.
4. **Agent 2.4.0** (printer serial, paper/PR2/Epson, PeriService watch):
   * Build a signed release with `tools/release_tool.py` (sequence 7).
   * Upload it, start with a pilot, then expand.
5. **Optional:** set `LHO_MAPPING_URL` on the server once a read-only LHO API exists.

## 7. Limitations and next steps
* **Morpho outage:**
  * It is always *possible*, never *confirmed*, because there is no Morpho status endpoint.
  * There is one scanner per CSP in this system, so "scanners" equals "CSP locations".
* **Transaction impact** is *potential* only. The next step is to feed the mATM transaction sheet (or any failed-transaction
  data) per CSP to mark issues *confirmed* and count failed transactions.
* **PeriService:**
  * The service / process names are matched as "Peri Service" / `PeriService.exe`. Check them against a real PC.
  * Its own log file is not read yet (location and format unknown).
* **Epson:**
  * The barcode component's exact name is unknown, so the match is broad (`EPSON … Status / Monitor / PLQ / Passbook / Barcode`).
  * The printer's internal emulation is not read. Only the Windows driver and Windows error events are checked.
* **Serial number:**
  * It is only available for USB printers that report one.
  * The terminal ID comes from the registry import until the kiosk application's terminal-ID location is known.


## PeriService: both devices, approved version 1.1.66

* PeriService (TCS) ships in the Epson 22CS passbook printer package (MSI ProductVersion **1.1.66**) and is used by passbook
  printing and by micro-ATM transactions, so it is now reported under **both** the passbook printer and the micro-ATM
  (`devices` on the program in `agent/diagnostics.py` and `server/software.py`). A PC with both devices is judged once on the
  Software page, and the finding appears on each device.
* **1.1.66 is approved and Active.** A database that still has the old untouched "0, inactive" row is upgraded once, on the
  next start; an administrator's own edit is never overwritten. Any PC with an older PeriService is flagged *high* and
  *blocking*, and a PC with a printer or micro-ATM but no PeriService is reported as "not installed".
* The two Epson driver entries stay inactive until the install names and versions of the PLQ-50CSK / PLQ-22 packages have been
  read from a PC that has them installed. They already match both models (`epson` / `plq` tokens, USB vendor 04B8).
