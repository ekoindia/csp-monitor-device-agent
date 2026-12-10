"""AI-written guidance for the four monitored devices (passbook printer, Micro-ATM, biometric scanner, GPS dongle):

  1. HOW TO RESOLVE each diagnosed problem. A hardware fault is marked "contact the company's vendor" (with a message to give the vendor);
     anything else gets plain-language steps.
  2. MORE WAYS TO DETECT problems: ideas for extra read-only checks the agent could do, for a person to accept or reject.

Like the business suggestions, this is human-run: an administrator exports the facts from the server, runs a tool on their own PC that asks their
signed-in Claude Code to write the guidance, and imports the checked result. The dashboard never calls a model. Detection ideas are only
PROPOSALS: accepting one records a decision; nothing changes in any agent until a person builds, signs and releases it.

What leaves the server: problem codes, rule-written descriptions and aggregate counts. No CSP code, name, phone, email or per-PC evidence;
every text is also scrubbed. Everything coming back is checked twice (on the PC and again at import): unsafe or invasive instructions, offers,
promises, personal data and invented statistics are refused.
"""
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone

from campaigns.ai import nvidia, redaction

import learning

FORMAT = 1
LABELS = {"printer": "Passbook printer", "microatm": "Micro-ATM", "biometric": "Biometric scanner", "gps": "GPS dongle"}
FIX_TYPES = {"vendor_hardware": "Hardware fault: contact the company's vendor", "operator_action": "The operator can fix this on site",
             "software_fix": "Software, driver or setting fix", "needs_more_information": "More information is needed"}
EFFORTS = ("easy", "medium", "hard")
STATUSES = ("new", "accepted", "rejected")
SAFE_NAME = re.compile(r"^[A-Za-z0-9 ._()-]{1,40}$")
CAPABILITIES = ("The monitoring agent runs on Windows 10. It can only READ, never change anything. It can read: connected USB and plug-and-play devices with "
                "their driver status and error codes, Windows services and running programs, installed software and versions, Windows event-log entries, the "
                "print spooler and print queue, and device serial numbers. It must never read or store customer data, fingerprint images or templates, "
                "account numbers, or what is on the screen.")

_PROMISE = (re.compile(r"\b(?:guarantee[sd]?|assured|certain(?:ly)?|definitely|promise[sd]?)\b", re.I), "a promise or a claim of certainty")
_FORECAST = (re.compile(r"\bwill (?:increase|grow|rise|improve|recover|double|bounce)\b", re.I), "a forecast")
_OFFER = (re.compile(r"\b(?:buy|purchase|discount|offer(?:s|ed)?|cashback|bonus|emi)\b", re.I), "a commercial offer")
_MARKUP = (re.compile(r"[<>`]"), "markup or code")
COMMON = [_PROMISE, _FORECAST, _OFFER, _MARKUP]
UNSAFE_STEP = (re.compile(r"(?i)\b(?:registry|regedit|reg (?:add|delete)|format (?:the )?(?:disk|drive|hard disk|pc)|reinstall windows|reset windows|"
                          r"disable (?:the )?(?:antivirus|firewall|defender|uac)|turn off (?:the )?(?:antivirus|firewall|defender)|powershell|cmd\.exe|"
                          r"command prompt|curl|wget|bios|otp|password|cvv|aadhaar|account number|net (?:start|stop)|sc (?:start|stop|config)|taskkill|"
                          r"rmdir|delete (?:all|system))\b|https?://|www\.|%"), "an unsafe or technical instruction")
INVASIVE_IDEA = (re.compile(r"(?i)\b(?:customer (?:data|details|name|number|mobile|account)|aadhaar|fingerprint (?:image|template|data)|biometric "
                            r"(?:template|data|image)|account number|otp|password|keylog\w*|screenshot|screen capture|screen recording|"
                            r"remote (?:access|control)|network scan|port scan|disable|delete|uninstall|registry (?:write|edit))\b"), "an invasive or changing action")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def problem_ref(device, code):
    return "pr-" + hashlib.sha256(f"{device}:{code}".encode("utf-8")).hexdigest()[:10]


def detect_ref(device):
    return "dt-" + device


