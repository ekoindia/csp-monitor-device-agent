"""Call leads: while installing the agent over a remote session the administrator is on a call with the operator and asks whether they have a
Micro-ATM and a passbook printer. If not, the operator is encouraged to buy one, and that is recorded here as a lead.

Records only: nothing here sends a message, makes an offer or changes any CSP, device or rule. One lead per CSP per device; its status moves
as the conversation does, and every change is kept in a short history."""
import re
from datetime import datetime, timezone

from events import record_audit

DEVICES = {"microatm": "Micro-ATM", "printer": "Passbook printer"}
STATUSES = {"interested": "Interested, will buy", "thinking": "Thinking about it", "ordered": "Placed an order", "not_interested": "Not interested"}
SOURCES = {"install_call": "Call during agent install", "whatsapp": "WhatsApp campaign", "other": "Other"}
CODE = re.compile(r"^\d[A-Z]\d{6}$")
NOTE_MAX = 300


class LeadError(ValueError):
    """The message is safe to show on the page."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_note(note):
    text = "".join(ch for ch in str(note or "") if ch.isprintable() or ch in " \n")
    return " ".join(text.split())[:NOTE_MAX]


def add(conn, actor, csp_id, devices, status="interested", note="", source="install_call"):
    """Record a lead for each device. -> (created, updated). Raises LeadError."""
    csp_id = (csp_id or "").strip().upper()
    if not CODE.match(csp_id):
        raise LeadError("Enter the CSP code, for example 1A850001.")
    devices = [d for d in dict.fromkeys(devices or []) if d in DEVICES]
    if not devices:
        raise LeadError("Choose at least one device: Micro-ATM or Passbook printer.")
    if status not in STATUSES:
        raise LeadError("Choose a status.")
    if source not in SOURCES:
        source = "install_call"
    note = clean_note(note)
    created = updated = 0
    for dev in devices:
        row = conn.execute("SELECT id, status FROM call_leads WHERE csp_id=? AND device=?", (csp_id, dev)).fetchone()
        if row:
            _change(conn, actor, row["id"], status, note)
            updated += 1
        else:
            cur = conn.execute("INSERT INTO call_leads (csp_id, device, status, source, note, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                               (csp_id, dev, status, source, note, actor, _now(), _now()))
            conn.execute("INSERT INTO call_lead_events (lead_id, at, by, status, note) VALUES (?,?,?,?,?)", (cur.lastrowid, _now(), actor, status, note))
            record_audit(conn, actor, "call_lead_added", csp_id, "%s: %s" % (dev, status))
            created += 1
    return created, updated


def _change(conn, actor, lead_id, status, note):
    conn.execute("UPDATE call_leads SET status=?, note=CASE WHEN ?<>'' THEN ? ELSE note END, updated_at=? WHERE id=?", (status, note, note, _now(), lead_id))
    conn.execute("INSERT INTO call_lead_events (lead_id, at, by, status, note) VALUES (?,?,?,?,?)", (lead_id, _now(), actor, status, note))
    lead = conn.execute("SELECT csp_id, device FROM call_leads WHERE id=?", (lead_id,)).fetchone()
    record_audit(conn, actor, "call_lead_updated", lead["csp_id"], "%s: %s" % (lead["device"], status))


def update_status(conn, actor, lead_id, status, note=""):
    if status not in STATUSES:
        raise LeadError("Choose a status.")
    if not conn.execute("SELECT 1 FROM call_leads WHERE id=?", (lead_id,)).fetchone():
        raise LeadError("That lead was not found.")
    _change(conn, actor, lead_id, status, clean_note(note))


def listing(conn, device="", status="", source=""):
    """-> (rows newest first, summary)."""
    sql = ("SELECT l.*, c.name AS csp_name, c.last_seen FROM call_leads l LEFT JOIN csps c ON c.csp_id=l.csp_id WHERE 1=1")
    args = []
    for col, val, allowed in (("l.device", device, DEVICES), ("l.status", status, STATUSES), ("l.source", source, SOURCES)):
        if val in allowed:
            sql += " AND %s=?" % col
            args.append(val)
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY l.updated_at DESC, l.id DESC", args).fetchall()]
    for r in rows:
        r["device_label"], r["status_label"], r["source_label"] = DEVICES[r["device"]], STATUSES[r["status"]], SOURCES.get(r["source"], r["source"])
    allrows = [dict(r) for r in conn.execute("SELECT device, status, source FROM call_leads").fetchall()]
    total = len(allrows)
    ordered = sum(r["status"] == "ordered" for r in allrows)
    summary = {"total": total, "microatm": sum(r["device"] == "microatm" for r in allrows), "printer": sum(r["device"] == "printer" for r in allrows),
               "interested": sum(r["status"] == "interested" for r in allrows), "thinking": sum(r["status"] == "thinking" for r in allrows),
               "ordered": ordered, "not_interested": sum(r["status"] == "not_interested" for r in allrows),
               "from_calls": sum(r["source"] == "install_call" for r in allrows),
               "conversion": round(100 * ordered / total) if total else None,
               "cspn": len({r["csp_id"] for r in rows})}
    return rows, summary


def history(conn, lead_id):
    return [dict(r) for r in conn.execute("SELECT at, by, status, note FROM call_lead_events WHERE lead_id=? ORDER BY id", (lead_id,)).fetchall()]
