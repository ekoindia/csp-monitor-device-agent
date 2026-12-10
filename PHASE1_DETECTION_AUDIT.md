# Vaidya detection audit (Phase 1)

Status: audit only. No detection code was changed. Written 1 Dec 2026 from the source code.
Limit: the local `monitor.db` is empty, so there are no real alert, feedback or outcome numbers here. Every false-positive cause below is found by reading the rules, not measured. Section 7 lists the production data needed to measure them.

## 1. How detection works today

```
Agent (every 5 min)
  device_health.py   what Windows lists: present, "ok", status text, error code
  diagnostics.collect()  services, drivers, event log, printers, print jobs, vendor software, printer log
  diagnostics.analyze()  rules -> findings {code, state, confidence, blocks, severity}
  usb_watch.py       fast presence watcher (2 per second) -> rapid-disconnect counts
  reporter.py        daily test page (printer), builds heartbeat, POSTs
Server
  diagnosis.store()  one pass per heartbeat: findings -> device_issues rows
                     + software verdicts (outdated / missing) + printer registry + Morpho outage rules
  outage.py          fleet-wide RD NOT READY detection
  learning.py        outcomes and verdicts (record only, never changes a rule)
Dashboard
  pop-up and Issues  show every OPEN issue with severity critical, high or medium
```

Severity is `severity_for(finding, impact)`: confidence x `blocks` x whether the workflow "needs" the device x workaround. `impact_map` says every workflow is "required" and none is `confirmed`, so a confirmed, blocking finding becomes **high** (or medium when a workaround is written, as for the printer).

## 2. How an issue opens and closes (server, `diagnosis.store`)

| Moment | Behaviour | Consequence |
|---|---|---|
| Open | An issue opens on the first heartbeat in which a finding appears. | A one-off reading becomes an RM-visible issue within 5 minutes. |
| Update | While the same code keeps appearing, the row is refreshed. | Fine. |
| Close | An issue closes on the first heartbeat in which the code is absent, and a "recovery verified" event is written. | No hysteresis: a flapping condition opens and closes issues repeatedly, each with an event. |
| Evidence missing | If a Windows query fails, the rules that need it simply produce no finding. | A failed query looks like a recovery ("recovery verified") although nothing was checked. |
| Heartbeat gap | A missing heartbeat is not counted as a failure (good). The issue stays open, with no recovery or staleness marking. | OK, but old issues can look current. |
| Visibility | The pop-up and Issues list show everything critical, high or medium. | Anything a rule rates medium reaches RMs. |

## 3. Findings per device

`conf` = confidence. "Persist" = whether more than one reading is needed. Almost none are.

### Passbook printer

