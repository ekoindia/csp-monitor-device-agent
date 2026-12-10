"""WhatsApp campaigns for Device Sales: one message per CSP, sent through Eko's WhatsApp Bulk Sender (wa_bulk.py).

A campaign is built for ONE product. Its audience is every ACTIVE CSP the order page would let order that product, with
a usable mobile number and no order already in progress for it. Each CSP gets a personal tracked link
(<public>/growth/go/<token>, the same /go route the email drip uses): a tap is recorded against that CSP and opens the
order page already filled in for them. So per CSP this shows: delivered / read (from Meta, via the platform), replied,
clicked, and ordered.

Safety: nothing is sent unless GROWTH_WHATSAPP_MODE=live, every send needs the exact recipient count typed in, a
campaign is sent once only, and a test goes to one number the person types. Campaigns live in the Growth Platform's
own state.json ("waCampaigns"), next to the orders and tokens they are measured against.
"""
import re
from datetime import datetime, timezone

from . import wa_bulk
from .core import config, engine, orderpage, store

PRODUCTS = ("MATM", "PRINTER")
PLACEHOLDERS = ("name", "csp_code", "link")
MESSAGE_MAX = 1000                   # Meta's template body limit is 1024 characters
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_OPEN_ORDER = ("SUBMITTED", "PAYMENT_VERIFIED", "DISPATCHED")

DEFAULT_MESSAGE = {
    "PRINTER": (
        "नमस्ते {name} जी,\n\n"
        "आपके CSP पर अभी पासबुक प्रिंटर नहीं है। प्रिंटर लगवाने के फ़ायदे:\n"
        "✅ पासबुक अपडेट के लिए ग्राहक आपके पास आएंगे, लेन-देन बढ़ेगा\n"
        "✅ नया खाता खोलते ही तुरंत पासबुक प्रिंट\n"
        "✅ SBI से हर महीने ₹610 मिलेंगे\n"
        "✅ प्रिंटर वाले ऑपरेटरों की औसत मासिक कमाई ₹25,000 से ज़्यादा होती है\n"
        "✅ प्रिंटर खरीदने के लिए मुद्रा लोन की सुविधा (जानकारी के लिए RM से बात करें)\n\n"
        "कीमत: ₹38,350\n\n"
        "ऑर्डर कैसे करें:\n"
        "1. नीचे का लिंक खोलें (जानकारी पहले से भरी है)\n"
        "2. पासबुक प्रिंटर चुनें, पता भरें\n"
        "3. ₹38,350 बताए गए खाते में भेजकर UTR डालें\n\n"
        "👉 अभी ऑर्डर करें: {link}\n\n"
        "CSP कोड: {csp_code} | सवाल हो तो अपने RM से बात करें।\n"
        "- टीम Eko"),
    "MATM": (
        "नमस्ते {name} जी,\n\n"
        "हमारे रिकॉर्ड के अनुसार आपके CSP पर अभी माइक्रो ATM नहीं है। माइक्रो ATM लगवाने पर ग्राहक ATM कार्ड से "
        "आपके ही CSP पर पैसे निकालेंगे - ग्राहक ज़्यादा आएंगे और हर लेन-देन पर आपको कमीशन मिलेगा।\n\n"
        "कीमत: ₹8,500\n\n"
        "ऑर्डर करने के 3 कदम:\n"
        "1. नीचे का लिंक खोलें (आपकी जानकारी पहले से भरी है)\n"
        "2. माइक्रो ATM चुनें और पता भरें\n"
        "3. ₹8,500 दिए गए बैंक खाते में भेजें और UTR नंबर डालकर ऑर्डर पक्का करें\n\n"
        "अभी ऑर्डर करें: {link}\n\n"
        "आपका CSP कोड: {csp_code}। कोई सवाल हो तो अपने RM से बात करें।\n\n"
        "- टीम Eko"),
}


