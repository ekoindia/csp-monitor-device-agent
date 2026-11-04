"""Passbook printer checks that need central information: serial number <-> terminal ID mapping (LHO registry) and
the required printer emulation (PR2).

The agent reports FACTS about the passbook printer (agent 2.4.0+, in the printer diagnosis as `facts`): its USB serial
number (when the printer exposes one), the Windows driver and port. The server judges them here.

Mapping validation is READ-ONLY: nothing is ever written to the LHO. An LHO source that cannot be reached is reported as
"could not verify", never as a wrong mapping. When no mapping data has been loaded at all, nothing is reported (the
feature is simply not set up yet), so no CSP gets an alarm it cannot act on.

Mapping sources:
  * the Terminal registry imported by an administrator (CSV: csp_id, terminal_id, printer_serial, lho) - default;
  * optionally a read-only LHO API: set LHO_MAPPING_URL to a URL containing {terminal_id} that answers JSON with a
    "printer_serial" field (a 404 means "not mapped"). The real LHO API format is not known yet; adapt _fetch_lho().
"""
import csv
import io
import os
import re
import threading
import time
from datetime import datetime, timezone

from events import record_audit

SERIAL_STATES = {"read", "not_exposed", "not_usb", "unknown"}
_SERIAL_OK = re.compile(r"[A-Za-z0-9._\-]{1,64}")
_ID_OK = re.compile(r"[A-Za-z0-9._\-/ ]{1,40}")
_API_TTL_OK, _API_TTL_FAIL, _API_TIMEOUT = 6 * 3600, 15 * 60, 3
_api_cache, _api_lock = {}, threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_serial(value):
    s = "".join(str(value or "").split()).upper()
    return s if _SERIAL_OK.fullmatch(s or "-") and s else ""


def clean_facts(value):
    """Whitelist the printer facts an agent reported."""
    if not isinstance(value, dict):
        return None
    state = value.get("serial_state") if value.get("serial_state") in SERIAL_STATES else "unknown"
    serial = norm_serial(value.get("serial"))
    if not serial and state == "read":
        state = "unknown"
    return {"serial": serial, "serial_state": state,
            "driver": " ".join(str(value.get("driver") or "").split())[:120],
            "port": " ".join(str(value.get("port") or "").split())[:60],
            "passbook": bool(value.get("passbook")),
            "make": " ".join(str(value.get("make") or "").split())[:40]}


# ------------------------------------------------------------------------------------------------ PR2 emulation
def emulation_findings(facts, required):
    """The Windows driver the passbook queue uses must be the required emulation (default PR2). The printer's OWN
    emulation setting cannot be read from Windows, so this checks the half that can be checked, and says so."""
    required = (required or "").strip()
    if not facts or not required or not facts.get("passbook") or not facts.get("driver"):
        return []
    driver = facts["driver"].lower()
    req = required.lower()
    if req in driver or (req == "pr2" and "olivetti" in driver):
        return []
    return [{"code": "PASSBOOK_EMULATION_MISMATCH", "state": "SOFTWARE_ISSUE", "severity": "medium",
             "confidence": "likely", "category": "configuration", "blocks": True,
             "title": f"Passbook printer {required} setting issue - Windows driver is not {required}",
             "symptom": f"Passbook printing may fail or print wrongly: the banking application expects the printer in "
                        f"{required} mode.",
             "root_cause": f"The passbook printer's Windows queue uses the driver '{facts['driver']}', which is not a "
                           f"{required} driver. The printer's own emulation setting (front panel / Epson utility) cannot "
                           "be read by the agent, so it may also need correcting.",
             "evidence": [f"Windows driver of the passbook printer: {facts['driver']}",
                          f"Required emulation: {required} (set on the Issues page)"],
             "actions": [f"Ask the Epson service engineer to set the printer's emulation to {required} and install the "
                         f"{required} driver for the queue the banking application prints to.",
                         "Do not change printer settings in the middle of a customer's passbook print.",
                         "This closes by itself once the passbook queue uses the right driver."],
             "operator_action": True, "auto_fix": None}]


# ------------------------------------------------------------------------------------------------ registry
def registry_count(conn):
    try:
        return conn.execute("SELECT COUNT(*) c FROM terminal_registry").fetchone()["c"]
    except Exception:
        return 0


def registry_row(conn, csp_id):
    r = conn.execute("SELECT * FROM terminal_registry WHERE csp_id=?", (csp_id,)).fetchone()
    return dict(r) if r else None


def registry_rows(conn, limit=2000):
    return [dict(r) for r in conn.execute("SELECT * FROM terminal_registry ORDER BY csp_id LIMIT ?", (limit,)).fetchall()]


