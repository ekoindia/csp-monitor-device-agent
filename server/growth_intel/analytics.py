"""Growth intelligence, step 2: deterministic business analytics and opportunity detection.

No AI. Every number comes from SQL or Python over the latest Calling Sheet snapshot (gi_* tables) and the Device Monitor tables.
It DESCRIBES and SUGGESTS; it never sends anything and never decides eligibility for a commercial offer (that stays with the
Growth Platform rules, and hardware pitches are not produced here).

Honesty rules built in:
  * only COMPLETE months are compared (a month marked partial is never used as the "current" month);
  * a fall is not called business decline when working days (login days) fell too: when login days exist for both months the comparison
    is per login day, otherwise it is labelled "monthly total" and the row says so;
  * a device problem is only linked to a business change when it overlaps the data period, and even then the wording is "possible
    link", because failed transactions are not recorded anywhere;
  * missing is never treated as zero.
"""
import json
import statistics
from datetime import date

from growth_platform.core import config as gp_config

from . import ingest

CHANGE = 0.10               # +/- 10% counts as growing / declining
BIG_DROP = 0.30
MIN_BASE = {"total_txn": 30, "matm_txn": 5, "passbook_prints": 5, "commission": 500}   # below this a % change is not meaningful
MIN_PEERS = 10
RECURRING_MIN = 3
WINDOW_DAYS = 90
DEVICE_METRIC = {"microatm": "matm_txn", "printer": "passbook_prints", "biometric": "total_txn"}
DEVICE_LABEL = {"microatm": "Micro-ATM", "printer": "Passbook printer", "biometric": "Biometric scanner", "gps": "GPS dongle"}
PRIORITY_RANK = {"High": 0, "Medium": 1, "Low": 2}
LABELS = {"growing": "Growing", "declining": "Declining", "stable": "Stable", "stopped": "Stopped", "started": "Started",
          "inactive": "No activity", "low_base": "Too small to judge", "insufficient": "Not enough data"}


def band_id(commission):
    """Same affordability bands as the Growth Platform (one source of truth)."""
    if commission is None:
        return "UNKNOWN"
    for b in gp_config.BANDS:
        if commission >= b.minimum:
            return b.id
    return "REVIVE"


# ------------------------------------------------------------------------------------------------ data
class Dataset:
    def __init__(self, snap, profiles, series, partial):
        self.snap, self.profiles, self.series, self.partial = snap, profiles, series, set(partial)
        self.months = {}
        for per_csp in series.values():
            for metric, by_month in per_csp.items():
                self.months.setdefault(metric, set()).update(by_month)

    def complete_months(self, metric):
        return sorted(m for m in self.months.get(metric, ()) if m not in self.partial)

    def latest_two(self, metric):
        """(previous, current) complete months, or None unless they are consecutive."""
        m = self.complete_months(metric)
        if len(m) < 2:
            return None
        (y1, m1), (y2, m2) = (int(m[-2][:4]), int(m[-2][5:])), (int(m[-1][:4]), int(m[-1][5:]))
        return (m[-2], m[-1]) if (y2 * 12 + m2) - (y1 * 12 + m1) == 1 else None


def load(conn, snapshot_id=None):
    snap = (conn.execute("SELECT * FROM gi_snapshots WHERE id=? AND status='ok'", (snapshot_id,)).fetchone()
            if snapshot_id else ingest.latest_snapshot(conn))
    if not snap:
        return None
    profiles = {r["csp_code"]: dict(r) for r in conn.execute("SELECT * FROM gi_csp_profile WHERE snapshot_id=?", (snap["id"],))}
    series = {}
    for r in conn.execute("SELECT csp_code, month, metric, value FROM gi_csp_monthly WHERE snapshot_id=?", (snap["id"],)):
        series.setdefault(r["csp_code"], {}).setdefault(r["metric"], {})[r["month"]] = r["value"]
    return Dataset(snap, profiles, series, json.loads(snap["partial_months"] or "[]"))


# ------------------------------------------------------------------------------------------------ trend maths
def pct_change(prev, cur):
    return None if prev is None or cur is None or prev == 0 else round((cur - prev) / prev * 100, 1)


def classify(prev, cur, min_base):
    if prev is None or cur is None:
        return "insufficient"
    if prev == 0 and cur == 0:
        return "inactive"
    if prev == 0:
        return "started"
    if cur == 0:
        return "stopped"
    if prev < min_base:
        return "low_base"
    change = (cur - prev) / prev
    return "growing" if change >= CHANGE else "declining" if change <= -CHANGE else "stable"