| Rule | conf | Severity (typical) | Persist? | What it proves | False-positive risk |
|---|---|---|---|---|---|
| `NOT_CONNECTED` | confirmed | medium (floor) | no | Windows lists no device right now | One bad scan, a USB glitch, a PC waking up, or a printer powered off at night. |
| `PRINTER_DRIVER_NOT_INSTALLED` | confirmed | medium/high | no | no Windows printer queue exists | **Wrong for Epson PLQ** (prints directly). Fixed 30 Nov for vendor 04B8 only; other direct-USB printers could still trip it. |
| `PASSBOOK_PAPER_NOT_PRESENT` | confirmed | high/medium | no | a print job is waiting and the paper sensor sees no passbook | This is the normal "operator has not inserted the passbook" state, shown as a confirmed blocking fault. |
| `PRINTER_<n>` (error state: door open, jam, no toner and so on) | confirmed | medium | no | the printer's own error flag right now | Transient states (door opened to clear a jam) are shown as faults. |
| `PRINTER_STATUS_OFFLINE` | confirmed | medium | no | Windows PrinterStatus 6 or 7 | Printers drop to "offline" when idle or asleep and return by themselves. |
| `PRINTER_WORK_OFFLINE` | confirmed | medium | no | the offline checkbox is on | Real, but a configuration state, not a hardware fault. |
| `PRINT_QUEUE_STUCK` | likely | medium | job age > 30 min | an old job sits in the queue | An abandoned job on an otherwise working printer. |
| `SPOOLER_STOPPED` | confirmed | high/medium | no | the spooler is not running | Irrelevant for printers that print directly (Epson PLQ). |
| `SERVICE_STOPPED:<svc>` (Epson, PeriService) | confirmed | high | no | an Auto-start service is not running now | Services restart by themselves or run on demand; one reading is treated as confirmed. Keyword matching could also pick unrelated Epson services. |
| `SERVICE_CRASHING`, `SOFTWARE_UNSTABLE`, `SOFTWARE_CRASHED` | confirmed | medium+ (floor) | counts in event log | Windows event records | A single crash in 24 h raises at least medium while the program is not running (a crashed-then-restarted program is only a note, which is good). |
| `PRINT_FAILURES_UNEXPLAINED` | possible | low | >=2 events in 24 h | print failure events exist | Weak and correctly low; does not say whether they are current. |
| `PASSBOOK_PR2_ERROR` | likely | medium/high | text match | an event mentions PR2 or "emulation" | A text match on log words; not a measured emulation mismatch. |
| `TESTPRINT_FAILING` / `TESTPRINT_FAILED` | likely / possible | medium / low | 3 fails on 2 days | the daily test page was rejected | The daily test page is a **real print job** that wastes paper and can disturb operators. Direct-USB printers cannot take it. |
| `PASSBOOK_LOG_*` (new, 27 Nov) | possible/likely | floors: jam high, port/status/print medium | 3 of same in 3 h (a later success clears) | the printer program's own log | Best evidence so far. Risk: log timestamps and kinds not yet checked against real CSP logs. |
| `EPSON_SOFTWARE_NOT_RUNNING` | confirmed | medium | no | the Puras service state now | Same as `SERVICE_STOPPED`. |
| `SOFTWARE_OUTDATED_*` | confirmed | medium (high for PeriService) | no | installed version < required | Does not show the device is unusable. A version string that is read differently (the "2, 0, 24, 5" case) shows as outdated. |
| `SOFTWARE_MISSING_*` | confirmed | high | no | no record of the program | "Not found" can mean "not read". Rated high and confirmed. |

### Micro-ATM

| Rule | conf | Severity | What it proves | False-positive risk |
|---|---|---|---|---|
| `NOT_CONNECTED` | confirmed | medium | not in the Windows list now | The Step 1/Step 2 field case shows some micro-ATMs behave unusually in the Windows list. |
| `CM_<code>` (Device Manager error codes) | per code table | per table | Windows reports a driver or device error | Codes can appear and clear in a reboot; no persistence. |
| `MICROATM_OLD_MODEL` | confirmed | high | the model is a known old one | Reasonable (model identity). |
| `APP_NOT_RUNNING` | confirmed | high/medium | the configured process is not running | Operators close the application between uses; a closed app is shown as a confirmed blocking fault. |
| `SERVICE_STOPPED`, crash rules, `SOFTWARE_*` | as above | as above | as above | as above |
| `PERISERVICE_COMPAT_SUSPECTED` | possible | **high** | an outdated PeriService also crashed | Labelled "possible" but rated **high**, which breaks the rule that possible findings are never red. Set by the server's software module, not by `severity_for`. |

### Biometric scanner

| Rule | conf | Severity | What it proves | False-positive risk |
|---|---|---|---|---|
| RD `READY` / `NOT READY` answer | none (note) | none | the RD service's own state | Good: NOT READY is only a note on the agent. |
| `RD_NOT_RESPONDING` | likely | medium | a service is running but nothing answers on ports 11100-11120 | A single failed localhost call, a busy PC, or a slow start. |
| `RD_NOT_FOUND` | possible | low | no RD service found | Correctly low. |
| `RD_NOT_READY_INDIVIDUAL` (server) | likely | medium | NOT READY after READY for a configured time | Reasonable; depends on the stored `since` time, which resets if the agent misses states. |
| `MORPHO_OUTAGE_SUSPECTED` (server) | per alert | **high** | many scanners NOT READY together | Good design. Rated high even though the CSP can do nothing; it should be informational for the CSP and urgent for the vendor channel. |
| `SERVICE_STOPPED`, crashes, `SOFTWARE_OUTDATED_MORPHO_RD` | confirmed | high / medium | as above | The L0 RD service version may differ from the L1 version; a single required version could flag a working L0. |
| `CM_<code>`, `NOT_CONNECTED`, rapid disconnects | as above | as above | as above | as above |