# ------------------------------------------------------------------------------------------------ what is sent
def _scrub(known, text, n):
    clean, _ = redaction.redact(str(text or ""), known)
    return " ".join(clean.split())[:n]


def problem_facts(conn):
    """One item per (device, problem code) the system has ever diagnosed, from the rules' own description plus aggregate history."""
    known = redaction.load_known(conn)
    stats = {(s["device"], s["code"]): s for s in learning.summary(conn, 90)}
    latest = {}
    for r in conn.execute("SELECT device, code, title, symptom, root_cause, confidence, category, actions_json FROM device_issues ORDER BY id"):
        latest[(r["device"], r["code"])] = r
    items = []
    for (dev, code), r in sorted(latest.items()):
        if dev not in LABELS:
            continue
        try:
            raw_steps = json.loads(r["actions_json"] or "[]")
        except ValueError:
            raw_steps = []
        steps = [_scrub(known, x if isinstance(x, str) else (x.get("text") if isinstance(x, dict) else ""), 200) for x in raw_steps[:8]]
        s = stats.get((dev, code))
        history = None
        if s and s["episodes"]:
            history = {"finished_cases": s["episodes"], "pcs": s["csps"], "median_minutes_to_clear": s["median_minutes"],
                       "cleared_on_their_own": s["self_resolved"], "came_back_within_3_days": s["recurred"],
                       "fix_offered_and_tried": s["fix_attempts"], "fix_then_cleared": s["fix_then_resolved"], "fix_stayed_fixed": s["fix_stuck"]}
        items.append({"ref": problem_ref(dev, code), "device": LABELS[dev], "code": code, "title": _scrub(known, r["title"], 140),
                      "symptom": _scrub(known, r["symptom"], 240), "root_cause": _scrub(known, r["root_cause"], 280),
                      "category": (r["category"] or "unknown"), "confidence": r["confidence"] or "unknown",
                      "existing_steps": [x for x in steps if x], "history_last_90_days": history})
    return items


def detect_facts(conn):
    """One item per device: the problems already seen, and what the agent can read. The PC tool adds the agent's own list of checks."""
    known = redaction.load_known(conn)
    stats = learning.summary(conn, 90)
    out = []
    for dev, label in LABELS.items():
        seen = {}
        for r in conn.execute("SELECT code, title, category FROM device_issues WHERE device=? ORDER BY id", (dev,)):
            seen[r["code"]] = {"code": r["code"], "title": _scrub(known, r["title"], 120), "category": r["category"] or "unknown"}
        top = [{"code": s["code"], "finished_cases": s["episodes"], "pcs": s["csps"], "cleared_on_their_own": s["self_resolved"],
                "came_back_within_3_days": s["recurred"]} for s in stats if s["device"] == dev and s["episodes"]][:8]
        out.append({"ref": detect_ref(dev), "device": label, "problems_already_diagnosed": list(seen.values())[:40],
                    "most_frequent_problems_last_90_days": top, "what_the_agent_can_read": CAPABILITIES})
    return out


def export_facts(conn):
    return {"format": FORMAT, "generated_at": _now(), "resolve": problem_facts(conn), "detect": detect_facts(conn)}


def extract_agent_checks(source_text):
    """The agent's own list of checks (code + plain title), read from its source text, so the AI can avoid suggesting what already exists."""
    rx = re.compile(r'\(\s*"([A-Z][A-Z0-9_]{3,})",\s*"?[A-Za-z_]+"?,\s*"[A-Z_]+",\s*"((?:[^"\\]|\\.)*)"')
    found = {}
    for m in rx.finditer(source_text or ""):
        found.setdefault(m.group(1), " ".join(m.group(2).split())[:110])
    # codes raised through another call shape have no easy title: list the code alone rather than miss the check
    for m in re.finditer(r'(?:_?finding|Finding|_f)\(\s*["\']([A-Z][A-Z0-9_]{3,})["\']', source_text or ""):
        found.setdefault(m.group(1), "")
    return [f"{code}: {title}" if title else code for code, title in sorted(found.items())]


# ------------------------------------------------------------------------------------------------ prompts
_SAFETY = ("- Do not include any name, code, phone number or email.\n"
           "- Do not promise or forecast results, and do not mention offers, discounts or products to sell.\n")


