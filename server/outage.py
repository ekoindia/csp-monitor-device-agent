"""Fleet-wide detection of a possible Morpho / IDEMIA service outage.

Why this lives on the server: one PC can only see its own scanner. When Morpho's online service (device management /
key server) has a problem, many RD services switch from READY to NOT READY at about the same time while the PCs are
online and the scanners connected. Only the server sees all of them.

Inputs: the RD state each agent already reports for its fingerprint scanner (an explicit `rd_state` from agent 2.4.0,
or the status text older agents send, so this works across the fleet without an agent update).

Rules (all thresholds admin-editable, see detection_config.py):
  * Only CHANGES are stored (rd_state_changes), never a row per heartbeat.
  * Counted: Morpho scanners that went READY -> NOT READY inside the window, whose agent is ONLINE and which are still
    NOT READY. A scanner that was never READY (some report NOT READY until first use) is never counted.
  * Not counted: CSPs whose agent stopped reporting (internet / PC problem; listed as evidence), unplugged scanners
    (individual fault), RD services that do not answer at all (local service problem).
  * An alert opens only when the count >= outage_min_scanners AND the share of monitored scanners >= outage_min_percent.
  * There is no Morpho status endpoint to check against, so the alert is always labelled a POSSIBLE outage.
  * One OPEN alert at a time: later reports update it (never a duplicate). It resolves once fewer than half the minimum
    of its scanners are still NOT READY.
"""
import json
import math
from datetime import datetime, timezone, timedelta

import detection_config
from events import record_event

KIND = "morpho_outage"
READY, NOT_READY, NO_ANSWER = "READY", "NOT_READY", "NO_ANSWER"
STATES = (READY, NOT_READY, NO_ANSWER)
_MORPHO = ("morpho", "idemia", "sagem", "mso1300", "mso 1300", "l1rd", "l1 rd")
INDIVIDUAL_AFTER_MINUTES = 30


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dt(value):
    try:
        d = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def is_morpho(bio):
    text = " ".join(str(bio.get(k) or "") for k in ("status", "resolved_name", "name", "make")).lower()
    return any(m in text for m in _MORPHO)


def rd_state_from(bio):
    """READY / NOT_READY / NO_ANSWER, or None when the report says nothing about the RD service (or no scanner is
    connected). Agent 2.4.0+ sends `rd_state`; older agents only the status text, which deep_checks.py writes."""
    if not isinstance(bio, dict) or not bio.get("present"):
        return None
    explicit = bio.get("rd_state")
    if explicit in STATES:
        return explicit
    text = str(bio.get("status") or "").lower()
    if "not ready" in text:
        return NOT_READY
    if "is ready" in text or "confirmed by the rd service" in text:
        return READY
    if "rd service is not answering" in text:
        return NO_ANSWER
    return None


def record(conn, csp_id, bio, now=None):
    """Store this CSP's Morpho RD state if it changed. Returns True when it changed (worth re-evaluating the fleet)."""
    if not isinstance(bio, dict):
        return False                              # an older agent that does not report the scanner at all
    now = now or _now()
    new = rd_state_from(bio) if is_morpho(bio) else None
    row = conn.execute("SELECT biometric_rd_state FROM csps WHERE csp_id=?", (csp_id,)).fetchone()
    old = row["biometric_rd_state"] if row else None
    if new == old:
        return False
    conn.execute("UPDATE csps SET biometric_rd_state=?, biometric_rd_since=? WHERE csp_id=?", (new, now, csp_id))
    if new is not None:
        conn.execute("INSERT INTO rd_state_changes (csp_id, old_state, new_state, changed_at) VALUES (?,?,?,?)",
                     (csp_id, old, new, now))
    return True


def _lho_map(conn):
    try:
        return {r["csp_id"]: r["lho"] for r in conn.execute("SELECT csp_id, lho FROM terminal_registry").fetchall()}
    except Exception:
        return {}


def _open_alert(conn):
    return conn.execute("SELECT * FROM fleet_alerts WHERE kind=? AND status='OPEN' ORDER BY id DESC LIMIT 1",
                        (KIND,)).fetchone()


