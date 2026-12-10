"""'I fixed this': a technician (or the administrator) who saw a problem on the dashboard records that they resolved it.

The record is only a claim. Whether the problem really went away is decided by the agent's own next check: the fix shows as
"Confirmed by system" only when the issue was marked RESOLVED by the agent after the report. Nothing here changes any device,
rule or issue."""
from datetime import datetime, timedelta, timezone

from events import record_audit

FIX_TYPES = {
    "restarted_service": "Restarted a service or the app",
    "reconnected": "Re-plugged the device or changed the cable / port",
    "replaced_device": "Replaced the device",
    "driver_software": "Installed or repaired the driver / software",
    "settings": "Changed a setting",
    "remote_help": "Guided the CSP over a call or remote session",
    "other": "Something else (see note)",
}
WAIT_MINUTES = 30            # how long the agent gets to re-check before a fix that is still showing is called "still showing"
NOTE_MAX = 300


class FixError(ValueError):
    """The message is safe to show on the page."""


def _now():
    return datetime.now(timezone.utc)


def _dt(value):
    try:
        d = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def clean_note(note):
    text = "".join(ch for ch in str(note or "") if ch.isprintable() or ch in " \n")
    return " ".join(text.split())[:NOTE_MAX]


def record(conn, issue_id, login_id, full_name, fix_type, note=""):
    """Save the claim. -> the new row's id. Raises FixError."""
    if fix_type not in FIX_TYPES:
        raise FixError("Choose what you did to fix it.")
    issue = conn.execute("SELECT * FROM device_issues WHERE id=?", (issue_id,)).fetchone()
    if not issue:
        raise FixError("That problem was not found.")
    if issue["status"] != "OPEN":
        raise FixError("That problem has already cleared, so there is nothing left to mark.")
    if conn.execute("SELECT 1 FROM issue_fixes WHERE issue_id=? AND fixed_by=?", (issue_id, login_id)).fetchone():
        raise FixError("You have already marked this problem as fixed.")
    cur = conn.execute(
        "INSERT INTO issue_fixes (issue_id, csp_id, device, code, fixed_by, fixed_by_name, fix_type, note, reported_at, issue_first_seen) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (issue_id, issue["csp_id"], issue["device"], issue["code"], login_id, (full_name or "")[:80] or None, fix_type, clean_note(note),
         _now().isoformat(timespec="seconds"), issue["first_seen"]))
    record_audit(conn, login_id, "issue_fix_reported", issue["csp_id"], "%s / %s: %s" % (issue["device"], issue["code"], fix_type))
    return cur.lastrowid


def verification(fix, issue_status, issue_resolved_at, now=None, code=None):
    """-> (state, label). state: confirmed | cleared_before | waiting | still_showing."""
    now = now or _now()
    reported = _dt(fix["reported_at"])
    if issue_status == "RESOLVED":
        resolved = _dt(issue_resolved_at)
        if resolved and reported and resolved < reported:
            return "cleared_before", "Cleared before it was reported"
        return "confirmed", "Confirmed by system"
    if reported and now - reported < timedelta(minutes=WAIT_MINUTES):
        return "waiting", "Waiting for the agent to re-check"
    if str(code or "").startswith("REPEATED_DISCONNECTS"):
        return "still_showing", ("Reported fixed. The 24-hour disconnect count still includes events from before the fix; "
                                 "it clears by itself once the device stays connected for 3 hours")
    return "still_showing", "Reported fixed, but the problem is still showing"


def _minutes(fix):
    a, b = _dt(fix["issue_first_seen"]), _dt(fix["reported_at"])
    return round((b - a).total_seconds() / 60) if a and b and b >= a else None


def _decorate(row, now=None):
    d = dict(row)
    d["state"], d["state_label"] = verification(d, d.get("issue_status"), d.get("issue_resolved_at"), now, d.get("code"))
    d["minutes_to_fix"] = _minutes(d)
    d["fix_label"] = FIX_TYPES.get(d["fix_type"], d["fix_type"])
    return d


_SELECT = ("SELECT f.*, i.status AS issue_status, i.resolved_at AS issue_resolved_at, i.title AS issue_title, c.name AS csp_name "
           "FROM issue_fixes f LEFT JOIN device_issues i ON i.id=f.issue_id LEFT JOIN csps c ON c.csp_id=f.csp_id")


def for_issues(conn, issue_ids):
    """{issue_id: [fix, ...]} for showing a badge next to each problem."""
    ids = [int(i) for i in issue_ids]
    if not ids:
        return {}
    now = _now()
    out = {}
    q = _SELECT + " WHERE f.issue_id IN (%s) ORDER BY f.reported_at DESC" % ",".join("?" * len(ids))
    for r in conn.execute(q, ids).fetchall():
        out.setdefault(r["issue_id"], []).append(_decorate(r, now))
    return out


def report(conn, person="", state="", limit=300):
    """-> (rows, summary, people). Newest first."""
    now = _now()
    rows = [_decorate(r, now) for r in conn.execute(_SELECT + " ORDER BY f.reported_at DESC").fetchall()]
    people = sorted({(r["fixed_by"], r["fixed_by_name"] or r["fixed_by"]) for r in rows})
    if person:
        rows = [r for r in rows if r["fixed_by"] == person]
    if state:
        rows = [r for r in rows if r["state"] == state]
    confirmed = [r for r in rows if r["state"] == "confirmed" and r["minutes_to_fix"] is not None]
    by_person = {}
    for r in rows:
        p = by_person.setdefault(r["fixed_by"], {"name": r["fixed_by_name"] or r["fixed_by"], "reported": 0, "confirmed": 0})
        p["reported"] += 1
        p["confirmed"] += r["state"] == "confirmed"
    summary = {"total": len(rows), "confirmed": sum(r["state"] == "confirmed" for r in rows),
               "still_showing": sum(r["state"] == "still_showing" for r in rows), "waiting": sum(r["state"] == "waiting" for r in rows),
               "avg_minutes": round(sum(r["minutes_to_fix"] for r in confirmed) / len(confirmed)) if confirmed else None,
               "by_person": sorted(by_person.values(), key=lambda p: (-p["confirmed"], p["name"]))}
    return rows[:limit], summary, people
