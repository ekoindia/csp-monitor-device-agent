"""Issues page: every open / resolved device issue across the fleet in one filterable list, fleet-wide alerts (possible
Morpho outages), and the administrator's detection settings + terminal registry import.

Reads the same device_issues rows the CSP detail page shows (no second issue store)."""
import json
from datetime import datetime, timedelta, timezone

from flask import flash, redirect, render_template, request, session, url_for

import detection_config
import detection_rules
import fixes
import outage
import printer_checks
from db import get_connection
from routes import login_required, read_access_required, ui_bp

DEVICES = {"printer": "Passbook printer", "microatm": "Micro-ATM", "biometric": "Fingerprint scanner", "gps": "GPS dongle"}
SEVERITIES = ("critical", "high", "medium", "low")
SOFTWARE_CATS = ("software",)
HW_CONFIG_CATS = ("hardware", "configuration", "consumable", "mapping", "driver", "connection")
PAGE = 100


def _cat_group(cat):
    if cat in SOFTWARE_CATS:
        return "software"
    if cat in HW_CONFIG_CATS:
        return "hardware_config"
    return "other"


def _filters(args):
    f = {k: (args.get(k) or "").strip() for k in ("device", "csp", "lho", "category", "severity", "status", "from", "to")}
    if f["device"] not in DEVICES:
        f["device"] = ""
    if f["severity"] not in SEVERITIES:
        f["severity"] = ""
    if f["status"] not in ("OPEN", "RESOLVED", "ALL"):
        f["status"] = "OPEN"
    for k in ("from", "to"):
        try:
            datetime.strptime(f[k], "%Y-%m-%d")
        except ValueError:
            f[k] = ""
    f["csp"] = f["csp"][:40]
    f["lho"] = f["lho"][:60]
    f["category"] = f["category"][:30]
    return f


def _query(conn, f, limit=None):
    sql = ("SELECT i.*, c.name AS csp_name, t.terminal_id, t.lho FROM device_issues i "
           "LEFT JOIN csps c ON c.csp_id=i.csp_id LEFT JOIN terminal_registry t ON t.csp_id=i.csp_id WHERE 1=1")
    args = []
    if f["status"] != "ALL":
        sql += " AND i.status=?"
        args.append(f["status"])
    for col, key in (("i.device", "device"), ("i.severity", "severity"), ("i.category", "category"), ("t.lho", "lho")):
        if f[key]:
            sql += f" AND {col}=?"
            args.append(f[key])
    if f["csp"]:
        sql += " AND (i.csp_id LIKE ? OR t.terminal_id LIKE ?)"
        args += [f["csp"] + "%", f["csp"] + "%"]
    if f["from"]:
        sql += " AND COALESCE(i.resolved_at, i.last_seen) >= ?"
        args.append(f["from"])
    if f["to"]:
        sql += " AND i.first_seen < ?"
        args.append((datetime.strptime(f["to"], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d"))
    sql += (" ORDER BY (i.status='OPEN') DESC, CASE i.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
            "WHEN 'medium' THEN 2 ELSE 3 END, COALESCE(i.resolved_at, i.last_seen) DESC")
    if limit:
        sql += f" LIMIT {int(limit)}"
    out = []
    for r in conn.execute(sql, args).fetchall():
        d = dict(r)
        for k in ("evidence", "actions"):
            try:
                d[k] = json.loads(d.pop(k + "_json") or "[]")
            except ValueError:
                d[k] = []
        d["group"] = _cat_group(d.get("category"))
        out.append(d)
    return out


def _summary(rows, open_alerts, resolved_recent):
    open_rows = [r for r in rows if r["status"] == "OPEN"]
    blocking = [r for r in open_rows if r["severity"] in ("critical", "high", "medium")]
    return {
        "csps": len({r["csp_id"] for r in blocking}),
        "devices": len({(r["csp_id"], r["device"]) for r in blocking}),
        "critical": sum(1 for r in open_rows if r["severity"] == "critical") + len(open_alerts),
        "software": sum(1 for r in open_rows if r["group"] == "software"),
        "hardware_config": sum(1 for r in open_rows if r["group"] == "hardware_config"),
        "outages": len(open_alerts),
        "impacting": sum(1 for r in open_rows if r.get("impact") in ("potential", "confirmed")),
        "resolved": resolved_recent,
    }


@ui_bp.route("/issues")
@read_access_required
def issues_page():
    f = _filters(request.args)
    with get_connection() as conn:
        try:                                   # resolve an outage whose scanners went quiet since the last heartbeat
            outage.evaluate(conn)
            conn.commit()
        except Exception:                      # noqa: BLE001
            pass
        rows = _query(conn, f)
        for r in rows:
            r["actionability"] = detection_rules.actionability(r)
        open_alerts = outage.alerts(conn, "OPEN")
        past_alerts = [a for a in outage.alerts(conn, limit=10) if a["status"] != "OPEN"]
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        resolved_recent = conn.execute("SELECT COUNT(*) n FROM device_issues WHERE status='RESOLVED' AND resolved_at>=?",
                                       (week_ago,)).fetchone()["n"]
        lhos = [r["lho"] for r in conn.execute("SELECT DISTINCT lho FROM terminal_registry WHERE lho IS NOT NULL "
                                               "AND lho<>'' ORDER BY lho").fetchall()]
        cats = [r["category"] for r in conn.execute("SELECT DISTINCT category FROM device_issues WHERE category IS NOT NULL "
                                                    "AND category<>'' ORDER BY category").fetchall()]
        settings = detection_config.get_all(conn)
        reg_count = printer_checks.registry_count(conn)
        reg_rows = printer_checks.registry_rows(conn, 200) if request.args.get("show_registry") else []
        open_rows = rows if f["status"] == "OPEN" else _query(conn, dict(f, status="OPEN"))
        reported = fixes.for_issues(conn, [x["id"] for x in rows[:PAGE]])
    summary = _summary(open_rows, open_alerts, resolved_recent)
    return render_template("issues.html", rows=rows[:PAGE], total=len(rows), f=f, devices=DEVICES, severities=SEVERITIES,
                           lhos=lhos, cats=cats, summary=summary, open_alerts=open_alerts, past_alerts=past_alerts,
                           reported=reported, fix_types=fixes.FIX_TYPES, settings=settings, setting_defs=detection_config.SETTINGS,
                           text_setting_defs=detection_config.TEXT_SETTINGS, act_labels=detection_rules.LABELS, reg_count=reg_count, reg_rows=reg_rows)


@ui_bp.route("/issues/settings", methods=["POST"])
@login_required
def issues_settings():
    with get_connection() as conn:
        try:
            n = detection_config.set_values(conn, request.form, session.get("admin_login") or "admin")
            conn.commit()
            flash(f"Saved ({n} change(s)).")
        except detection_config.SettingsError as e:
            flash(str(e))
    return redirect(url_for("ui.issues_page") + "#settings")


@ui_bp.route("/issues/registry", methods=["POST"])
@login_required
def issues_registry():
    upload = request.files.get("file")
    text = upload.read().decode("utf-8", "replace") if upload and upload.filename else request.form.get("csv", "")
    with get_connection() as conn:
        try:
            added, updated, skipped = printer_checks.import_csv(conn, text, session.get("admin_login") or "admin")
            conn.commit()
            flash(f"Terminal registry: {added} added, {updated} updated, {skipped} skipped. "
                  "Each CSP is re-checked on its next report.")
        except printer_checks.RegistryError as e:
            flash(str(e))
    return redirect(url_for("ui.issues_page") + "#registry")
