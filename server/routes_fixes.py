"""'I fixed this' routes. Open to the administrator and to signed-in viewers (technicians): the only thing a viewer can write is this
one record, which changes no device, rule or issue. The report page is read-only."""
import csv
import io

from flask import Response, flash, redirect, render_template, request, session, url_for

import fixes
import users
from db import get_connection
from routes import read_access_required, ui_bp


def _back():
    nxt = request.form.get("next", "")
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        return url_for("ui.issues_page")
    return request.script_root + nxt


@ui_bp.route("/issues/<int:issue_id>/fixed", methods=["POST"])
@read_access_required
def issue_fixed(issue_id):
    login = session.get("admin_login") or ""
    with get_connection() as conn:
        person = users.get(conn, login) or {}
        try:
            fixes.record(conn, issue_id, login, person.get("full_name"), request.form.get("fix_type", ""), request.form.get("note", ""))
            conn.commit()
            flash("Thank you. It is recorded. The agent will re-check and the dashboard will show whether the problem cleared.")
        except fixes.FixError as e:
            flash(str(e))
    return redirect(_back())


def _csv_cell(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


@ui_bp.route("/fixes")
@read_access_required
def fixes_page():
    person, state = request.args.get("person", "")[:40], request.args.get("state", "")[:20]
    with get_connection() as conn:
        rows, summary, people = fixes.report(conn, person, state)
    return render_template("fixes.html", rows=rows, s=summary, people=people, person=person, state=state, fix_types=fixes.FIX_TYPES)


@ui_bp.route("/fixes.csv")
@read_access_required
def fixes_csv():
    with get_connection() as conn:
        rows, _, _ = fixes.report(conn, request.args.get("person", "")[:40], request.args.get("state", "")[:20], limit=100000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["reported_at", "csp_id", "device", "problem", "fixed_by", "what_was_done", "note", "minutes_from_problem_to_report", "system_check"])
    for r in rows:
        w.writerow([r["reported_at"], _csv_cell(r["csp_id"]), r["device"], _csv_cell(r["issue_title"]), _csv_cell(r["fixed_by_name"] or r["fixed_by"]),
                    r["fix_label"], _csv_cell(r["note"]), r["minutes_to_fix"], r["state_label"]])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=fixes.csv"})