### GPS dongle

| Rule | conf | Severity | False-positive risk |
|---|---|---|---|
| `NOT_CONNECTED`, `CM_*`, flaps | confirmed | medium/low | Impact is "unknown" in `impact_map`, so blocking findings stay low or medium; silent GPS is only a note (already correct). |

### Rules shared by all devices

| Rule | conf | Severity | False-positive risk |
|---|---|---|---|
| `REPEATED_DISCONNECTS` | likely | medium | >=3 cycles in 24 h from the 5-minute snapshots. Power-offs at night count as cycles. |
| `RAPID_DISCONNECTS` | confirmed or likely | medium+ | >=5 drops in an hour from the 2-per-second watcher; software-or-hardware verdict from event-time matching within 10 seconds. A PC sleep or USB selective suspend can fake several drops. |

## 4. Root causes of false positives

| # | Root cause | Where | Effect |
|---|---|---|---|
| RC1 | **A technical condition is treated as a functional failure.** "Service stopped", "paper not present", "offline", "not running", "outdated" are all rated confirmed + blocking. None of them proves the operator cannot work. | `diagnostics.py` rules | RMs call operators whose devices work. |
| RC2 | **No confirmation time.** Almost every rule fires on one reading; the server opens an issue on the first heartbeat. | `_device_rules`, `diagnosis.store` | Transient states become issues. |
| RC3 | **No hysteresis or recovery rule.** Issues close the moment a finding is absent, including when evidence collection failed. | `diagnosis.store` | Flapping issues; false "recovery verified"; missing queries hide real problems. |
| RC4 | **Operator-dependent states are shown as faults.** Passbook not inserted, application closed, door opened, printer idle. | `PASSBOOK_PAPER_NOT_PRESENT`, `APP_NOT_RUNNING`, `PRINTER_<n>` | The classic "everything is fine" call. |
| RC5 | **Printer-type assumptions.** Direct-USB printers have no Windows queue, no spooler role, and cannot take the daily test page. Only Epson vendor 04B8 is exempt. | driver check, spooler rule, test print | Wrong alert on working printers of other makes using direct USB (for example some Olivetti/TVS/Pr2-type models). |
| RC6 | **Severity is raised by floors and by the server, bypassing the confidence rule.** `min_severity` floors and the server's software findings can turn a possible finding red (`PERISERVICE_COMPAT_SUSPECTED` is "possible" but high). | `diagnostics.py` floors, `software.findings_for` | Violates "a possible finding never produces a red alert". |
| RC7 | **Impact map is assumption only.** Every workflow is "required", none "confirmed". A confirmed blocking finding is therefore automatically high. | `impact_map.py` | High severity says nothing about real business impact. |
| RC8 | **Version and install checks trust string reads.** Version formats vary; "not found" is rated missing/high. | `software.py`, `_clean_version`, `collect_software` | Working software flagged outdated or missing. |
| RC9 | **Windows event records are used as current evidence.** Several rules count 24-hour event windows; the exception is the passbook log (3 h, cleared by a later success). | `PRINT_FAILURES_*`, crash rules | Old events stay visible for 24 h or 7 days. |
| RC10 | **Feedback cannot separate false alarms from other outcomes.** Verdicts are only correct / wrong / not sure; there is no "device working fine", "could not contact", "CSP confirmed". | `learning.py`, `diagnosis_feedback` | The learning data cannot answer the questions in the brief. |
| RC11 | **L0/L1 identity and software versions per scanner type.** One required RD version for two scanner types. | `software.py`, `csp_links.scanner_kind` | Possible outdated flag on a working L0. |

## 5. What the system can and cannot prove (D versus A, B, C)

| Level | Examples today | Proven? |
|---|---|---|
| A present | USB entry, `NOT_CONNECTED` | Yes (Windows list), with scan-failure risk |
| B service running | service state, crash events | Yes |
| C responding | RD service answers on localhost (scanner); printer status | Scanner yes; printer partly |
| D usable for its purpose | none for the printer or micro-ATM; the daily test page for a Windows printer; the printer program's log for the Epson printer | **No direct test exists** for micro-ATM, scanner capture (must never be done) or GPS needs |