def resolve_prompt(item):
    return (
        "You help a support team at a company that runs small banking-service kiosks (CSPs) in India. Each kiosk has devices: a passbook printer, a "
        "Micro-ATM, a biometric (fingerprint) scanner and a GPS dongle. Below is ONE problem that the monitoring system diagnosed, as JSON, with the steps "
        "its rules already suggest.\n\n"
        "Write guidance for resolving it. Reply with ONLY one JSON object with these keys:\n"
        "  \"fix_type\": one of \"vendor_hardware\", \"operator_action\", \"software_fix\", \"needs_more_information\"\n"
        "  \"summary\": one or two plain sentences (at most 40 words) on what is wrong and the likely reason\n"
        "  \"steps\": a list of short imperative steps, in order. 2 to 6 steps; for vendor_hardware at most 3 steps, only quick checks to confirm the fault\n"
        "  \"vendor_message\": if fix_type is vendor_hardware, the sentence to tell the company's vendor (what device, what symptom, what was checked); otherwise \"\"\n"
        "  \"when_to_escalate\": one short sentence on when to stop and escalate (or \"\")\n\n"
        "Rules you must follow:\n"
        "- If the evidence points to a physical fault of the device itself (not a cable, paper, setting, driver or software), fix_type must be "
        "vendor_hardware: it is resolved by the company's vendor. Do NOT give do-it-yourself repair steps for it. If the category is \"hardware\", it must be vendor_hardware.\n"
        "- For anything else, give practical steps a non-technical person or a support technician can follow safely.\n"
        "- Steps must be plain language only. No commands, no code, no links, no registry or BIOS changes, no turning off antivirus or firewall, "
        "no reinstalling Windows, nothing that asks for an OTP, password or account number.\n"
        "- Do not claim a cause as certain; say 'likely' or 'may'. Use statistics only from the facts, and only in the summary.\n"
        + _SAFETY + "\nFACTS:\n" + json.dumps(item, ensure_ascii=False, indent=1))


