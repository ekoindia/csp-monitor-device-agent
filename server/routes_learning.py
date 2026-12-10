"""Diagnosis Outcomes page and the administrator's "was this diagnosis right?" answers. Records and describes only: nothing here
changes a diagnosis, a rule or an agent."""
import csv
import io

from flask import Response, flash, redirect, render_template, request, session, url_for

import guidance
import learning
from db import get_connection
from growth_intel import views as growth_views
from routes import is_admin, login_required, read_access_required, ui_bp


def _filters():
    """days / device / csp / lho from the query string, each validated."""
    try:
        days = max(7, min(int(request.args.get("days", 90)), 365))
    except ValueError:
        days = 90
    device = request.args.get("device", "")
    device = device if device in learning.DEVICES else ""
    csp = " ".join(request.args.get("csp", "").split())[:60]
    lho = " ".join(request.args.get("lho", "").split())[:80]
    return days, device, csp, lho


@ui_bp.route("/diagnosis-outcomes")
@read_access_required
def diagnosis_learning():
    # The "Business growth" tab shows commission and transactions for every CSP, so it is for administrators only: a read-only
    # RM / DC account asking for it simply gets the normal problems view.
    if request.args.get("view") == "growth" and is_admin():
        with get_connection() as conn:
            ctx = growth_views.growth_context(conn, request.args)
        return render_template("diagnosis_outcomes.html", view="growth", **ctx)
    if request.args.get("view") == "detect" and is_admin():
        with get_connection() as conn:
            ideas = guidance.ideas_by_device(conn)
        return render_template("diagnosis_outcomes.html", view="detect", ideas=ideas, labels=guidance.LABELS, efforts=guidance.EFFORTS)
    days, device, csp, lho = _filters()
    with get_connection() as conn:
        how_to_resolve = guidance.resolve_map(conn) if is_admin() else {}
        rows = learning.summary(conn, days, device, csp, lho)
        repeat_rows, repeat_total = learning.recurring(conn, days, device, csp, lho)
        noisy = learning.noisiest_pcs(conn, days, device, csp, lho)
        hours = learning.hour_profile(conn, days, device, csp, lho)
        lhos = learning.lho_list(conn)
        total = conn.execute("SELECT COUNT(*) n FROM diagnosis_outcomes").fetchone()["n"]
        agents = conn.execute("SELECT COUNT(DISTINCT csp_id) n FROM diagnosis_outcomes").fetchone()["n"]
        feedback = conn.execute("SELECT COUNT(*) n FROM diagnosis_feedback").fetchone()["n"]
    return render_template("diagnosis_outcomes.html", view="problems", how_to_resolve=how_to_resolve, fix_types=guidance.FIX_TYPES, rows=rows, days=days, total=total, agents=agents, feedback=feedback,
                           min_episodes=learning.MIN_EPISODES, device=device, csp=csp, lho=lho, lhos=lhos, devices=learning.DEVICES,
                           repeat_rows=repeat_rows, repeat_total=repeat_total, min_repeats=learning.MIN_REPEATS, noisy=noisy,
                           hours=hours, hours_max=max(hours) if any(hours) else 0, kinds=learning.KINDS,
                           filtered=bool(device or csp or lho))


@ui_bp.route("/diagnosis-outcomes/problem/<device>/<code>")
@read_access_required
def diagnosis_problem(device, code):
    """Drill-down: which PCs had this problem."""
    days, _d, csp, lho = _filters()
    if device not in learning.DEVICES:
        return redirect(url_for("ui.diagnosis_learning"))
    with get_connection() as conn:
        pcs = learning.per_pc(conn, device, code, days, csp, lho)
        lhos = learning.lho_list(conn)
    return render_template("diagnosis_problem.html", device=device, code=code, pcs=pcs, days=days, csp=csp, lho=lho, lhos=lhos)


def _csv_cell(v):
    """Neutralise spreadsheet formulas in text that began life on a PC."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


@ui_bp.route("/diagnosis-outcomes.csv")
@read_access_required
def diagnosis_learning_csv():
    days, device, csp, lho = _filters()
    with get_connection() as conn:
        rows = learning.summary(conn, days, device, csp, lho)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["device", "problem", "finished_cases", "pcs", "cleared_on_own", "open_now", "open_pcs", "median_minutes", "fix_tried",
                "fix_then_cleared", "fix_stayed_fixed", "came_back_3_days", "admin_correct", "admin_wrong", "admin_not_sure",
                "evidence", "kind", "observations"])
    for s in rows:
        w.writerow([s["device"], _csv_cell(s["code"]), s["episodes"], s["csps"], s["self_resolved"], s["open_now"], s["open_csps"],
                    "" if s["median_minutes"] is None else s["median_minutes"], s["fix_attempts"], s["fix_then_resolved"], s["fix_stuck"],
                    s["recurred"], s["verdicts"]["correct"], s["verdicts"]["wrong"], s["verdicts"]["unclear"], s["evidence"],
                    learning.KINDS.get(s["kind"], ""), " | ".join(t for _k, t in s["signals"])])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=diagnosis_outcomes.csv"})


@ui_bp.route("/diagnosis-outcomes/recurring.csv")
@read_access_required
def diagnosis_recurring_csv():
    days, device, csp, lho = _filters()
    with get_connection() as conn:
        rows, _total = learning.recurring(conn, days, device, csp, lho, limit=10 ** 6)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["csp_id", "name", "lho", "device", "problem", "finished_cases", "came_back_3_days", "total_hours_open", "last_seen_utc"])
    for g in rows:
        w.writerow([_csv_cell(g["csp_id"]), _csv_cell(g["name"]), _csv_cell(g["lho"]), g["device"], _csv_cell(g["code"]), g["cases"],
                    g["recurred"], g["hours"], g["last_seen"]])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=recurring_problems.csv"})


@ui_bp.route("/diagnosis-feedback", methods=["POST"])
@login_required
def diagnosis_feedback():
    admin = session.get("admin_login") or "admin"
    issue_id = request.form.get("issue_id", "")
    csp_id = None
    with get_connection() as conn:
        try:
            if not issue_id.isdigit():
                raise ValueError("That issue no longer exists.")
            issue = learning.record_feedback(conn, admin, int(issue_id), request.form.get("verdict", ""), request.form.get("note", ""))
            conn.commit()
            csp_id = issue["csp_id"]
            flash("Thank you - your answer was recorded.")
        except ValueError as err:
            conn.rollback()
            flash(str(err))
    return redirect(url_for("ui.csp_detail", csp_id=csp_id) if csp_id else url_for("ui.fleet"))


@ui_bp.route("/diagnosis-outcomes/ideas/<int:idea_id>/review", methods=["POST"])
@login_required
def review_detection_idea(idea_id):
    """A person's decision on an AI-suggested detection idea. It only records the decision: no agent changes."""
    admin = session.get("admin_login") or "admin"
    with get_connection() as conn:
        try:
            guidance.review_idea(conn, idea_id, request.form.get("status", ""), admin, request.form.get("note", ""))
            conn.commit()
            flash("Your decision was recorded.")
        except ValueError as err:
            conn.rollback()
            flash(str(err))
    return redirect(url_for("ui.diagnosis_learning", view="detect"))