Therefore the correct label for many findings is **unverified technical warning**, not **confirmed fault**.

## 6. Proposed strategy (for approval, no code yet)

1. **Separate three kinds of finding in the data model:**
   - *Functional failure* (device-specific error, repeated failed function): can be Critical, High or Medium.
   - *Technical warning* (service stopped, outdated, offline, app closed): never above Low or Medium and marked "monitor".
   - *Unverified* (no way to prove): shown as such, never red.
2. **Add a confirmation stage on the server** (`diagnosis.store`): a finding becomes an RM-visible issue only after N consecutive readings or T minutes (per rule class), and closes only after M clean readings. Evidence-missing readings neither open nor close an issue.
3. **Enforce the confidence rule in one place:** after floors and server findings are applied, a `possible` finding can never exceed Low. Remove floors that contradict this.
4. **Rework the highest-risk rules:** `PASSBOOK_PAPER_NOT_PRESENT` (operator state, needs persistence), `APP_NOT_RUNNING` (needs the "in use" context), `PRINTER_STATUS_OFFLINE`, `SERVICE_STOPPED` (needs persistence and a vendor service allow-list), `PRINT_QUEUE_STUCK`, `NOT_CONNECTED` (needs several readings), `PERISERVICE_COMPAT_SUSPECTED`.
5. **Treat all direct-USB passbook printers by capability, not by vendor id:** the driver, spooler and test-page rules apply only when a Windows queue exists for the printer; otherwise rely on the printer program's log.
6. **Stop the daily test print where a real print could disturb the CSP:** replace it with the existing printer status plus the log; keep the test page only when explicitly requested.
7. **RM-facing layer:** add an `actionability` field (action required, monitor, possible vendor outage, technical warning, recovered, verified by CSP) with a plain "what to ask the operator" line; Hindi text for each.
8. **Feedback model:** extend verdicts to Device working fine / Issue resolved / Could not contact CSP / CSP confirmed issue / Unable to verify, with the evidence level shown; rule changes stay human-approved.
9. **Evaluation harness:** replay stored heartbeats and issues against old and new rules; report alerts, auto-recovered, per-rule false-alarm rate (where feedback exists) and the limits of the data.
10. **Tests:** scenarios for a genuine failure, a temporary disconnect, an unusual status on a working device, a stopped service with no impact, a recovered service, an old log entry, a wrong version warning, a vendor outage, a missing heartbeat, and incomplete information.

## 7. Data needed from production (to measure, not assume)

Run on the server (read-only). Counts per rule; no customer data.

```
sqlite3 /data/monitor.db "SELECT code, device, severity, confidence, COUNT(*) opened, SUM(status='OPEN') still_open, ROUND(AVG((julianday(COALESCE(resolved_at,last_seen))-julianday(first_seen))*1440)) avg_minutes FROM device_issues GROUP BY code, device, severity, confidence ORDER BY opened DESC;"
sqlite3 /data/monitor.db "SELECT device, code, verdict, COUNT(*) FROM diagnosis_feedback GROUP BY device, code, verdict ORDER BY 1,2;"
sqlite3 /data/monitor.db "SELECT code, COUNT(*) short_lived FROM device_issues WHERE status='RESOLVED' AND (julianday(resolved_at)-julianday(first_seen))*1440 < 30 GROUP BY code ORDER BY 2 DESC;"
sqlite3 /data/monitor.db "SELECT code, COUNT(*) FROM issue_fixes GROUP BY code;"
```

Short-lived issues (resolved in under 30 minutes) and issues that reopen often are the best proxy for false alarms when feedback is thin. RM verdicts are a second signal and must not be treated as proof.

## 8. Order of work if approved

1. Phase 2a (server-only, backward compatible with existing agents): confirmation and hysteresis, the possible-never-red rule, evidence-missing handling, actionability field.
2. Phase 2b (agent): rework the high-risk rules above; one agent release.
3. Phase 3: dashboard wording and Hindi.
4. Phase 4: tests and the replay evaluation.
5. Phase 5: pilot on a small group of CSPs with the thresholds in `detection_settings` so an administrator can adjust them without a release.