def trend(ds, code, metric):
    """One metric for one CSP over the latest two complete months."""
    months = ds.latest_two(metric)
    out = {"metric": metric, "label": "insufficient", "prev": None, "cur": None, "pct": None, "prev_month": None, "cur_month": None,
           "basis": "monthly_total"}
    if not months:
        return out
    by = ds.series.get(code, {}).get(metric, {})
    prev, cur = by.get(months[0]), by.get(months[1])
    out.update(prev_month=months[0], cur_month=months[1], prev=prev, cur=cur)
    if prev is None or cur is None:
        return out
    logins = ds.series.get(code, {}).get("login_days", {})
    lp, lc = logins.get(months[0]), logins.get(months[1])
    if metric != "commission" and lp and lc:                      # compare per login day when working days are known for both months
        out.update(basis="per_login_day", prev=round(prev / lp, 2), cur=round(cur / lc, 2))
        prev, cur = out["prev"], out["cur"]
        out["totals"] = [by.get(months[0]), by.get(months[1])]
    out["pct"] = pct_change(prev, cur)
    base = MIN_BASE[metric] if out["basis"] == "monthly_total" else MIN_BASE[metric] / 30
    out["label"] = classify(prev, cur, base)
    return out


# ------------------------------------------------------------------------------------------------ device context
def device_context(conn, data_as_of, today=None):
    """{csp_code: {"monitored": True, "open": [...], "recurring": [...], "overlap": {device: bool}}} for CSPs with an agent."""
    today = today or date.today()
    since = date.fromordinal(today.toordinal() - WINDOW_DAYS).isoformat()
    ctx = {r["csp_id"]: {"monitored": True, "agent_since": (r["first_seen"] or "")[:10], "open": [], "recurring": [], "overlap": {}}
           for r in conn.execute("SELECT csp_id, first_seen FROM csps")}
    cutoff = data_as_of or ""

    def began_by_data_end(first):
        """The problem started on or before the newest date in the sheet, so it could have touched the measured months."""
        return bool(cutoff) and (first or "")[:10] <= cutoff

    for r in conn.execute("SELECT csp_id, device, code, first_seen FROM device_issues WHERE status='OPEN'"):
        c = ctx.get(r["csp_id"])
        if c is None:
            continue
        c["open"].append({"device": r["device"], "code": r["code"], "since": (r["first_seen"] or "")[:10]})
        c["overlap"][r["device"]] = c["overlap"].get(r["device"], False) or began_by_data_end(r["first_seen"])
    groups = {}
    for r in conn.execute("SELECT csp_id, device, code, first_seen FROM diagnosis_outcomes WHERE resolved_at>=?", (since,)):
        groups.setdefault((r["csp_id"], r["device"], r["code"]), []).append((r["first_seen"] or "")[:10])
    for (csp, dev, code), firsts in groups.items():
        c = ctx.get(csp)
        if c is None or len(firsts) < RECURRING_MIN:
            continue
        c["recurring"].append({"device": dev, "code": code, "cases": len(firsts), "latest": max(firsts)})
        c["overlap"][dev] = c["overlap"].get(dev, False) or any(began_by_data_end(f) for f in firsts)
    return ctx


def diagnosis_summary(code, ctx):
    """-> (text, level). level: none | clean | after_data | possible_link. 'possible_link' is never 'confirmed'."""
    c = ctx.get(code)
    if not c:
        return "Not monitored (no agent)", "none"
    items = c["recurring"] + c["open"]
    if not items:
        return "No device issues recorded", "clean"
    linked = [i for i in items if c["overlap"].get(i["device"])]
    if linked:
        i = linked[0]
        return f"{'Recurring' if 'cases' in i else 'Open'} {DEVICE_LABEL.get(i['device'], i['device'])} issue ({i['code']})", "possible_link"
    return "Issues recorded, but after the sheet's data period", "after_data"


# ------------------------------------------------------------------------------------------------ opportunities
def _opp(category, action, evidence, priority, confidence, kind="business"):
    return {"category": category, "action": action, "evidence": evidence, "priority": priority, "confidence": confidence, "kind": kind,
            "eligibility": "Not checked (no commercial offer is made from this page)"}


def _fmt(t):
    if t["pct"] is None:
        return "no comparable figure"
    return f"{t['pct']:+.1f}% ({t['prev']:g} to {t['cur']:g}{' per login day' if t['basis'] == 'per_login_day' else ''})"