def evaluate(conn, now=None):
    """Open, update or resolve the fleet alert from the current data. Returns the open alert row (or None)."""
    now = now or _now()
    now_dt = _dt(now)
    cfg = detection_config.get_all(conn)
    window_start = (now_dt - timedelta(minutes=cfg["outage_window_minutes"])).isoformat(timespec="seconds")
    online_cut = now_dt - timedelta(minutes=cfg["outage_online_minutes"])

    csps = {r["csp_id"]: dict(r) for r in conn.execute(
        "SELECT csp_id, name, last_seen, biometric_rd_state, biometric_rd_since FROM csps "
        "WHERE biometric_rd_state IS NOT NULL").fetchall()}

    def online(c):
        seen = _dt(c.get("last_seen"))
        return bool(seen and seen >= online_cut)

    monitored = [c for c in csps.values() if online(c) and c["biometric_rd_state"] in (READY, NOT_READY)]
    drops = conn.execute(
        "SELECT csp_id, MIN(changed_at) AS first_at, MAX(changed_at) AS last_at FROM rd_state_changes "
        "WHERE old_state=? AND new_state=? AND changed_at>=? GROUP BY csp_id", (READY, NOT_READY, window_start)).fetchall()
    affected, went_offline = [], []
    for d in drops:
        c = csps.get(d["csp_id"])
        if not c or c["biometric_rd_state"] != NOT_READY:
            continue                                   # already READY again (a blip) or no longer a Morpho scanner
        if online(c):
            affected.append({"csp_id": d["csp_id"], "name": c.get("name") or "", "changed_at": d["last_at"]})
        else:
            went_offline.append(d["csp_id"])
    pct = round(len(affected) * 100.0 / len(monitored), 1) if monitored else 0.0
    condition = len(affected) >= cfg["outage_min_scanners"] and pct >= cfg["outage_min_percent"]
    alert = _open_alert(conn)

    if not condition and alert is None:
        return None
    lhos = _lho_map(conn)
    if alert is not None:
        try:
            previous = {a["csp_id"]: a for a in json.loads(alert["affected_json"] or "[]")}
        except ValueError:
            previous = {}
    else:
        previous = {}
    merged = dict(previous)
    for a in affected:
        merged.setdefault(a["csp_id"], a)
    still = [cid for cid in merged if (csps.get(cid) or {}).get("biometric_rd_state") == NOT_READY and online(csps[cid])]

    if alert is not None and not condition:
        if len(still) < max(1, math.ceil(cfg["outage_min_scanners"] / 2)):
            conn.execute("UPDATE fleet_alerts SET status='RESOLVED', resolved_at=?, updated_at=? WHERE id=?",
                         (now, now, alert["id"]))
            record_event(conn, "*", "morpho_outage_resolved",
                         f"{len(merged)} scanner(s) were affected; {len(still)} still NOT READY")
            return None
        evidence = json.loads(alert["evidence_json"] or "[]")
        evidence = [e for e in evidence if not e.startswith("Still NOT READY now:")]
        evidence.append(f"Still NOT READY now: {len(still)} of the {len(merged)} affected scanners")
        conn.execute("UPDATE fleet_alerts SET evidence_json=?, updated_at=? WHERE id=?",
                     (json.dumps(evidence), now, alert["id"]))
        return _open_alert(conn)

    # condition holds: open a new alert or widen the open one
    rows = sorted(merged.values(), key=lambda a: a["changed_at"])
    for a in rows:
        a["lho"] = lhos.get(a["csp_id"]) or ""
    first, last = rows[0]["changed_at"], rows[-1]["changed_at"]
    spread = max(1, round(((_dt(last) - _dt(first)).total_seconds()) / 60.0)) if _dt(first) and _dt(last) else 0
    known_lhos = sorted({a["lho"] for a in rows if a["lho"]})
    n, k = len(rows), len({a["csp_id"] for a in rows})
    big = n >= 2 * cfg["outage_min_scanners"] and pct >= min(100, 2 * cfg["outage_min_percent"])
    confidence = "likely" if big else "possible"
    title = (f"Possible Morpho Service Outage - {n} scanners across {k} CSP locations became NOT READY "
             f"within {spread} minute{'' if spread == 1 else 's'}")
    root_cause = ("Many Morpho RD services switched from READY to NOT READY at about the same time while their PCs "
                  "were online and the scanners connected. That pattern points to the Morpho / IDEMIA online service "
                  "(device management / key server) or the network path to it, not to the scanners. Not verified "
                  "against Morpho's servers: no status endpoint is available, so this is a possible outage.")
    evidence = [
        f"{len(affected)} of {len(monitored)} monitored Morpho scanners ({pct}%) went READY -> NOT READY in the last "
        f"{cfg['outage_window_minutes']} minutes",
        f"First change {first}, last change {last} (UTC)",
        "Every counted agent was online and reported the scanner as connected (so not an internet or cable problem)",
    ]
    if known_lhos:
        evidence.append("LHOs affected: " + ", ".join(known_lhos[:10]))
    if went_offline:
        evidence.append(f"{len(went_offline)} other CSP(s) went NOT READY and then stopped reporting - not counted "
                        "(internet or PC problem)")
    evidence.append(f"Thresholds: at least {cfg['outage_min_scanners']} scanners and {cfg['outage_min_percent']}% "
                    f"of monitored scanners within {cfg['outage_window_minutes']} minutes")
    evidence.append(f"Still NOT READY now: {len(still)} of the {n} affected scanners")
    values = ("critical", confidence, title, root_cause, n, k, len(monitored), json.dumps(rows[:500]),
              json.dumps(evidence), last, now)
    if alert is None:
        conn.execute("INSERT INTO fleet_alerts (severity, confidence, title, root_cause, scanners, locations, monitored, "
                     "affected_json, evidence_json, last_detected, updated_at, kind, status, first_detected) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'OPEN', ?)", values + (KIND, first))
        record_event(conn, "*", "morpho_outage_suspected", title)
    else:
        conn.execute("UPDATE fleet_alerts SET severity=?, confidence=?, title=?, root_cause=?, scanners=?, locations=?, "
                     "monitored=?, affected_json=?, evidence_json=?, last_detected=?, updated_at=? WHERE id=?",
                     values + (alert["id"],))
    return _open_alert(conn)