Nothing is deployed or changed until you approve each stage.

---

## 9. Phase 2a implemented (1 Dec 2026): what changed and why

Approved by the project owner: step 1 (server-only rules), turning off the daily test print, and the production export.

### Server (works with every existing agent)

| Change | File | Rule |
|---|---|---|
| An issue opens only after the finding is seen on **3 checks in a row** (about 10-15 minutes). Findings already based on repeated evidence open at once: `MICROATM_OLD_MODEL`, `MORPHO_OUTAGE_SUSPECTED`, `RD_NOT_READY_INDIVIDUAL`, `RAPID_DISCONNECTS`, `PASSBOOK_LOG_*`, `SERVICE_CRASHING`, `SOFTWARE_UNSTABLE`. | `detection_rules.py`, `diagnosis.store` | RC2 |
| An open issue closes only after **2 clean checks in a row**. A check where the agent says Windows could not be read counts as nothing, so a failed query is no longer a "recovery". | `diagnosis.store`, table `issue_watch` | RC3 |
| The device's headline (the colour on the Fleet page) follows confirmed issues only. Findings seen once appear as a note: "Being observed, not yet a problem". | `diagnosis.store` | RC2 |
| A **possible** finding can never be above Low, whatever the agent or the server rules say. | `detection_rules.clamp_possible` | RC6 |
| Technical warnings (stopped service, offline printer, stuck queue, not connected, driver missing) stay at **Medium** until they have lasted **120 minutes**, then keep their full rating. | `detection_rules.cap_severity` | RC1 |
| Operator states (`PASSBOOK_PAPER_NOT_PRESENT`, `APP_NOT_RUNNING`) are capped at **Low** and never an alert. Version warnings (`SOFTWARE_OUTDATED_*`) are capped at **Medium**. `SOFTWARE_MISSING_*` keeps High (a device whose required software is absent cannot work) but, like every rule, needs 3 checks in a row. `SOFTWARE_OUTDATED_PERISERVICE` keeps its rating (field-proven). | `detection_rules.py` | RC1, RC4, RC8 |
| Every issue gets an RM label: Action required, Monitor (no call needed yet), Possible vendor outage, Technical warning, Recovered, plus the one question to ask the operator. Shown on the Issues page and the CSP page, in Hindi and English. | `detection_rules.actionability`, templates, `hindi.py` | RM layer |
| The pop-up lists only issues labelled Action required (and fleet outages). Monitor items stay on the Issues page. | `routes_alerts.py` | RM layer |

New administrator settings (Issues page, detection settings): **Checks in a row before a problem is shown** (3), **Clean checks in a row before a problem closes** (2), **Minutes before a technical warning becomes an action** (120). Setting the first two to 1 restores the old behaviour.

Why these numbers: the agent checks every 5 minutes, so 3 readings means a condition lasted 10-15 minutes, which removes one-off reads and short USB or service blips without delaying a real fault by more than a quarter of an hour. Two clean checks stop a flapping device from opening and closing issues every few minutes. 120 minutes is a first guess and should be tuned with the production export.

### Agent 2.5.0

The automatic daily test print is **off** (`DAILY_TEST_PRINT = False` in `reporter.py`). The printer is judged by its status, its error state and its program's log. The agent page now says so.

### Tests

New `tests/test_detection_rules.py` (24 tests): single reading, three readings, a temporary disconnect, flapping, hysteresis, an unreadable Windows query, immediate rules, possible-never-red, a stopped service that does and does not last, paper not present, a missing heartbeat, incomplete data, the pop-up filter, labels, settings. The shared server test base keeps the old one-reading behaviour so older tests still describe what they always did.

### Still open

* The false-alarm rate is not measured yet: run `tools/export_detection_stats.py` on the server and send the output.
* No functional proof exists for the micro-ATM, scanner capture (must never be done) or GPS usage; those stay "unverified".
* `NOT_CONNECTED` for a device that was never seen, the `PRINTER_<n>` error states, `RD_NOT_RESPONDING` and `PASSBOOK_PR2_ERROR` need data from the export before their thresholds are changed.
* The feedback options (Device working fine, Could not contact CSP, CSP confirmed, Unable to verify) are not added yet; that is a data-model change for the next stage.
