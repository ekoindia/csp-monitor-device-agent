"""How much a finding is trusted before an RM sees it. Pure functions, no database.

The agent reports what it saw on ONE check. A single reading is not proof that the CSP cannot work, so the server:
  * shows a finding as a problem only after it has been seen on several checks in a row (`needs_readings`),
  * closes it only after it has been absent on several checks (hysteresis, see diagnosis.store),
  * never lets a "possible" finding be red (`clamp_possible`),
  * keeps technical conditions that do not prove the device is unusable (a stopped service, an outdated version, "paper
    not present") at a lower severity unless they last (`cap_severity`),
  * tells the RM what to do with each issue (`actionability`).

Which codes belong to which class is a reviewed decision recorded in PHASE1_DETECTION_AUDIT.md; the numbers (readings,
minutes) are administrator settings in detection_config.py.
"""
from datetime import datetime, timezone

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "none": 4}

# Findings that are already based on repeated or specific evidence: they open at once.
IMMEDIATE = ("MICROATM_OLD_MODEL", "MORPHO_OUTAGE_SUSPECTED", "RD_NOT_READY_INDIVIDUAL", "RAPID_DISCONNECTS",
             "PASSBOOK_LOG_", "SERVICE_CRASHING", "SOFTWARE_UNSTABLE")
# States that depend on what the operator is doing right now (a passbook not inserted, the application closed).
# They are information for the CSP's page, never a reason for an RM to call.
OPERATOR_STATE = ("PASSBOOK_PAPER_NOT_PRESENT", "APP_NOT_RUNNING")
# Conditions that are real but do not prove the device is unusable: capped at medium for good.
ADVISORY = ("SOFTWARE_OUTDATED_",)
# An older Epson passbook-printer program or driver that still prints is a note, not a problem: the newest package is often
# not obtainable in the field (a technician confirmed this), and the printer works. Shown at low severity, never a call.
INFORMATIONAL = ("SOFTWARE_OUTDATED_EPSON_SOFTWARE", "SOFTWARE_OUTDATED_EPSON_DRIVER")
ADVISORY_EXCEPT = ("SOFTWARE_OUTDATED_PERISERVICE",)          # field-proven: old PeriService fails transactions
# Conditions that are often temporary: capped at medium until they have lasted `escalate_minutes`.
WARNING = ("SERVICE_STOPPED", "EPSON_SOFTWARE_NOT_RUNNING", "PRINTER_STATUS_OFFLINE", "PRINTER_WORK_OFFLINE",
           "PRINT_QUEUE_STUCK", "SPOOLER_STOPPED", "NOT_CONNECTED", "RD_NOT_RESPONDING", "REPEATED_DISCONNECTS",
           "PRINTER_DRIVER_NOT_INSTALLED")

READ_ISSUE_STATES = ("critical", "high", "medium")
ACTIONABILITY = ("action_required", "monitor", "possible_outage", "technical_warning", "recovered")


def _starts(code, prefixes):
    return any(code == p or code.startswith(p) for p in prefixes)


def rule_class(code):
    """'immediate' | 'operator' | 'advisory' | 'warning' | 'normal'."""
    code = str(code or "")
    if _starts(code, IMMEDIATE):
        return "immediate"
    if code in OPERATOR_STATE:
        return "operator"
    if _starts(code, ADVISORY) and code not in ADVISORY_EXCEPT:
        return "advisory"
    if _starts(code, WARNING):
        return "warning"
    return "normal"


def needs_readings(code, confirm_readings):
    """How many checks in a row must show this finding before it becomes an issue."""
    return 1 if rule_class(code) == "immediate" else max(1, int(confirm_readings))


def less_severe(a, b):
    return a if SEVERITY_ORDER.get(a, 4) >= SEVERITY_ORDER.get(b, 4) else b


def clamp_possible(finding):
    """A 'possible' finding is a lead, never a red alert."""
    if finding.get("confidence") == "possible" and SEVERITY_ORDER.get(finding.get("severity"), 4) < SEVERITY_ORDER["low"]:
        finding["severity"] = "low"
    return finding


def cap_severity(finding, minutes_present, escalate_minutes):
    """The severity this finding may show given how long it has lasted. Returns the (possibly lowered) severity."""
    sev, cls = finding.get("severity", "low"), rule_class(finding.get("code"))
    if cls == "operator" or _starts(str(finding.get("code") or ""), INFORMATIONAL):
        return less_severe(sev, "low")
    if cls == "advisory":
        return less_severe(sev, "medium")
    if cls == "warning" and (minutes_present is None or minutes_present < escalate_minutes):
        return less_severe(sev, "medium")
    return sev


def actionability(row):
    """What an RM should do with an issue. `row` has status, severity, confidence, code."""
    if row.get("status") == "RESOLVED":
        return "recovered"
    code, sev = str(row.get("code") or ""), row.get("severity") or "low"
    if code == "MORPHO_OUTAGE_SUSPECTED":
        return "possible_outage"
    if SEVERITY_ORDER.get(sev, 4) >= SEVERITY_ORDER["low"]:
        return "technical_warning"
    cls = rule_class(code)
    if cls in ("advisory", "warning") and sev == "medium":
        return "monitor"                                  # capped: real, but not yet proven to stop the CSP working
    if sev in ("critical", "high"):
        return "action_required"
    if row.get("confidence") == "confirmed":
        return "action_required"
    return "monitor"


def minutes_between(start, now):
    try:
        s = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
        if s.tzinfo is None:
            s = s.replace(tzinfo=timezone.utc)
        n = now if isinstance(now, datetime) else datetime.fromisoformat(str(now).replace("Z", "+00:00"))
        if n.tzinfo is None:
            n = n.replace(tzinfo=timezone.utc)
        return max(0.0, (n - s).total_seconds() / 60.0)
    except (TypeError, ValueError):
        return None


EVIDENCE_GAP_WORDS = ("did not answer", "could not be read")


def evidence_gap(not_checked):
    """True when the agent says a Windows query failed, so a finding's absence proves nothing."""
    return any(any(w in str(x).lower() for w in EVIDENCE_GAP_WORDS) for x in (not_checked or []))


LABELS = {
    "action_required": "Action required",
    "monitor": "Monitor, no call needed yet",
    "possible_outage": "Possible vendor outage",
    "technical_warning": "Technical warning, no action",
    "recovered": "Recovered",
}
_ASK = {
    "printer": "Ask the operator: can you print a passbook right now? If yes, no action is needed.",
    "microatm": "Ask the operator: is the micro-ATM taking card transactions right now?",
    "biometric": "Ask the operator: does fingerprint authentication work right now?",
    "gps": "Ask the operator: is the GPS dongle plugged in? GPS is rarely needed, so there is no urgency.",
}
_ASK_OTHER = {
    "monitor": "No call needed yet. Vaidya keeps watching and will raise it if it lasts or gets worse.",
    "technical_warning": "No call needed. This is a technical note, not a sign that the CSP cannot work.",
    "possible_outage": "Do not call the CSP or replace the scanner: many CSPs have the same problem right now.",
    "recovered": "The problem has gone and the latest checks pass. No action needed.",
}


def ask_line(device, action):
    """The one thing an RM should do or ask for this issue."""
    return _ASK_OTHER.get(action) or _ASK.get(device, "Ask the operator whether the device works right now.")
