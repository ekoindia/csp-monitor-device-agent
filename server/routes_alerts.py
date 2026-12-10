"""Feed for the problem pop-up: the problems that are open right now, as small JSON, for the administrator and for view-only users.

The browser asks for this about once a minute (static/alerts.js) and decides when to show or repeat the pop-up. Nothing here changes
any data; it reads the same device_issues and fleet_alerts rows the Issues page shows. Low-severity items are left out: they are notes,
not problems that need someone to act. So are issues marked "monitor" (see detection_rules.actionability): only issues an RM should
act on appear in the pop-up."""
from flask import jsonify, url_for

import detection_rules
import hindi
import outage
from db import get_connection
from routes import read_access_required, ui_bp

DEVICE_LABELS = {"printer": "Passbook printer", "microatm": "Micro-ATM", "biometric": "Fingerprint scanner", "gps": "GPS dongle"}
LIMIT = 200


def _t(text):
    """The Hindi for `text` when Hindi is chosen in the top bar, else the text unchanged."""
    return hindi.translate(text) if hindi.current() == "hi" and isinstance(text, str) and text.strip() else text

LABELS = {
    "new_one": "New problem detected", "new_many": "New problems detected", "still": "Still not resolved",
    "open": "problems still open", "view": "View problems", "later": "Remind me later", "close": "Close", "new": "New",
    "more": "more", "remind": "Remind me every", "min": "min", "hour": "hour", "hours": "hours", "outage": "Possible outage",
    "desktop": "Also show desktop alerts",
}


def feed(conn):
    rows = conn.execute(
        "SELECT i.id, i.csp_id, i.device, i.severity, i.title, i.first_seen, i.code, i.confidence, i.status, c.name AS csp_name FROM device_issues i "
        "LEFT JOIN csps c ON c.csp_id=i.csp_id WHERE i.status='OPEN' AND i.severity IN ('critical','high','medium') "
        "ORDER BY CASE i.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, i.first_seen DESC LIMIT ?", (LIMIT,)).fetchall()
    items = []
    for a in outage.alerts(conn, "OPEN", limit=3):          # a possible fleet-wide outage comes first
        items.append({"id": "o%d" % a["id"], "name": _t(LABELS["outage"]), "device": "", "severity": "critical",
                      "sev_label": _t("critical"), "title": _t(a["title"]), "since": a.get("first_detected")})
    for r in rows:
        if detection_rules.actionability(dict(r)) != "action_required":
            continue                  # a warning to monitor is on the Issues page, but is not a reason to call the CSP
        items.append({"id": str(r["id"]), "name": r["csp_name"] or r["csp_id"], "csp": r["csp_id"],
                      "device": _t(DEVICE_LABELS.get(r["device"], r["device"])), "severity": r["severity"],
                      "sev_label": _t(r["severity"]), "title": _t(r["title"] or ""), "since": r["first_seen"]})
    return items


@ui_bp.route("/alerts/open.json")
@read_access_required
def alerts_open():
    with get_connection() as conn:
        items = feed(conn)
    resp = jsonify({"items": items, "issues_url": url_for("ui.issues_page"), "labels": {k: _t(v) for k, v in LABELS.items()}})
    resp.headers["Cache-Control"] = "no-store"
    return resp