def analyse_csp(ds, code, ctx, medians):
    p = ds.profiles.get(code, {})
    t, m, pr, c = (trend(ds, code, k) for k in ("total_txn", "matm_txn", "passbook_prints", "commission"))
    band = band_id(c["prev"])
    diag_text, level = diagnosis_summary(code, ctx)
    devs = ctx.get(code, {"open": [], "recurring": [], "overlap": {}})
    linked = {i["device"] for i in devs["open"] + devs["recurring"] if devs["overlap"].get(i["device"])}
    limits = []
    if t["basis"] == "monthly_total":
        limits.append("Login days are not available for two complete months, so a fall in working days cannot be ruled out.")
    if t["label"] == "low_base":
        limits.append("The earlier month's volume is too small for a percentage to be meaningful.")
    opps = []

    def conf(*ts):
        ok = all(x["label"] not in ("insufficient", "low_base") for x in ts)
        return "Medium" if ok else "Low"

    # 1. falling business
    if t["label"] in ("declining", "stopped") and (t["prev"] or 0) >= (MIN_BASE["total_txn"] if t["basis"] == "monthly_total" else 1):
        big = t["label"] == "stopped" or (t["pct"] is not None and t["pct"] <= -BIG_DROP * 100)
        valuable = band in ("STRONG", "MID")
        if "biometric" in linked or "microatm" in linked:
            dev = "biometric" if "biometric" in linked else "microatm"
            opps.append(_opp("Device Reliability",
                             f"Investigate and resolve the {DEVICE_LABEL[dev]} issue through the support process, then watch next month's transactions for recovery.",
                             [f"Total transactions {_fmt(t)}.", f"{diag_text}. This is a possible link only: failed transactions are not recorded."] + limits,
                             "High" if valuable or band == "LOW" else "Medium", conf(t), "technical"))
        else:
            note = ["No device issue is linked to this period."] if level in ("clean", "after_data") else ["This CSP has no agent, so device health is unknown."]
            opps.append(_opp("Customer Engagement",
                             "Business-development call: ask about footfall, local competition and service availability; consider customer-awareness support or operator training.",
                             [f"Total transactions {_fmt(t)}."] + note + limits,
                             "High" if big and valuable else "Medium", conf(t)))
    # 2. micro-ATM present but not used / falling
    if p.get("matm_status") == "Yes":
        if m["label"] == "inactive" and (t["cur"] or 0) > 0:
            dev_note = f"{diag_text}." if "microatm" in linked else "No Micro-ATM issue is linked to this period."
            opps.append(_opp("Device Reliability" if "microatm" in linked else "Micro-ATM Transaction Growth",
                             "The Micro-ATM shows no transactions for two complete months while other services are active: confirm the device works and refresh operator training.",
                             [f"Micro-ATM transactions: 0 in {m['prev_month']} and 0 in {m['cur_month']}.", dev_note],
                             "Medium", "Medium", "technical" if "microatm" in linked else "business"))
        elif m["label"] in ("declining", "stopped") and (m["prev"] or 0) >= MIN_BASE["matm_txn"]:
            opps.append(_opp("Transaction Recovery", "Find out why Micro-ATM use fell; check device health first, then customer demand.",
                             [f"Micro-ATM transactions {_fmt(m)}."] + ([f"{diag_text}."] if "microatm" in linked else []), "Medium", conf(m)))
    # 3. passbook printing
    if p.get("printer_status") == "Yes":
        if pr["label"] in ("declining", "stopped") and (pr["prev"] or 0) >= MIN_BASE["passbook_prints"]:
            opps.append(_opp("Device Reliability" if "printer" in linked else "Passbook Printing Growth",
                             "Check the printer is working and mapped correctly, and whether the operator needs service-awareness support.",
                             [f"Passbook prints {_fmt(pr)}."] + ([f"{diag_text}."] if "printer" in linked else []), "Medium", conf(pr),
                             "technical" if "printer" in linked else "business"))
        elif pr["label"] == "inactive":
            opps.append(_opp("Passbook Printing Growth", "A printer is recorded but no passbooks were printed in two complete months: confirm it is in use.",
                             [f"Passbook prints: 0 in {pr['prev_month']} and 0 in {pr['cur_month']}."], "Low", "Medium"))
    # 4. commission
    if c["label"] in ("declining", "stopped") and (c["prev"] or 0) >= MIN_BASE["commission"]:
        opps.append(_opp("Commission Improvement", "Review which activities fell (transactions, Micro-ATM, passbook) and agree a focus for the next month.",
                         [f"Commission {_fmt(c)} between {c['prev_month']} and {c['cur_month']}.", "Gross versus net commission is not distinguished in the sheet."],
                         "High" if band in ("STRONG", "MID") and c["pct"] <= -BIG_DROP * 100 else "Medium", conf(c)))
    # 5. inactive terminal
    if (p.get("terminal_status") or "").lower() == "inactive" or (t["label"] == "inactive" and c["label"] in ("inactive", "stopped")):
        opps.append(_opp("Operational Support", "Reactivation call: check login, device and onboarding status.",
                         [f"Terminal status: {p.get('terminal_status') or 'unknown'}.", f"Total transactions: {t['prev']} then {t['cur']}."],
                         "Medium" if band in ("STRONG", "MID", "LOW") else "Low", "Medium"))
    # 6. stable but below peers
    med = medians.get(p.get("category"))
    if c["label"] == "stable" and med and c["cur"] and c["cur"] < 0.5 * med["median"] and med["peers"] >= MIN_PEERS:
        opps.append(_opp("Income Growth", f"Commission is steady but under half of the {p.get('category')} median (about {med['median']:,.0f}): agree a growth plan.",
                         [f"Commission {c['cur']:,.0f} in {c['cur_month']} against a category median of {med['median']:,.0f} across {med['peers']} peers."], "Low", "Medium"))
    # 7. improving
    if t["label"] == "growing" and c["label"] == "growing":
        opps.append(_opp("Sustain Growth", "Learn what this operator is doing well and share it with similar operators.",
                         [f"Total transactions {_fmt(t)}.", f"Commission {_fmt(c)}."], "Low", conf(t, c)))

    opps.sort(key=lambda o: PRIORITY_RANK[o["priority"]])
    return {"code": code, "profile": p, "txn": t, "matm": m, "passbook": pr, "commission": c, "band": band, "diagnosis": diag_text,
            "diagnosis_level": level, "opportunities": opps, "primary": opps[0] if opps else None,
            "login_days": ds.series.get(code, {}).get("login_days", {}), "monitored": code in ctx}