_HEADERS = {"csp_id": ("csp_id", "csp", "csp code", "csp_code", "cspcode", "csp id"),
            "terminal_id": ("terminal_id", "terminal id", "terminal", "tid", "terminalid"),
            "printer_serial": ("printer_serial", "printer serial", "serial", "printer s/n", "printer sn", "serial number",
                               "printer serial number"),
            "lho": ("lho", "local head office")}


class RegistryError(ValueError):
    """Safe to show to the administrator."""


def import_csv(conn, text, actor):
    """Insert or update terminal registry rows. An empty cell keeps the stored value. Returns (added, updated, skipped)."""
    rows = list(csv.reader(io.StringIO((text or "").lstrip("﻿"))))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise RegistryError("The file is empty.")
    header = [c.strip().lower() for c in rows[0]]
    idx = {}
    for field, names in _HEADERS.items():
        for i, h in enumerate(header):
            if h in names:
                idx[field] = i
                break
    if "csp_id" not in idx or len(idx) < 2:
        raise RegistryError("The first row must be a header with csp_id and at least one of terminal_id, "
                            "printer_serial, lho.")
    if len(rows) > 20001:
        raise RegistryError("Too many rows (20,000 at most per import).")
    added = updated = skipped = 0
    now = _now()
    for r in rows[1:]:
        def cell(field):
            i = idx.get(field)
            return r[i].strip() if i is not None and i < len(r) else ""
        csp_id = cell("csp_id")
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", csp_id):
            skipped += 1
            continue
        terminal = cell("terminal_id")
        serial = norm_serial(cell("printer_serial"))
        lho = " ".join(cell("lho").split())[:60]
        if terminal and not _ID_OK.fullmatch(terminal):
            skipped += 1
            continue
        old = registry_row(conn, csp_id)
        if old:
            conn.execute("UPDATE terminal_registry SET terminal_id=?, printer_serial=?, lho=?, updated_by=?, updated_at=? "
                         "WHERE csp_id=?", (terminal or old["terminal_id"], serial or old["printer_serial"],
                                            lho or old["lho"], actor, now, csp_id))
            updated += 1
        else:
            conn.execute("INSERT INTO terminal_registry (csp_id, terminal_id, printer_serial, lho, updated_by, updated_at) "
                         "VALUES (?,?,?,?,?,?)", (csp_id, terminal or None, serial or None, lho or None, actor, now))
            added += 1
    record_audit(conn, actor, "terminal_registry_import", "", f"added {added}, updated {updated}, skipped {skipped}")
    return added, updated, skipped


# ------------------------------------------------------------------------------------------------ LHO API (optional)
def _fetch_lho(url):
    import requests
    r = requests.get(url, timeout=_API_TIMEOUT, headers={"accept": "application/json"})
    if r.status_code == 404:
        return {"printer_serial": ""}
    r.raise_for_status()
    return r.json()


def lho_lookup(terminal_id, fetch=None, now=None):
    """('ok', expected_serial) / ('error', reason) / (None, None) when no LHO API is configured. Cached."""
    template = os.environ.get("LHO_MAPPING_URL", "").strip()
    if not template or "{terminal_id}" not in template:
        return None, None
    now = now or time.time()
    with _api_lock:
        hit = _api_cache.get(terminal_id)
        if hit and hit[0] > now:
            return hit[1], hit[2]
    from urllib.parse import quote
    try:
        data = (fetch or _fetch_lho)(template.replace("{terminal_id}", quote(terminal_id, safe="")))
        result = ("ok", norm_serial((data or {}).get("printer_serial")))
        ttl = _API_TTL_OK
    except Exception as e:                       # noqa: BLE001 - any failure = "could not verify"
        result = ("error", " ".join(str(e).split())[:120] or "no answer")
        ttl = _API_TTL_FAIL
    with _api_lock:
        _api_cache[terminal_id] = (now + ttl,) + result
    return result


def clear_api_cache():
    with _api_lock:
        _api_cache.clear()


def _f(code, severity, title, symptom, cause, evidence, actions, confidence="confirmed", category="mapping"):
    return {"code": code, "state": "DIAGNOSIS_REQUIRED" if severity == "low" else "SOFTWARE_ISSUE",
            "severity": severity, "confidence": confidence, "category": category, "blocks": severity != "low",
            "title": title, "symptom": symptom, "root_cause": cause, "evidence": evidence, "actions": actions,
            "operator_action": True, "auto_fix": None}