# ------------------------------------------------------------------------------------------------ reading
def _parse(row):
    d = dict(row)
    for k in ("affected", "evidence"):
        try:
            d[k] = json.loads(d.pop(k + "_json") or "[]")
        except ValueError:
            d[k] = []
    return d


def alerts(conn, status=None, limit=50):
    sql, args = "SELECT * FROM fleet_alerts", []
    if status:
        sql += " WHERE status=?"
        args.append(status)
    sql += " ORDER BY (status='OPEN') DESC, last_detected DESC LIMIT ?"
    return [_parse(r) for r in conn.execute(sql, args + [limit]).fetchall()]


def alert_for_csp(conn, csp_id):
    """The open outage alert this CSP is part of, or None."""
    a = _open_alert(conn)
    if a is None:
        return None
    a = _parse(a)
    return a if any(x.get("csp_id") == csp_id for x in a["affected"]) else None


def findings_for_csp(conn, csp_id, now=None):
    """Server-side findings for this CSP's fingerprint scanner, telling apart:
      * part of a possible Morpho outage  -> do NOT replace the scanner;
      * only this scanner NOT READY for a while after having been READY -> an individual problem.
    (A connectivity problem never reaches here: an offline agent sends no report.)"""
    now_dt = _dt(now or _now())
    row = conn.execute("SELECT biometric_rd_state, biometric_rd_since FROM csps WHERE csp_id=?", (csp_id,)).fetchone()
    if not row or row["biometric_rd_state"] != NOT_READY:
        return []
    alert = alert_for_csp(conn, csp_id)
    if alert:
        return [{"code": "MORPHO_OUTAGE_SUSPECTED", "state": "SERVICE_UNAVAILABLE", "severity": "high",
                 "confidence": alert["confidence"], "category": "outage", "blocks": True,
                 "title": "Fingerprint scanner NOT READY - part of a possible Morpho service outage",
                 "symptom": "The scanner's RD service reports NOT READY, so Aadhaar (AePS / eKYC) authentication may fail.",
                 "root_cause": f"{alert['scanners']} Morpho scanners at {alert['locations']} CSPs went NOT READY at about the "
                               "same time. The cause is most likely Morpho's online service, not this scanner.",
                 "evidence": [f"RD service NOT READY since {row['biometric_rd_since']} (UTC)", alert["title"]],
                 "actions": ["Do NOT replace or re-install the scanner: other CSPs have the same problem right now.",
                             "Keep the PC connected to the internet; the RD service usually becomes READY by itself once "
                             "Morpho's service is back.",
                             "If it is still NOT READY after the outage alert closes, restart the Morpho RD service."],
                 "operator_action": True, "auto_fix": None}]
    last_change = conn.execute("SELECT old_state FROM rd_state_changes WHERE csp_id=? ORDER BY id DESC LIMIT 1",
                               (csp_id,)).fetchone()
    since = _dt(row["biometric_rd_since"])
    if not last_change or last_change["old_state"] != READY or not since:
        return []                     # never seen READY: may just be "NOT READY until first use" - not a fault
    if now_dt - since < timedelta(minutes=INDIVIDUAL_AFTER_MINUTES):
        return []
    return [{"code": "RD_NOT_READY_INDIVIDUAL", "state": "SERVICE_UNAVAILABLE", "severity": "medium",
             "confidence": "likely", "category": "software", "blocks": True,
             "title": "Fingerprint scanner NOT READY (only this CSP)",
             "symptom": "The scanner's RD service was READY earlier and has reported NOT READY for more than "
                        f"{INDIVIDUAL_AFTER_MINUTES} minutes. Aadhaar authentication may fail.",
             "root_cause": "Other Morpho scanners are working, so this is a problem at this CSP: the RD service, its "
                           "registration / certificate, the scanner, or this PC's internet access to Morpho.",
             "evidence": [f"RD service NOT READY since {row['biometric_rd_since']} (UTC), READY before that",
                          "No fleet-wide Morpho outage is open"],
             "actions": ["Unplug the scanner, wait 10 seconds and plug it into a USB port directly on the PC.",
                         "Restart the Morpho RD service (services.msc) or restart the PC.",
                         "Check this PC can open websites (the RD service needs the internet).",
                         "If it stays NOT READY, contact Morpho support: the scanner's RD registration may need renewal."],
             "operator_action": True, "auto_fix": None}]
