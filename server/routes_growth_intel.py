"""Business growth routes (administrators only): the CSV download, the per-CSP page and a redirect from the first URL.
The tab itself lives inside Diagnosis Outcomes (routes_learning.py, ?view=growth). Read-only: nothing here sends a message, makes an
offer, or changes any CSP, device or rule."""
import csv
import io
import re

from flask import Response, abort, redirect, render_template, request, url_for

from db import get_connection
from growth_intel import analytics, views
from routes import login_required, ui_bp

CODE = re.compile(r"^\d[A-Z]\d{6}$")


def _csv_cell(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


@ui_bp.route("/growth-opportunities")
@login_required
def growth_opportunities():
    """The first version lived here; it is now a tab of Diagnosis Outcomes."""
    return redirect(url_for("ui.diagnosis_learning", view="growth", **request.args))


@ui_bp.route("/diagnosis-outcomes/growth.csv")
@login_required
def growth_csv():
    f = views.filters(request.args)
    with get_connection() as conn:
        rep = analytics.build_report(conn, fleet_only=True)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["csp_code", "name", "lho", "rm", "category", "txn_prev_month", "txn_cur_month", "txn_prev", "txn_cur", "txn_change_pct", "txn_trend",
                "commission_prev", "commission_cur", "commission_change_pct", "commission_trend", "diagnosis", "opportunity", "priority", "confidence",
                "kind", "rules_baseline_action", "ai_suggested_action", "ai_explanation", "in_calling_sheet"])
    for r in (rep["rows"] if rep else []):
        if not views.matches(r, f):
            continue
        t, c, o, p = r["txn"], r["commission"], r["primary"], r["profile"]
        w.writerow([_csv_cell(r["code"]), _csv_cell(r["name"]), _csv_cell(p.get("lho")), _csv_cell(p.get("rm")), _csv_cell(p.get("category")),
                    t["prev_month"], t["cur_month"], t["prev"], t["cur"], t["pct"], analytics.LABELS[t["label"]], c["prev"], c["cur"], c["pct"],
                    analytics.LABELS[c["label"]], r["diagnosis"], o["category"] if o else "", o["priority"] if o else "", o["confidence"] if o else "",
                    o["kind"] if o else "", _csv_cell(o["action"]) if o else "",
                    _csv_cell((r.get("ai_note") or {}).get("action_text")), _csv_cell((r.get("ai_note") or {}).get("text")),
                    "yes" if r["in_sheet"] else "no"])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=business_growth.csv"})


@ui_bp.route("/diagnosis-outcomes/growth/<code>")
@login_required
def growth_csp(code):
    if not CODE.match(code):
        abort(404)
    with get_connection() as conn:
        rep = analytics.build_report(conn, fleet_only=True)
        fresh, failed = views.state(conn)
        ctx = analytics.device_context(conn, rep["dataset"].snap["data_as_of"]) if rep else {}
    row = next((r for r in (rep["rows"] if rep else []) if r["code"] == code), None)
    if not row:
        abort(404)
    ds = rep["dataset"]
    series = ds.series.get(code, {})
    metrics = [("total_txn", "Total transactions"), ("matm_txn", "Micro-ATM transactions"), ("passbook_prints", "Passbook prints"),
               ("login_days", "Login days"), ("commission", "Commission (Rs)")]
    table = []
    for key, label in metrics:
        months = sorted(ds.months.get(key, ()))
        vals = [series.get(key, {}).get(m) for m in months]
        top = max([v for v in vals if v is not None] + [0]) or 1
        table.append({"label": label, "cells": [{"month": m, "value": v, "partial": m in ds.partial, "width": int((v or 0) / top * 100)}
                                                for m, v in zip(months, vals)]})
    return render_template("growth_csp.html", r=row, table=table, fresh=fresh, failed=failed, devices=ctx.get(code), labels=analytics.LABELS,
                           device_label=analytics.DEVICE_LABEL, medians=rep["medians"], impact=rep["impact"])