def mapping_findings(conn, csp_id, facts, fetch=None):
    """Compare the printer serial reported by this CSP's agent with the LHO mapping for this CSP's terminal ID."""
    api_on = bool(os.environ.get("LHO_MAPPING_URL", "").strip())
    if not facts or (not api_on and registry_count(conn) == 0):
        return []
    row = registry_row(conn, csp_id) or {}
    terminal = row.get("terminal_id") or ""
    serial = facts.get("serial") or ""
    if not terminal:
        return [_f("PRINTER_MAPPING_UNVERIFIED", "low", "Passbook printer mapping could not be verified",
                   "The agent cannot check whether this printer is the one mapped to this CSP at the LHO.",
                   "This CSP's terminal ID is not in the terminal registry.",
                   [f"CSP {csp_id} has no terminal ID in the terminal registry"],
                   ["Add this CSP's terminal ID to the terminal registry (Issues page -> Terminal registry)."])]
    if not serial:
        why = {"not_usb": "The printer is not connected over USB (a serial/COM-port printer does not report a serial number).",
               "not_exposed": "The printer does not report a serial number to Windows over USB."}.get(
            facts.get("serial_state"), "The agent could not read the printer's serial number.")
        return [_f("PRINTER_SERIAL_UNREADABLE", "low", "Passbook printer serial number could not be read",
                   f"The mapping to Terminal ID {terminal} cannot be checked automatically.", why,
                   [f"Serial number state reported by the agent: {facts.get('serial_state')}",
                    f"Terminal ID {terminal}"],
                   ["Check the serial number on the printer's label against the LHO mapping by hand.",
                    "If the printer is connected by a serial (COM) cable, this cannot be checked automatically."])]
    expected = row.get("printer_serial") or ""
    source = "terminal registry"
    status, value = lho_lookup(terminal, fetch=fetch)
    if status == "error":
        return [_f("PRINTER_MAPPING_UNVERIFIED", "low", "Passbook printer mapping could not be verified",
                   "The LHO registry could not be reached, so the printer mapping was not checked this time.",
                   "The LHO registry API did not answer (not a wrong mapping).",
                   [f"LHO registry error: {value}", f"Detected printer S/N {serial}, Terminal ID {terminal}"],
                   ["Nothing to do at the CSP. The check is repeated automatically.",
                    "If this stays, check the LHO API connection settings on the server."],
                   category="connectivity")]
    if status == "ok":
        expected, source = value, "LHO registry"
    others = [r["csp_id"] for r in conn.execute(
        "SELECT csp_id FROM terminal_registry WHERE printer_serial=? AND csp_id<>?", (serial, csp_id)).fetchall()]
    other_terms = []
    for cid in others[:3]:
        o = registry_row(conn, cid) or {}
        other_terms.append(f"{o.get('terminal_id') or '?'} (CSP {cid})")
    if expected == serial:
        return []
    base = [f"Detected printer S/N: {serial}", f"Terminal ID: {terminal}",
            f"Mapped S/N in the {source}: {expected or '(none)'}"]
    keep = ["Do not change the LHO mapping from the CSP; ask the LHO / support team to correct it.",
            "This closes by itself once the mapping and the connected printer agree."]
    if others:
        return [_f("PRINTER_REGISTERED_OTHER_TERMINAL", "medium",
                   f"Passbook printer S/N {serial} is registered to another terminal ({other_terms[0]})",
                   "Passbook printing may be refused: the printer is mapped to a different terminal ID.",
                   "The printer was moved from another CSP, or the mapping was entered against the wrong terminal.",
                   base + ["Registered against: " + ", ".join(other_terms)],
                   ["Check whether this printer was swapped with another CSP's."] + keep)]
    if not expected:
        return [_f("PRINTER_MAPPING_MISSING", "medium",
                   f"Passbook Printer Mapping Missing - Printer S/N {serial} is not mapped to Terminal ID {terminal}",
                   "Passbook printing may be refused: no printer serial number is mapped to this terminal.",
                   "The printer's serial number was never registered against this terminal ID at the LHO.",
                   base, ["Ask the LHO / support team to map this printer's serial number to the terminal ID."] + keep)]
    return [_f("PRINTER_MAPPING_MISMATCH", "medium",
               "Passbook Printer Mapping Mismatch - detected printer serial number does not match the registered LHO mapping",
               "Passbook printing may be refused: the connected printer is not the one registered for this terminal.",
               "The printer was replaced or swapped, or the LHO mapping holds a wrong serial number. The detected serial "
               "number is not registered to any terminal.",
               base, ["If the printer was replaced, ask the LHO to update the mapping to the new serial number."] + keep)]


def findings_for(conn, csp_id, facts, required_emulation, fetch=None):
    return emulation_findings(facts, required_emulation) + mapping_findings(conn, csp_id, facts, fetch=fetch)