def category_medians(ds):
    per = {}
    for code, p in ds.profiles.items():
        cm = ds.latest_two("commission")
        if not cm:
            return {}
        v = ds.series.get(code, {}).get("commission", {}).get(cm[1])
        if v is not None and p.get("category"):
            per.setdefault(p["category"], []).append(v)
    return {k: {"median": statistics.median(v), "peers": len(v)} for k, v in per.items()}


# ------------------------------------------------------------------------------------------------ did the agent help?
IMPACT_METRICS = ("total_txn", "matm_txn", "passbook_prints", "commission")
BEFORE_MONTHS = 3
MIN_FLEET_FOR_SUMMARY, MIN_CONTROL = 5, 20


def _mean(vals):
    return sum(vals) / len(vals) if vals else None


def impact_for(ds, code, install_month, metrics=IMPACT_METRICS):
    """A CSP's figures averaged over up to three complete months BEFORE the agent's first month and over every complete month AFTER it.
    The install month itself is left out: the agent covered only part of it."""
    out = {}
    for metric in metrics:
        complete = ds.complete_months(metric)
        before_m = [m for m in complete if m < install_month][-BEFORE_MONTHS:]
        after_m = [m for m in complete if m > install_month]
        by = ds.series.get(code, {}).get(metric, {})
        b, a = [by[m] for m in before_m if m in by], [by[m] for m in after_m if m in by]
        entry = {"before_months": before_m, "after_months": after_m, "before_avg": _mean(b), "after_avg": _mean(a), "pct": None}
        if b and a and entry["before_avg"] >= MIN_BASE[metric]:
            entry["pct"] = pct_change(entry["before_avg"], entry["after_avg"])
        out[metric] = entry
    return out


def impact_status(ds, install_month):
    """'ok' when the sheet has a complete month on both sides of the install month; otherwise the reason it cannot be measured yet."""
    if not install_month:
        return "no_install_date"
    complete = ds.complete_months("total_txn")
    if not [m for m in complete if m > install_month]:
        return "waiting"
    if not [m for m in complete if m < install_month]:
        return "no_before"
    return "ok"


