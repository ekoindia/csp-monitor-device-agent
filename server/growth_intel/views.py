"""What the Business growth tab (inside Diagnosis Outcomes) needs: filters, the matching rows and the freshness state.
Kept out of the route modules so the Diagnosis Outcomes route and the CSV / detail routes share one implementation."""
from . import analytics, ingest

SHOW_LIMIT = 300


def filters(args):
    g = lambda k, n=60: " ".join(args.get(k, "").split())[:n]            # noqa: E731
    return {"lho": g("lho"), "rm": g("rm"), "category": g("category"), "opp": g("opp"), "priority": g("priority", 10), "trend": g("trend", 20),
            "q": g("q", 40), "only": args.get("only", "0")}


def matches(r, f):
    p = r["profile"]
    if f["lho"] and p.get("lho") != f["lho"]:
        return False
    if f["rm"] and p.get("rm") != f["rm"]:
        return False
    if f["category"] and p.get("category") != f["category"]:
        return False
    if f["trend"] and r["txn"]["label"] != f["trend"]:
        return False
    if f["q"] and f["q"].lower() not in (r["code"] + " " + (r["name"] or "")).lower():
        return False
    if f["only"] == "1" and not r["opportunities"]:
        return False
    if f["opp"] and not any(o["category"] == f["opp"] for o in r["opportunities"]):
        return False
    if f["priority"] and not (r["primary"] and r["primary"]["priority"] == f["priority"]):
        return False
    return True


def state(conn):
    """-> (freshness, the latest import if it failed). A failed import never hides the previous good data."""
    last = conn.execute("SELECT * FROM gi_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    return ingest.freshness(conn), (dict(last) if last and last["status"] == "failed" else None)


def growth_context(conn, args):
    """Everything the growth tab template needs."""
    f = filters(args)
    rep = analytics.build_report(conn, fleet_only=True)
    fresh, failed = state(conn)
    ctx = {"g_impact": rep["impact"] if rep else None, "g_rep": rep, "g_fresh": fresh, "g_failed": failed, "g_f": f, "g_rows": [], "g_total": 0, "g_options": {}, "g_limit": SHOW_LIMIT,
           "g_labels": analytics.LABELS, "g_ov": None}
    if not rep:
        return ctx
    rows = [r for r in rep["rows"] if matches(r, f)]
    rows.sort(key=lambda r: (analytics.PRIORITY_RANK[r["primary"]["priority"]] if r["primary"] else 3, r["code"]))
    profiles = [r["profile"] for r in rep["rows"]]
    ctx.update(g_rows=rows[:SHOW_LIMIT], g_total=len(rows), g_ov=rep["overview"],
               g_options={"lho": sorted({p['lho'] for p in profiles if p.get('lho')}), "rm": sorted({p['rm'] for p in profiles if p.get('rm')}),
                          "category": sorted({p['category'] for p in profiles if p.get('category')}),
                          "opp": sorted({o["category"] for r in rep["rows"] for o in r["opportunities"]})})
    return ctx
