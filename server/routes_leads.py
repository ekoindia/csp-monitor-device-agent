"""Call leads page (administrator can log and change leads; view-only users can read and download): log a lead during an install call, move it along, download the list."""
import csv
import io

from flask import Response, flash, redirect, render_template, request, session, url_for

import leads
from db import get_connection
from routes import login_required, read_access_required, ui_bp


def _csv_cell(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def _filters():
    return {k: request.args.get(k, "")[:20] for k in ("device", "status", "source")}


@ui_bp.route("/call-leads")
@read_access_required
def leads_page():
    f = _filters()
    with get_connection() as conn:
        rows, summary = leads.listing(conn, **f)
        known = {r["csp_id"]: r["name"] for r in conn.execute("SELECT csp_id, name FROM csps").fetchall()}
        events = {r["id"]: leads.history(conn, r["id"]) for r in rows[:200]}
    prefill = request.args.get("csp", "").strip().upper()[:12]
    return render_template("leads.html", rows=rows[:200], total=len(rows), s=summary, f=f, devices=leads.DEVICES, statuses=leads.STATUSES,
                           sources=leads.SOURCES, events=events, prefill=prefill, prefill_name=known.get(prefill))


@ui_bp.route("/call-leads/add", methods=["POST"])
@login_required
def leads_add():
    with get_connection() as conn:
        try:
            c, u = leads.add(conn, session.get("admin_login") or "admin", request.form.get("csp_id", ""), request.form.getlist("device"),
                             request.form.get("status", "interested"), request.form.get("note", ""), request.form.get("source", "install_call"))
            conn.commit()
            flash("Saved: %d new lead(s)%s." % (c, ", %d updated" % u if u else ""))
        except leads.LeadError as e:
            flash(str(e))
    return redirect(url_for("ui.leads_page"))


@ui_bp.route("/call-leads/<int:lead_id>/status", methods=["POST"])
@login_required
def leads_status(lead_id):
    with get_connection() as conn:
        try:
            leads.update_status(conn, session.get("admin_login") or "admin", lead_id, request.form.get("status", ""), request.form.get("note", ""))
            conn.commit()
            flash("Lead updated.")
        except leads.LeadError as e:
            flash(str(e))
    return redirect(url_for("ui.leads_page"))


@ui_bp.route("/call-leads.csv")
@read_access_required
def leads_csv():
    with get_connection() as conn:
        rows, _ = leads.listing(conn, **_filters())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["csp_id", "csp_name", "device", "status", "source", "note", "created_by", "created_at", "updated_at"])
    for r in rows:
        w.writerow([_csv_cell(r["csp_id"]), _csv_cell(r["csp_name"]), r["device_label"], r["status_label"], r["source_label"], _csv_cell(r["note"]),
                    _csv_cell(r["created_by"]), r["created_at"], r["updated_at"]])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=call_leads.csv"})