def impact_summary(ds, rows):
    """Fleet CSPs against the other CSPs in the sheet over the same calendar months (the other CSPs use the median agent start month).
    An observed difference only: it does not prove the agent caused it."""
    fleet = [r for r in rows if r["monitored"] and r.get("in_sheet", True) and r["impact"]["agent_since"]]
    complete = ds.complete_months("total_txn")
    out = {"status": "no_fleet", "fleet_n": len(fleet), "metrics": {}, "latest_complete_month": complete[-1] if complete else None}
    if not fleet:
        return out
    installs = sorted(r["impact"]["agent_since"][:7] for r in fleet)
    ref = installs[len(installs) // 2]
    out.update(status=impact_status(ds, ref), reference_month=ref, earliest_start=installs[0])
    if out["status"] != "ok":
        return out
    fleet_codes = {r["code"] for r in fleet}
    controls = [c for c in ds.profiles if c not in fleet_codes]
    for metric in IMPACT_METRICS:
        f = [r["impact"]["metrics"][metric]["pct"] for r in fleet if r["impact"]["metrics"][metric]["pct"] is not None]
        c = [e["pct"] for e in (impact_for(ds, code, ref, (metric,))[metric] for code in controls) if e["pct"] is not None]
        enough = len(f) >= MIN_FLEET_FOR_SUMMARY and len(c) >= MIN_CONTROL
        entry = {"fleet_n": len(f), "control_n": len(c), "enough": enough}
        if enough:
            entry.update(fleet_median=round(statistics.median(f), 1), control_median=round(statistics.median(c), 1))
            entry["difference"] = round(entry["fleet_median"] - entry["control_median"], 1)
        out["metrics"][metric] = entry
    return out


def build_report(conn, today=None, fleet_only=False):
    """fleet_only: keep only the CSPs listed on the Fleet page (those with an agent). The other CSPs still serve as the comparison group
    for the agent-impact summary, but are never listed."""
    ds = load(conn)
    if not ds:
        return None
    ctx = device_context(conn, ds.snap["data_as_of"], today)
    medians = category_medians(ds)
    # On the Fleet view every CSP on the Fleet page is listed, even one the imported sheet does not have (it then shows no business numbers),
    # so the count here always equals the Fleet page's count.
    codes = sorted(set(ds.profiles) | set(ctx)) if fleet_only else sorted(ds.profiles)
    rows = [analyse_csp(ds, code, ctx, medians) for code in codes]
    names = {r["csp_id"]: r["name"] for r in conn.execute("SELECT csp_id, name FROM csps")}
    # AI-written explanations are shown only while they describe THIS snapshot's data (matched by content hash)
    notes = {r["csp_code"]: dict(r) for r in conn.execute("SELECT * FROM gi_ai_notes WHERE source_sha256=?", (ds.snap["content_sha256"],))}
    for r in rows:
        r["name"] = names.get(r["code"])
        r["in_sheet"] = r["code"] in ds.profiles
        r["ai_note"] = notes.get(r["code"])
        r["impact"] = {"agent_since": (ctx.get(r["code"]) or {}).get("agent_since", ""), "status": None, "metrics": {}}
        if r["monitored"]:
            since = r["impact"]["agent_since"]
            r["impact"]["status"] = impact_status(ds, since[:7])
            r["impact"]["metrics"] = impact_for(ds, r["code"], since[:7]) if since else {}
    impact = impact_summary(ds, rows)
    fleet_total = conn.execute("SELECT COUNT(*) n FROM csps").fetchone()["n"]
    in_sheet = sum(1 for r in rows if r["monitored"] and r["in_sheet"])
    if fleet_only:
        rows = [r for r in rows if r["monitored"]]
    ov = overview(rows)
    ov.update(fleet_total=fleet_total, fleet_in_sheet=in_sheet, fleet_not_in_sheet=fleet_total - in_sheet)
    return {"dataset": ds, "rows": rows, "overview": ov, "medians": medians, "impact": impact}


def overview(rows):
    n = len(rows)
    count = lambda f: sum(1 for r in rows if f(r))                                   # noqa: E731
    cats = lambda c: count(lambda r: any(o["category"] == c for o in r["opportunities"]))   # noqa: E731
    return {"total": n,
            "txn_growing": count(lambda r: r["txn"]["label"] == "growing"), "txn_declining": count(lambda r: r["txn"]["label"] in ("declining", "stopped")),
            "txn_stable": count(lambda r: r["txn"]["label"] == "stable"),
            "commission_declining": count(lambda r: r["commission"]["label"] in ("declining", "stopped")),
            "commission_growing": count(lambda r: r["commission"]["label"] == "growing"),
            "monitored": count(lambda r: r["monitored"]),
            "recurring_device": count(lambda r: r["diagnosis_level"] in ("possible_link", "after_data")),
            "possible_disruption": count(lambda r: r["diagnosis_level"] == "possible_link" and r["txn"]["label"] in ("declining", "stopped")),
            "needs_business_support": count(lambda r: r["primary"] and r["primary"]["kind"] == "business" and r["primary"]["priority"] != "Low"),
            "needs_technical": count(lambda r: any(o["kind"] == "technical" for o in r["opportunities"])),
            "with_opportunity": count(lambda r: bool(r["opportunities"])), "high": count(lambda r: r["primary"] and r["primary"]["priority"] == "High"),
            "inactive": cats("Operational Support"), "ai_notes": count(lambda r: bool(r.get("ai_note")))}
