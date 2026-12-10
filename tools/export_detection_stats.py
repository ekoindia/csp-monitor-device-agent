"""READ-ONLY report on how Vaidya's alerts behaved, to measure the false-alarm rate rule by rule.

Run it INSIDE the server container (it opens the database read-only, changes nothing, writes nothing):

    sudo docker exec -i csp-monitor python3 - < export_detection_stats.py

It prints counts per rule only: no CSP names, no CSP codes, no customer data, no keys. Paste the whole output back for analysis.
Set CSP_MONITOR_DB_PATH if the database is not at /data/monitor.db.
"""
import os
import sqlite3
import statistics
import sys

PATH = os.environ.get("CSP_MONITOR_DB_PATH", "/data/monitor.db")
conn = sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)
conn.row_factory = sqlite3.Row


def q(sql, *args):
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    except sqlite3.Error as exc:
        print("  (could not read: %s)" % exc)
        return []


def table(title, rows, cols):
    print("\n== %s" % title)
    if not rows:
        print("  (no rows)")
        return
    widths = [max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols]
    print("  " + "  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for r in rows:
        print("  " + "  ".join(str(r.get(c, "")).ljust(w) for c, w in zip(cols, widths)))


def minutes(a, b):
    from datetime import datetime
    try:
        x = datetime.fromisoformat(str(a).replace("Z", "+00:00"))
        y = datetime.fromisoformat(str(b).replace("Z", "+00:00"))
        return (y - x).total_seconds() / 60.0
    except (TypeError, ValueError):
        return None


print("Vaidya detection statistics (read-only)")
span = q("SELECT MIN(first_seen) a, MAX(last_seen) b, COUNT(*) n FROM device_issues")
print("Issues recorded: %s, from %s to %s" % (span[0]["n"], span[0]["a"], span[0]["b"]) if span else "no issues table")
print("CSPs reporting:", (q("SELECT COUNT(*) n FROM csps") or [{"n": "?"}])[0]["n"])

# 1. per rule
issues = q("SELECT csp_id, device, code, severity, confidence, status, first_seen, last_seen, resolved_at, occurrences FROM device_issues")
groups = {}
for r in issues:
    base = r["code"].split(":")[0]
    key = (r["device"], base, r["severity"], r["confidence"])
    g = groups.setdefault(key, {"n": 0, "open": 0, "csps": set(), "mins": [], "lt15": 0, "lt30": 0, "again": 0})
    g["n"] += 1
    g["csps"].add(r["csp_id"])
    if r["status"] == "OPEN":
        g["open"] += 1
    if (r["occurrences"] or 1) > 1:
        g["again"] += 1
    if r["status"] == "RESOLVED":
        m = minutes(r["first_seen"], r["resolved_at"])
        if m is not None:
            g["mins"].append(m)
            g["lt15"] += m < 15
            g["lt30"] += m < 30
rows = []
for (dev, code, sev, conf), g in sorted(groups.items(), key=lambda kv: -kv[1]["n"]):
    res = len(g["mins"])
    rows.append({"device": dev, "rule": code, "sev": sev, "conf": conf, "opened": g["n"], "still_open": g["open"], "csps": len(g["csps"]),
                 "resolved": res, "median_min": round(statistics.median(g["mins"])) if res else "-",
                 "closed_<15min": g["lt15"], "closed_<30min": g["lt30"],
                 "pct_<30min": ("%d%%" % round(100.0 * g["lt30"] / res)) if res else "-", "reopened": g["again"]})
table("1. Issues per rule (short-lived issues are the best proxy for a false alarm)", rows,
      ["device", "rule", "sev", "conf", "opened", "still_open", "csps", "resolved", "median_min", "closed_<15min", "closed_<30min", "pct_<30min", "reopened"])

# 2. what is open right now
table("2. Open right now by severity and confidence",
      q("SELECT severity, confidence, COUNT(*) n FROM device_issues WHERE status='OPEN' GROUP BY severity, confidence ORDER BY 1, 2"),
      ["severity", "confidence", "n"])

# 3. administrator verdicts
table("3. Administrator verdicts per rule (correct / wrong / unclear)",
      q("SELECT device, code, verdict, COUNT(*) n FROM diagnosis_feedback GROUP BY device, code, verdict ORDER BY device, code"),
      ["device", "code", "verdict", "n"])

# 4. what happened after people intervened
table("4. 'I fixed this' records per rule",
      q("SELECT device, code, fix_type, COUNT(*) n FROM issue_fixes GROUP BY device, code, fix_type ORDER BY device, code"),
      ["device", "code", "fix_type", "n"])
table("5. Outcomes per rule: after a fix versus resolved by itself",
      q("SELECT device, code, resolution, COUNT(*) n, ROUND(AVG(duration_s)/60.0) avg_min, SUM(recurred) recurred FROM diagnosis_outcomes "
        "GROUP BY device, code, resolution ORDER BY device, code"),
      ["device", "code", "resolution", "n", "avg_min", "recurred"])

# 6. flapping: devices that open and close the same rule many times
table("6. Rules that reopened for the same CSP 3 or more times (flapping)",
      q("SELECT device, code, COUNT(*) csps_flapping FROM (SELECT csp_id, device, code, COUNT(*) c FROM device_issues "
        "GROUP BY csp_id, device, code HAVING c >= 3) GROUP BY device, code ORDER BY 3 DESC LIMIT 25"),
      ["device", "code", "csps_flapping"])
print("\nDone. Nothing was changed.")
conn.close()
sys.exit(0)
