"""AI-written suggestions for the Business growth tab: for each Fleet CSP, a suggested action and a short explanation.

The dashboard NEVER calls a model for this. The flow is human-run: an administrator exports a file of numbers from the server, runs a tool
on their own PC that asks their signed-in Claude Code to write the text for each CSP, then imports the checked result back.

Who does what: CODE computes every number (trends, percentages, the agent before/after comparison, priority and the opportunity category);
the MODEL writes the recommended action and the explanation from those numbers. The model cannot change a number, the priority or the category.

What leaves the server: numbers and labels only, under an opaque reference. No CSP code, name, phone, email, RM name or place.

Everything coming back is checked twice (on the PC and again on the server at import): every number must come from the input, and promises,
forecasts, claimed causes, offers, markup and personal data are refused. The text is tied to the content hash of the snapshot it describes,
so it stops being shown as soon as newer data is imported.
"""
import hashlib
import json
import re
import time
from datetime import datetime, timezone

from campaigns.ai import nvidia, redaction

from . import analytics

FORMAT = 2
MIN_CHARS, MAX_CHARS, MAX_WORDS = 40, 520, 90
ACTION_MIN, ACTION_MAX, ACTION_WORDS = 25, 340, 60
NUM = re.compile(r"\d+(?:\.\d+)?")
_FORBIDDEN = [
    (re.compile(r"\b(?:guarantee[sd]?|assured|certain(?:ly)?|definitely|promise[sd]?)\b", re.I), "a promise or a claim of certainty"),
    (re.compile(r"\bwill (?:increase|grow|rise|improve|recover|double|bounce)\b", re.I), "a forecast"),
    (re.compile(r"\b(?:caused|causing|because of|proves?|proven)\b", re.I), "a claimed cause"),
    (re.compile(r"\b(?:buy|purchase|discount|offer(?:s|ed)?|cashback|bonus|emi|order)\b", re.I), "a commercial offer"),
    (re.compile(r"[<>]"), "markup"),
]
SAFE_NAME = re.compile(r"^[A-Za-z0-9 ._()-]{1,40}$")
_STATUS_TEXT = {"waiting": "no complete month after the agent started is in the data yet",
                "no_before": "no complete month from before the agent started is in the data",
                "no_install_date": "this CSP has no recorded agent start date"}


def ref_for(snapshot_sha, code):
    """An opaque, repeatable reference. The server can recompute it for every CSP, so no code-to-reference table has to leave the server."""
    return "csp-" + hashlib.sha256(f"{snapshot_sha}:{code}".encode("utf-8")).hexdigest()[:10]


# ------------------------------------------------------------------------------------------------ what is sent
def _trend(t):
    return {"from_month": t["prev_month"], "to_month": t["cur_month"], "from": t["prev"], "to": t["cur"], "change_percent": t["pct"],
            "trend": analytics.LABELS[t["label"]], "basis": "per login day" if t["basis"] == "per_login_day" else "monthly total"}


def _agent_block(row, impact):
    im = row["impact"]
    block = {"agent_since": im["agent_since"] or None, "can_be_measured_yet": im["status"] == "ok"}
    if im["status"] != "ok":
        block["why_not"] = _STATUS_TEXT.get(im["status"], "not enough data")
        return block
    block["this_csp_before_vs_after"] = {k: {"before_average": round(e["before_avg"], 1), "after_average": round(e["after_avg"], 1), "change_percent": e["pct"]}
                                         for k, e in im["metrics"].items() if e["pct"] is not None}
    if impact and impact.get("status") == "ok":
        block["fleet_vs_other_csps_median_change_percent"] = {k: {"fleet": e["fleet_median"], "other_csps": e["control_median"]}
                                                              for k, e in impact["metrics"].items() if e.get("enough")}
    return block


def facts_for(row, ref, impact=None):
    p, o = row["profile"], row["primary"]
    return {"ref": ref, "operator_category": p.get("category"), "earning_band": row["band"],
            "transactions": _trend(row["txn"]), "commission_rupees": _trend(row["commission"]),
            "micro_atm": dict(_trend(row["matm"]), has_device=p.get("matm_status")),
            "passbook_prints": dict(_trend(row["passbook"]), has_printer=p.get("printer_status")),
            "terminal_status": p.get("terminal_status"), "device_monitor": row["diagnosis"], "agent": _agent_block(row, impact),
            "decided_by_the_system": {"opportunity_category": o["category"], "priority": o["priority"], "confidence": o["confidence"],
                                      "baseline_action": o["action"], "evidence": o["evidence"]}}