def detect_prompt(item):
    return (
        "You advise the team that builds a monitoring agent for small banking-service kiosks in India. The agent runs on each kiosk's Windows PC and "
        "checks the health of one device. Below are facts about the checks for ONE device type, as JSON.\n\n"
        "Suggest 3 to 5 ADDITIONAL checks the agent could do to detect problems with this device earlier or more precisely. Reply with ONLY one JSON object: "
        "{\"ideas\": [ {\"title\": \"...\", \"what_to_check\": \"...\", \"how_agent_could_detect\": \"...\", \"why_it_helps\": \"...\", "
        "\"effort\": \"easy|medium|hard\", \"needs_vendor_data\": true or false} ]}\n\n"
        "Rules you must follow:\n"
        "- Every idea must be a READ-ONLY check that fits what the agent can read (see what_the_agent_can_read). No changes to the PC.\n"
        "- Never suggest reading or storing customer data, fingerprint images or templates, account numbers, screen contents, or anything done by remote control. No network scanning.\n"
        "- Do not repeat a check that already exists (see checks_already_in_the_agent and problems_already_diagnosed). If unsure whether a check exists, say 'verify whether this is already covered' in what_to_check.\n"
        "- Set needs_vendor_data to true only if the check cannot work without information the device vendor must provide.\n"
        "- Keep every field short (at most 40 words).\n"
        + _SAFETY + "\nFACTS:\n" + json.dumps(item, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------------------------------------ what comes back
NUM = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text):
    return [float(n) for n in NUM.findall(re.sub(r"(?<=\d),(?=\d)", "", text))]


def _clean(text, label, lo, hi, words, rules=COMMON):
    if not isinstance(text, str):
        raise ValueError(f"the {label} was not text")
    text = " ".join(text.split())
    if not lo <= len(text) <= hi or len(text.split()) > words:
        raise ValueError(f"the {label} was too short or too long")
    for rx, why in rules:
        if rx.search(text):
            raise ValueError(f"the {label} contained {why}")
    leaked = redaction.leaks(text, redaction.Known())
    if leaked:
        raise ValueError(f"the {label} contained personal data ({', '.join(leaked)})")
    return text


def validate_resolve(data, facts):
    """-> a clean dict, or raises ValueError with the reason."""
    if not isinstance(data, dict):
        raise ValueError("the reply was not the requested JSON")
    fix = data.get("fix_type")
    if fix not in FIX_TYPES:
        raise ValueError("fix_type was not one of the allowed values")
    category = (facts.get("category") or "unknown")
    if category == "hardware" and fix != "vendor_hardware":
        raise ValueError("this problem is categorised as hardware, so fix_type must be vendor_hardware")
    if fix == "vendor_hardware" and category in ("software", "driver", "configuration", "consumable"):
        raise ValueError("vendor_hardware does not fit a %s problem" % category)
    summary = _clean(data.get("summary"), "summary", 20, 320, 55)
    allowed = {x for n in _numbers(json.dumps(facts, ensure_ascii=False)) for x in (n, round(n), round(n, 1))}
    for n in _numbers(summary):
        if not any(abs(n - a) < 0.051 for a in allowed):
            raise ValueError("the summary used a number that is not in the facts (%g)" % n)
    steps = data.get("steps")
    lo, hi = (1, 3) if fix == "vendor_hardware" else (2, 6)
    if not isinstance(steps, list) or not lo <= len(steps) <= hi:
        raise ValueError("the steps list must have %d to %d steps for this fix_type" % (lo, hi))
    steps = [_clean(s, "step", 8, 240, 40, COMMON + [UNSAFE_STEP]) for s in steps]
    vendor = data.get("vendor_message") or ""
    if fix == "vendor_hardware":
        vendor = _clean(vendor, "vendor message", 15, 320, 55)
    else:
        vendor = ""
    escalate = data.get("when_to_escalate") or ""
    escalate = _clean(escalate, "escalation note", 8, 220, 40, COMMON + [UNSAFE_STEP]) if escalate else ""
    return {"fix_type": fix, "summary": summary, "steps": steps, "vendor_message": vendor, "when_to_escalate": escalate}


def validate_detect(data, facts):
    if not isinstance(data, dict) or not isinstance(data.get("ideas"), list):
        raise ValueError("the reply was not the requested JSON")
    ideas, titles = [], set()
    if not 3 <= len(data["ideas"]) <= 5:
        raise ValueError("the reply must contain 3 to 5 ideas")
    for i in data["ideas"]:
        if not isinstance(i, dict):
            raise ValueError("an idea was not an object")
        rules = COMMON + [INVASIVE_IDEA]
        idea = {"title": _clean(i.get("title"), "title", 5, 100, 14, rules),
                "what_to_check": _clean(i.get("what_to_check"), "what_to_check", 15, 300, 50, rules),
                "how_agent_could_detect": _clean(i.get("how_agent_could_detect"), "how_agent_could_detect", 15, 340, 55, rules),
                "why_it_helps": _clean(i.get("why_it_helps"), "why_it_helps", 10, 300, 50, rules)}
        if i.get("effort") not in EFFORTS:
            raise ValueError("effort must be easy, medium or hard")
        if not isinstance(i.get("needs_vendor_data"), bool):
            raise ValueError("needs_vendor_data must be true or false")
        idea.update(effort=i["effort"], needs_vendor_data=i["needs_vendor_data"])
        key = idea["title"].lower()
        if key in titles:
            raise ValueError("two ideas had the same title")
        titles.add(key)
        ideas.append(idea)
    return ideas


def parse_json(raw):
    try:
        data = json.loads(nvidia.extract_json_text(raw))
    except ValueError:
        raise ValueError("the reply was not the requested JSON")
    return data


# ------------------------------------------------------------------------------------------------ the PC side
CALL_RETRIES, RETRY_WAIT = 3, 6          # a failed call to the model is retried a few times, waiting a little longer each time


def write_guidance(doc, complete, limit=None, attempts=2, progress=None, generator="claude-cli", agent_checks=None, sleep=time.sleep):
    """doc: the exported file. complete(prompt) -> reply text. -> a result document ready to import.
    A call that FAILS (the CLI or the network, not a refused answer) is retried with waits; only a problem that fails every time counts against the run,
    and the run stops after three such problems in a row, saying what the last error was."""
    if doc.get("format") != FORMAT or not isinstance(doc.get("resolve"), list) or not isinstance(doc.get("detect"), list):
        raise ValueError("this is not a guidance facts file from the dashboard (export again)")
    out = {"format": FORMAT, "generator": generator, "generated_at": _now(), "resolve": [], "detect": [], "rejected": []}
    failures = 0

    def attempt(prompt, check):
        nonlocal failures
        reason, refused, call_failures = "", 0, 0
        while True:
            try:
                raw = complete(prompt + (f"\n\nYour previous answer was refused because {reason}. Try again and follow the rules exactly." if reason else ""))
            except Exception as err:                                  # noqa: BLE001 - the model call itself failed
                last = "%s: %s" % (type(err).__name__, str(err)[:200])
                call_failures += 1
                if call_failures <= CALL_RETRIES:
                    sleep(RETRY_WAIT * call_failures)
                    continue
                failures += 1
                if failures >= 3:
                    raise RuntimeError("the model call kept failing for three problems in a row; stopping. Last error: " + last)
                return None, "the model call failed (%s)" % last
            try:
                result = check(parse_json(raw))
                failures = 0
                return result, ""
            except ValueError as err:
                reason, refused = str(err), refused + 1
                if refused >= attempts:
                    return None, reason

    done = 0
    for item in doc["resolve"][:limit] if limit else doc["resolve"]:
        result, reason = attempt(resolve_prompt(item), lambda d, it=item: validate_resolve(d, it))
        (out["resolve"].append(dict(result, ref=item["ref"])) if result else out["rejected"].append({"ref": item["ref"], "reason": reason}))
        done += 1
        if progress:
            progress(done, len(out["rejected"]))
    for item in doc["detect"]:
        item = dict(item, checks_already_in_the_agent=(agent_checks or [])[:120])
        result, reason = attempt(detect_prompt(item), lambda d, it=item: validate_detect(d, it))
        (out["detect"].append({"ref": item["ref"], "ideas": result}) if result else out["rejected"].append({"ref": item["ref"], "reason": reason}))
        done += 1
        if progress:
            progress(done, len(out["rejected"]))
    return out


# ------------------------------------------------------------------------------------------------ the server side
def import_guidance(conn, doc, actor="cli", now=None):
    """Re-check everything against the CURRENT facts and store the good parts. The caller commits. -> {"stored": n, "rejected": [...]}"""
    if doc.get("format") != FORMAT:
        raise ValueError("This file is not in the current format. Export again and regenerate.")
    gen = str(doc.get("generator") or "claude-cli")
    gen = gen if SAFE_NAME.match(gen) else "claude-cli"
    when = now or _now()
    made = str(doc.get("generated_at") or "")[:25] or None
    problems = {i["ref"]: i for i in problem_facts(conn)}
    devices = {i["ref"]: i for i in detect_facts(conn)}
    codes = {i["ref"]: (dev, i["code"]) for i in problems.values() for dev in LABELS if LABELS[dev] == i["device"]}
    stored, rejected = 0, []
    for n in doc.get("resolve") or []:
        ref = n.get("ref") if isinstance(n, dict) else None
        facts = problems.get(ref)
        if facts is None:
            rejected.append({"ref": str(ref)[:30], "reason": "unknown reference"})
            continue
        try:
            payload = validate_resolve(n, facts)
        except ValueError as err:
            rejected.append({"ref": ref, "reason": str(err)})
            continue
        dev, code = codes[ref]
        conn.execute("INSERT OR REPLACE INTO ai_guidance (key, kind, device, code, payload_json, facts_sha256, generated_by, generated_at, imported_at, imported_by, status) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,'new')", (f"resolve:{dev}:{code}", "resolve", dev, code, json.dumps(payload, ensure_ascii=False), _sha(facts), gen, made, when, str(actor)[:40]))
        stored += 1
    for n in doc.get("detect") or []:
        ref = n.get("ref") if isinstance(n, dict) else None
        facts = devices.get(ref)
        if facts is None:
            rejected.append({"ref": str(ref)[:30], "reason": "unknown reference"})
            continue
        try:
            ideas = validate_detect(n, facts)
        except ValueError as err:
            rejected.append({"ref": ref, "reason": str(err)})
            continue
        dev = ref[3:]
        conn.execute("DELETE FROM ai_guidance WHERE kind='detect' AND device=? AND status='new'", (dev,))        # decided ideas are kept as history
        for i, idea in enumerate(ideas):
            key = f"detect:{dev}:{hashlib.sha256(idea['title'].lower().encode('utf-8')).hexdigest()[:12]}"
            if conn.execute("SELECT 1 FROM ai_guidance WHERE key=?", (key,)).fetchone():
                continue                                                  # already accepted or rejected: not offered again
            conn.execute("INSERT INTO ai_guidance (key, kind, device, code, payload_json, facts_sha256, generated_by, generated_at, imported_at, imported_by, status) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,'new')", (key, "detect", dev, None, json.dumps(idea, ensure_ascii=False), _sha(facts), gen, made, when, str(actor)[:40]))
            stored += 1
    return {"stored": stored, "rejected": rejected}


def resolve_map(conn):
    """{(device, code): {...payload, generated_by, generated_at, stale}} for the Problems tab."""
    rows = conn.execute("SELECT * FROM ai_guidance WHERE kind='resolve'").fetchall()
    if not rows:
        return {}
    current = {(dev, i["code"]): _sha(i) for i in problem_facts(conn) for dev in LABELS if LABELS[dev] == i["device"]}
    out = {}
    for r in rows:
        payload = json.loads(r["payload_json"])
        payload.update(generated_by=r["generated_by"], generated_at=(r["generated_at"] or r["imported_at"])[:10],
                       stale=current.get((r["device"], r["code"])) != r["facts_sha256"])
        out[(r["device"], r["code"])] = payload
    return out


def ideas_by_device(conn):
    out = {dev: [] for dev in LABELS}
    for r in conn.execute("SELECT * FROM ai_guidance WHERE kind='detect' ORDER BY device, status='new' DESC, id"):
        idea = json.loads(r["payload_json"])
        idea.update(id=r["id"], status=r["status"], reviewed_by=r["reviewed_by"], reviewed_at=(r["reviewed_at"] or "")[:10], review_note=r["review_note"],
                    generated_by=r["generated_by"], generated_at=(r["generated_at"] or r["imported_at"])[:10])
        out.setdefault(r["device"], []).append(idea)
    return out


def review_idea(conn, idea_id, status, admin, note=""):
    """Record a person's decision on a detection idea. It changes nothing in any agent. Raises ValueError for anything unknown."""
    if status not in STATUSES:
        raise ValueError("Choose accepted, rejected or new.")
    row = conn.execute("SELECT id FROM ai_guidance WHERE id=? AND kind='detect'", (idea_id,)).fetchone()
    if not row:
        raise ValueError("That idea no longer exists.")
    conn.execute("UPDATE ai_guidance SET status=?, reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
                 (status, str(admin)[:60], _now(), " ".join(str(note or "").split())[:300] or None, idea_id))


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="ADMIN TOOL (server): export the facts for AI guidance, import the checked result.\n"
                                             "  python -m guidance export --out /tmp/guidance_facts.json\n  python -m guidance import /tmp/guidance_notes.json",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("--out", required=True)
    im = sub.add_parser("import")
    im.add_argument("file")
    args = ap.parse_args(argv)
    import db
    db.setup()
    with db.get_connection() as conn:
        try:
            if args.cmd == "export":
                doc = export_facts(conn)
                with open(args.out, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh, ensure_ascii=False)
                print(f"{len(doc['resolve'])} diagnosed problems and {len(doc['detect'])} devices written to {args.out}. No CSP codes, names or contacts.")
                return 0
            with open(args.file, encoding="utf-8") as fh:
                doc = json.load(fh)
            res = import_guidance(conn, doc, "cli")
            conn.commit()
        except (ValueError, OSError) as err:
            print("REFUSED:", err)
            return 2
    print(f"{res['stored']} item(s) stored, {len(res['rejected'])} rejected.")
    for r in res["rejected"][:20]:
        print("  rejected", r["ref"], "-", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