class CampaignError(ValueError):
    """The message is safe to show on the page."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _campaigns(state):
    return state.setdefault("waCampaigns", [])


def get(state, cid):
    c = next((c for c in _campaigns(state) if c["id"] == cid), None)
    if c is None:
        raise CampaignError("That WhatsApp campaign does not exist.")
    return c


def normalise_phone(value):
    """-> '91XXXXXXXXXX' for an Indian mobile number, else None."""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 10 and digits[0] in "6789":
        return "91" + digits
    if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
        return digits
    return None


def validate_message(text):
    text = str(text or "").replace("\r\n", "\n").strip()
    if not text:
        raise CampaignError("Write the message.")
    if len(text) > MESSAGE_MAX:
        raise CampaignError(f"The message is too long ({len(text)} characters, the limit is {MESSAGE_MAX}).")
    unknown = sorted({p for p in _PLACEHOLDER.findall(text) if p not in PLACEHOLDERS})
    if unknown:
        raise CampaignError("Unknown placeholder(s): " + ", ".join("{" + u + "}" for u in unknown)
                            + ". Allowed: {name}, {csp_code}, {link}.")
    if "{link}" not in text:
        raise CampaignError("The message must contain {link} - the CSP's personal order link.")
    if _PLACEHOLDER.match(text) or re.search(r"\{\w+\}\s*$", text):
        raise CampaignError("WhatsApp does not allow a placeholder as the very first or very last thing in the message.")
    return text


def fill(text, name, csp_code, link):
    values = {"name": name, "csp_code": csp_code, "link": link}
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def audience(state, product):
    """Every ACTIVE CSP the order page would let order `product`, with a usable mobile and no order in progress for it.
    -> (rows, skipped counts)."""
    if product not in PRODUCTS:
        raise CampaignError("Choose Micro ATM or Passbook Printer.")
    csps = store.load_csps()["csps"]
    recons = state.get("reconciliations", {})
    busy = {o["cspCode"] for o in state.get("orders", []) if o.get("productId") == product and o.get("status") in _OPEN_ORDER}
    rows, skipped = [], {"not_active": 0, "cannot_order": 0, "no_mobile": 0, "order_in_progress": 0}
    for c in csps:
        code = str(c.get("cspCode") or "").strip().upper()
        if not re.match(r"^\d[A-Z]\d{6}$", code):
            continue                                            # stray non-CSP rows in the source sheet
        if engine.classify_activity(c)["status"] != "ACTIVE":
            skipped["not_active"] += 1
            continue
        if not orderpage.eligibility(c, recons)[product]["orderable"]:
            skipped["cannot_order"] += 1
            continue
        if code in busy:
            skipped["order_in_progress"] += 1
            continue
        phone = normalise_phone(c.get("mobile"))
        if not phone:
            skipped["no_mobile"] += 1
            continue
        rows.append({"cspCode": code, "name": " ".join(str(c.get("name") or "").split()) or "CSP",
                     "phone": phone, "rm": c.get("rm") or ""})
    return rows, skipped


def create(state, product, name, message, actor):
    """A draft campaign with a personal tracked link per CSP. Sends nothing."""
    message = validate_message(message)
    name = " ".join(str(name or "").split())[:80] or f"{config.PRODUCTS[product].name} WhatsApp"
    rows, skipped = audience(state, product)
    if not rows:
        raise CampaignError("No CSP can be messaged for this product right now.")
    price = config.PRODUCTS[product].price
    for r in rows:
        token = store.issue_token(state, r["cspCode"], product, price)
        r["token"] = token
        r["message"] = fill(message, r["name"], r["cspCode"], f"{config.PUBLIC_BASE_URL}/go/{token}")
    cid = "WA-%03d" % (len(_campaigns(state)) + 1)
    _campaigns(state).append({
        "id": cid, "name": name, "product": product, "message": message, "status": "draft",
        "createdAt": _now(), "createdBy": actor, "recipients": rows, "skipped": skipped, "tests": [],
        "jobId": None, "templateName": None, "sentAt": None, "sendCounts": {}, "delivery": {},
        "deliveryCounts": {}, "deliveryAt": None, "replies": [], "lastResult": None, "history": [],
    })
    store.audit(state, "WA_CAMPAIGN_CREATED", {"id": cid, "product": product, "recipients": len(rows), "by": actor})
    return cid


def _log(c, actor, action, detail=""):
    c["history"].append({"at": _now(), "by": actor, "action": action, "detail": str(detail)[:300]})


def _find(obj, key):
    """First value of `key` anywhere in a nested dict/list (the platform's result shapes are not fixed)."""
    if isinstance(obj, dict):
        if obj.get(key):
            return obj[key]
        for v in obj.values():
            hit = _find(v, key)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _find(v, key)
            if hit:
                return hit
    return None


def _apply_send_result(c, result, actor):
    """Records what smart_send_from_messages answered. -> a sentence for the page."""
    c["lastResult"] = {k: result.get(k) for k in list(result)[:12]}
    if result.get("error"):
        raise CampaignError("The WhatsApp platform could not turn the messages into one template: " + str(result["error"])[:300])
    action = result.get("action")
    c["templateName"] = result.get("template_name") or _find(result, "template_name") or c.get("templateName")
    if action == "sent":
        c["status"], c["sentAt"] = "sent", _now()
        c["jobId"] = result.get("job_id") or _find(result, "job_id")
        c["sendCounts"] = {k: result.get(k) for k in ("sent", "failed", "skipped") if result.get(k) is not None}
        _log(c, actor, "sent", c["sendCounts"])
        return f"Sent: {c['sendCounts'].get('sent', '?')} accepted by WhatsApp, {c['sendCounts'].get('failed', 0)} failed."
    if action in ("created", "pending"):
        c["status"] = "awaiting_approval"
        _log(c, actor, "awaiting_approval", c["templateName"])
        return ("Meta is reviewing the message template (minutes to about a day). Nothing has been sent yet. "
                "Click Send again later - it sends as soon as Meta approves it.")
    if action == "rejected":
        c["status"] = "rejected"
        c["rejectReason"] = str(result.get("reason") or "")[:500]
        _log(c, actor, "rejected", c["rejectReason"])
        return "Meta rejected the template: " + c["rejectReason"]
    raise CampaignError("The WhatsApp platform gave an unexpected answer: " + str(result)[:300])


def test_contact(c, phone):
    """The one test message: the campaign's own wording with sample values, linking to the plain order page so a test tap
    is never counted as a real CSP's click."""
    phone = normalise_phone(phone)
    if not phone:
        raise CampaignError("Enter a 10-digit Indian mobile number for the test.")
    link = f"{config.PUBLIC_BASE_URL}/order.html"
    return {"phone": phone, "name": "Test", "csp_code": "1A000000", "link": link,
            "message": fill(c["message"], "Test", "1A000000", link)}


def send_test(c, phone, actor):
    if c["status"] in ("sent", "sending", "check_needed"):
        raise CampaignError("This campaign has already been sent.")
    contact = test_contact(c, phone)
    if not wa_bulk.live_enabled():
        c["tests"].append({"at": _now(), "by": actor, "phone": contact["phone"][-4:], "mode": "dry"})
        return "Dry run: nothing was sent. Live WhatsApp sending is switched off on this server."
    result = wa_bulk.send_messages([contact], f"device-sales-{c['id']}-test")
    c["tests"].append({"at": _now(), "by": actor, "phone": contact["phone"][-4:], "mode": "live", "action": result.get("action")})
    if result.get("action") == "sent":
        return "Test sent to ...%s. Check the phone, then send to everyone." % contact["phone"][-4:]
    if result.get("action") in ("created", "pending"):
        c["templateName"] = result.get("template_name") or c.get("templateName")
        return "Meta is reviewing the template. Send the test again later - it goes out once approved."
    if result.get("action") == "rejected":
        return "Meta rejected the template: " + str(result.get("reason") or "")[:300]
    raise CampaignError("Test not sent: " + str(result.get("error") or result)[:300])


def contacts(c):
    return [{"phone": r["phone"], "name": r["name"], "csp_code": r["cspCode"],
             "link": f"{config.PUBLIC_BASE_URL}/go/{r['token']}", "message": r["message"]} for r in c["recipients"]]


def source_name(c):
    """The label every send of this campaign carries on the platform (its History "sheet name")."""
    return f"device-sales-{c['id']}-{c['product']}"


def find_platform_send(c, history):
    """The platform's record of this campaign's real send (not a test), newest first, or None. This is how a send the
    dashboard did not hear back about (a timeout, a lost answer) is found again instead of being sent twice."""
    items = history.get("items", [history]) if isinstance(history, dict) else history or []
    hits = [e for e in items if isinstance(e, dict) and e.get("sheet_name") == source_name(c)
            and int(e.get("sent") or 0) + int(e.get("failed") or 0) > 0 and e.get("job_id")]
    return max(hits, key=lambda e: str(e.get("timestamp") or "")) if hits else None


def adopt_send(c, entry, actor):
    """Attach a send found in the platform's history: the campaign is sent, with that job's id, time and counts."""
    c["status"], c["jobId"] = "sent", entry["job_id"]
    c["sentAt"] = str(entry.get("timestamp") or "")[:19] + "+00:00" if entry.get("timestamp") else _now()
    c["sendCounts"] = {k: entry.get(k) for k in ("sent", "failed", "skipped") if entry.get(k) is not None}
    c["templateName"] = entry.get("template_name") or c.get("templateName")
    c.pop("checkNote", None)
    _log(c, actor, "attached_platform_send", {"job": entry["job_id"], **c["sendCounts"]})


def check_send(c, confirm_text):
    """Raises unless this campaign may be sent now with this confirmation."""
    if c["status"] in ("sent", "sending"):
        raise CampaignError("This campaign has already been sent. Create a new campaign for a reminder.")
    if c["status"] == "check_needed":
        raise CampaignError("It is not certain whether this campaign already went out. Click 'Check with WhatsApp' first - "
                            "it is never sent again until that check says nothing was sent.")
    if str(confirm_text or "").strip() != str(len(c["recipients"])):
        raise CampaignError(f"Type the exact number of CSPs ({len(c['recipients'])}) to confirm.")


def delivery_rows(result):
    """-> {phone: status} from get_delivery_status's per-message rows, whatever the list is called."""
    out = {}
    for v in (result.values() if isinstance(result, dict) else []):
        if isinstance(v, list) and v and isinstance(v[0], dict):
            for row in v:
                phone = next((normalise_phone(row.get(k)) for k in ("phone", "to", "recipient", "wa_id", "number")
                              if row.get(k)), None)
                status = str(row.get("delivery_status") or row.get("status") or "").lower()
                if not status and str(row.get("sent_status") or "").lower() == "failed":
                    status = "failed"                           # Meta's API refused it outright: no delivery webhook ever comes
                if phone and status:
                    out[phone] = status
    return out


def delivery_errors(result):
    """-> {reason: count} for the messages WhatsApp could not deliver, e.g. {"Business eligibility payment issue": 146}."""
    out = {}
    for v in (result.values() if isinstance(result, dict) else []):
        if isinstance(v, list) and v and isinstance(v[0], dict):
            for row in v:
                status = str(row.get("delivery_status") or row.get("status") or row.get("sent_status") or "").lower()
                if status == "failed":
                    reason = " ".join(str(row.get("delivery_error") or "No reason given").split())[:120]
                    out[reason] = out.get(reason, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def reply_rows(result, phones, since):
    """CSP replies to this campaign: messages from its recipients' numbers received after it was sent."""
    out = []
    items = result if isinstance(result, list) else next((v for v in (result.values() if isinstance(result, dict) else [])
                                                         if isinstance(v, list)), [])
    for m in items:
        if not isinstance(m, dict):
            continue
        phone = next((normalise_phone(m.get(k)) for k in ("from_phone", "from", "phone", "sender", "wa_id", "number") if m.get(k)), None)
        at = str(m.get("sent_at") or m.get("time") or m.get("timestamp") or m.get("received_at") or "")
        if phone in phones and (not since or not at or at >= since[:10]):
            out.append({"phone": phone, "text": str(m.get("body") or m.get("text") or m.get("message") or "")[:500], "at": at})
    return out[:500]


def funnel(state, c):
    """Per-CSP progress and the totals: delivered, read, replied, clicked, ordered."""
    tokens = state.get("tokens", {})
    since = c["createdAt"]
    orders = {}
    for o in state.get("orders", []):
        if o.get("productId") == c["product"] and o.get("status") != "REJECTED" and str(o.get("createdAt") or o.get("submittedAt") or "") >= since:
            orders[o["cspCode"]] = o
    replied = {r["phone"] for r in c.get("replies", [])}
    rows, totals = [], {"recipients": len(c["recipients"]), "delivered": 0, "read": 0, "failed": 0, "replied": 0, "clicked": 0, "ordered": 0}
    for r in c["recipients"]:
        status = c.get("delivery", {}).get(r["phone"], "")
        tok = tokens.get(r["token"], {})
        order = orders.get(r["cspCode"])
        row = {**r, "delivery": status or ("pending" if c["status"] == "sent" else ""), "clickedAt": tok.get("clickedAt"),
               "orderId": order["id"] if order else None, "orderStatus": order["status"] if order else None,
               "replied": r["phone"] in replied}
        rows.append(row)
        totals["delivered"] += status in ("delivered", "read")
        totals["read"] += status == "read"
        totals["failed"] += status == "failed"
        totals["replied"] += row["replied"]
        totals["clicked"] += bool(row["clickedAt"])
        totals["ordered"] += bool(order)
    return rows, totals