def build_prompt(facts):
    return (
        "You advise an operations manager at a company that supports small banking-service kiosks (CSPs) in India. Each kiosk runs a monitoring "
        "agent from the company. Below are facts about ONE kiosk, as JSON. The system has already decided the opportunity category and priority; "
        "you write the recommendation and the explanation.\n\n"
        "Write two things:\n"
        "1. suggested_action: one or two sentences (at most 45 words): the concrete next step the support team should take for this kiosk, "
        "within the given opportunity category.\n"
        "2. explanation: two or three sentences (at most 70 words): what the numbers show, what the device monitor says, and what the agent "
        "comparison shows. If the agent's effect cannot be measured yet, say so plainly.\n\n"
        "Rules you must follow:\n"
        "- Use ONLY numbers that appear in the facts. Do not calculate new numbers. Write any other count in words.\n"
        "- Do not claim a cause as fact. Use 'may', 'could' or 'possible' about reasons. Say a change was 'observed', never that the agent caused it.\n"
        "- Do not promise or forecast results. Do not mention offers, discounts, purchases or products to sell.\n"
        "- Do not change the priority or the category.\n"
        "- If a limit is listed in the evidence (for example working days not known), mention it briefly.\n"
        "- Do not include any name, code, phone number or email.\n\n"
        "Reply with ONLY one JSON object: {\"suggested_action\": \"<text>\", \"explanation\": \"<text>\"}. No other text.\n\n"
        "FACTS:\n" + json.dumps(facts, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------------------------------------ what comes back
def _numbers_in(text):
    return [float(n) for n in NUM.findall(re.sub(r"(?<=\d),(?=\d)", "", text))]


def _allowed_numbers(facts):
    out = set()
    for n in _numbers_in(json.dumps(facts, ensure_ascii=False)):
        out.update({n, abs(n), round(n), round(n, 1)})
    return out


def validate_text(text, facts, label="explanation", min_chars=MIN_CHARS, max_chars=MAX_CHARS, max_words=MAX_WORDS):
    """-> the cleaned text, or raises ValueError with the reason (shown to the person, never silently fixed)."""
    if not isinstance(text, str):
        raise ValueError(f"the {label} was not text")
    text = " ".join(text.split())
    if not min_chars <= len(text) <= max_chars or len(text.split()) > max_words:
        raise ValueError(f"the {label} was too short or too long")
    allowed = _allowed_numbers(facts)
    for n in _numbers_in(text):
        if not any(abs(n - a) < 0.051 for a in allowed):
            raise ValueError(f"the {label} used a number that is not in the facts (%g)" % n)
    for rx, why in _FORBIDDEN:
        if rx.search(text):
            raise ValueError(f"the {label} contained " + why)
    leaked = redaction.leaks(text, redaction.Known())
    if leaked:
        raise ValueError(f"the {label} contained personal data (%s)" % ", ".join(leaked))
    return text


def validate_action(text, facts):
    return validate_text(text, facts, "suggested action", ACTION_MIN, ACTION_MAX, ACTION_WORDS)


def parse_reply(raw, facts):
    """-> (suggested_action, explanation), both checked."""
    try:
        data = json.loads(nvidia.extract_json_text(raw))
    except ValueError:
        raise ValueError("the reply was not the requested JSON")
    if not isinstance(data, dict):
        raise ValueError("the reply was not the requested JSON")
    return validate_action(data.get("suggested_action"), facts), validate_text(data.get("explanation"), facts)


# ------------------------------------------------------------------------------------------------ the PC side
CALL_RETRIES, RETRY_WAIT = 3, 6          # a failed call to the model is retried a few times, waiting a little longer each time


def write_notes(doc, complete, limit=None, attempts=2, progress=None, generator="claude-cli", sleep=time.sleep):
    """doc: the exported file. complete(prompt) -> reply text. -> a result document ready to import.
    A call that FAILS is retried with waits; the run stops after three CSPs in a row fail every time, saying what the last error was."""
    if doc.get("format") != FORMAT or not isinstance(doc.get("items"), list):
        raise ValueError("this is not a facts file from the dashboard (or it is from an older version: export again)")
    notes, rejected, failures = [], [], 0
    for facts in doc["items"][:limit] if limit else doc["items"]:
        reason, result, refused, call_failures = "", None, 0, 0
        prompt = build_prompt(facts)
        while True:
            try:
                raw = complete(prompt + (f"\n\nYour previous answer was refused because {reason}. Try again and follow the rules exactly." if reason else ""))
            except Exception as err:                                  # noqa: BLE001 - the model call itself failed
                last = "%s: %s" % (type(err).__name__, str(err)[:200])
                call_failures += 1
                if call_failures <= CALL_RETRIES:
                    sleep(RETRY_WAIT * call_failures)
                    continue
                reason = "the model call failed (%s)" % last
                break
            try:
                result = parse_reply(raw, facts)
                break
            except ValueError as err:
                reason, refused = str(err), refused + 1
                if refused >= attempts:
                    break
        if result:
            notes.append({"ref": facts["ref"], "action": result[0], "text": result[1]})
            failures = 0
        else:
            rejected.append({"ref": facts["ref"], "reason": reason})
            failures += 1 if reason.startswith("the model call failed") else 0
            if failures >= 3:
                raise RuntimeError("the model call kept failing for three CSPs in a row; stopping. Last error: " + reason)
        if progress:
            progress(len(notes), len(rejected))
    return {"format": FORMAT, "snapshot_sha256": doc.get("snapshot_sha256"), "generator": generator, "generated_at": _now(),
            "notes": notes, "rejected": rejected}


# ------------------------------------------------------------------------------------------------ the server side
def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def export_facts(conn, priority="All", today=None):
    """Facts for the Fleet CSPs that have a suggestion: all of them, or only one priority."""
    rep = analytics.build_report(conn, today=today, fleet_only=True)
    if not rep:
        raise ValueError("No Calling Sheet data has been imported yet.")
    snap = rep["dataset"].snap
    items = [facts_for(r, ref_for(snap["content_sha256"], r["code"]), rep["impact"]) for r in rep["rows"]
             if r["primary"] and priority in ("All", r["primary"]["priority"])]
    return {"format": FORMAT, "snapshot_sha256": snap["content_sha256"], "data_as_of": snap["data_as_of"],
            "partial_months": json.loads(snap["partial_months"] or "[]"), "priority": priority, "items": items}


def import_notes(conn, doc, actor="cli", now=None):
    """Re-check every text against the CURRENT data and store the good ones. The caller commits.
    -> {"stored": n, "rejected": [{"ref", "reason"}]}. Raises ValueError if the file belongs to older data."""
    rep = analytics.build_report(conn, fleet_only=True)
    if not rep:
        raise ValueError("No Calling Sheet data has been imported yet.")
    snap = rep["dataset"].snap
    if doc.get("format") != FORMAT or doc.get("snapshot_sha256") != snap["content_sha256"]:
        raise ValueError("These texts were written for different data (or an older version) than the dashboard now holds. Export again and regenerate.")
    by_ref = {ref_for(snap["content_sha256"], r["code"]): r for r in rep["rows"] if r["primary"]}
    gen = str(doc.get("generator") or "claude-cli")
    gen = gen if SAFE_NAME.match(gen) else "claude-cli"
    stored, rejected = 0, []
    for n in doc.get("notes") or []:
        ref = n.get("ref") if isinstance(n, dict) else None
        row = by_ref.get(ref)
        if row is None:
            rejected.append({"ref": str(ref)[:30], "reason": "unknown reference"})
            continue
        facts = facts_for(row, ref, rep["impact"])
        try:
            text = validate_text(n.get("text"), facts)
            action = validate_action(n.get("action"), facts)
        except ValueError as err:
            rejected.append({"ref": ref, "reason": str(err)})
            continue
        conn.execute("INSERT OR REPLACE INTO gi_ai_notes (csp_code, source_sha256, text, action_text, generated_by, generated_at, imported_at, imported_by) VALUES (?,?,?,?,?,?,?,?)",
                     (row["code"], snap["content_sha256"], text, action, gen, str(doc.get("generated_at") or "")[:25] or None, now or _now(), str(actor)[:40]))
        stored += 1
    return {"stored": stored, "rejected": rejected}
