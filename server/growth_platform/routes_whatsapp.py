"""Device Sales -> WhatsApp: create a campaign, send a test, send for real (typed confirmation, live mode only), then track
delivered / read / replied / clicked / ordered per CSP. Admin login + CSRF come from routes.py's before_request."""
import csv
import io
import copy

from flask import Response, flash, redirect, render_template, request, session, url_for

from . import wa_bulk, wa_campaigns as wac
from .core import config, store
from .routes import growth_bp


def _actor():
    return session.get("admin_login") or "admin"


def _ok_or_flash(fn):
    try:
        return fn()
    except (wac.CampaignError, wa_bulk.PlatformError) as err:
        flash(str(err))
        return None


@growth_bp.get("/whatsapp")
def whatsapp_home():
    state = store.load_state()
    counts = {}
    for p in wac.PRODUCTS:
        try:
            rows, skipped = wac.audience(state, p)
            counts[p] = {"ready": len(rows), **skipped}
        except Exception as err:                             # noqa: BLE001 - a missing operator file must not break the page
            counts[p] = {"ready": 0, "error": str(err)}
    campaigns = []
    for c in reversed(state.get("waCampaigns", [])):
        _, totals = wac.funnel(state, c)
        campaigns.append({**c, "totals": totals})
    return render_template("growth_whatsapp.html", campaigns=campaigns, counts=counts, live=wa_bulk.live_enabled(),
                           products=config.PRODUCTS, defaults=wac.DEFAULT_MESSAGE)


@growth_bp.post("/whatsapp/new")
def whatsapp_new():
    form = request.form

    def make():
        with store.transaction() as state:
            cid = wac.create(state, form.get("product"), form.get("name"), form.get("message"), _actor())
            store.save_state(state)
        return cid
    cid = _ok_or_flash(make)
    if cid is None:
        return redirect(url_for("growth.whatsapp_home"))
    flash("Draft created. Nothing has been sent. Send a test to your own number first.")
    return redirect(url_for("growth.whatsapp_campaign", cid=cid))


@growth_bp.get("/whatsapp/<cid>")
def whatsapp_campaign(cid):
    state = store.load_state()
    try:
        c = wac.get(state, cid)
    except wac.CampaignError as err:
        flash(str(err))
        return redirect(url_for("growth.whatsapp_home"))
    rows, totals = wac.funnel(state, c)
    show = request.args.get("show", "")
    filters = {
        "not_delivered": lambda r: r["delivery"] not in ("delivered", "read"),
        "read_no_click": lambda r: r["delivery"] == "read" and not r["clickedAt"] and not r["orderId"],
        "clicked_no_order": lambda r: r["clickedAt"] and not r["orderId"],
        "replied": lambda r: r["replied"],
        "ordered": lambda r: r["orderId"],
    }
    if show in filters:
        rows = [r for r in rows if filters[show](r)]
    return render_template("growth_whatsapp_campaign.html", c=c, rows=rows, totals=totals, show=show, live=wa_bulk.live_enabled(),
                           product=config.PRODUCTS[c["product"]], sample=c["recipients"][0]["message"] if c["recipients"] else "")


@growth_bp.post("/whatsapp/<cid>/test")
def whatsapp_test(cid):
    def run():
        with store.transaction() as state:
            c = wac.get(state, cid)
            msg = wac.send_test(c, request.form.get("phone"), _actor())
            store.save_state(state)
        return msg
    msg = _ok_or_flash(run)
    if msg:
        flash(msg)
    return redirect(url_for("growth.whatsapp_campaign", cid=cid))


@growth_bp.post("/whatsapp/<cid>/send")
def whatsapp_send(cid):
    confirm = request.form.get("confirm")

    def mark_check_needed(note):
        with store.transaction() as state:
            c = wac.get(state, cid)
            c["status"], c["checkNote"] = "check_needed", str(note)[:300]
            wac._log(c, _actor(), "check_needed", note)
            store.save_state(state)

    def run():
        c = wac.get(store.load_state(), cid)
        wac.check_send(c, confirm)
        if not wa_bulk.live_enabled():
            return f"Dry run: {len(c['recipients'])} messages would be sent. Live WhatsApp sending is switched off on this server."
        # Never send twice: if the platform already has this campaign's send (an earlier answer was lost), attach it.
        entry = wac.find_platform_send(c, wa_bulk.send_history())
        if entry:
            with store.transaction() as state:
                wac.adopt_send(wac.get(state, cid), entry, _actor())
                store.save_state(state)
            return (f"This campaign was already sent ({entry.get('sent', '?')} messages) - nothing was sent again. "
                    "It is now marked as sent; click 'Refresh delivery & replies' for WhatsApp's status.")
        with store.transaction() as state:                   # claim it, so a double click can never send twice
            c = wac.get(state, cid)
            wac.check_send(c, confirm)
            previous, c["status"] = c["status"], "sending"
            snapshot = copy.deepcopy(c)
            store.save_state(state)
        try:
            result = wa_bulk.send_messages(wac.contacts(snapshot), wac.source_name(snapshot))
        except Exception as err:                              # noqa: BLE001 - the messages may have gone out anyway
            mark_check_needed(err)
            raise wac.CampaignError(f"Could not confirm whether WhatsApp sent the messages ({err}). The campaign is marked "
                                    "'check needed' and will not be sent again - click 'Check with WhatsApp' in a minute.")
        if result.get("error"):                               # the platform refused before sending anything
            with store.transaction() as state:
                wac.get(state, cid)["status"] = previous
                store.save_state(state)
        with store.transaction() as state:
            c = wac.get(state, cid)
            try:
                msg = wac._apply_send_result(c, result, _actor())
            except wac.CampaignError:
                if c["status"] == "sending":                  # an answer we cannot read: assume it may have gone out
                    c["status"], c["checkNote"] = "check_needed", "unexpected answer from the WhatsApp platform"
                store.save_state(state)
                raise
            store.audit(state, "WA_CAMPAIGN_SEND", {"id": cid, "status": c["status"], "by": _actor()})
            store.save_state(state)
        return msg
    msg = _ok_or_flash(run)
    if msg:
        flash(msg)
    return redirect(url_for("growth.whatsapp_campaign", cid=cid))


@growth_bp.post("/whatsapp/<cid>/refresh")
def whatsapp_refresh(cid):
    """Pulls delivered/read per number and the CSPs' replies from the platform. Reads only - never sends."""
    def run():
        state = store.load_state()
        c = wac.get(state, cid)
        note = ""
        if not c.get("jobId"):
            # A send the dashboard did not hear back about is found in the platform's history and attached here.
            entry = wac.find_platform_send(c, wa_bulk.send_history())
            if not entry:
                if c["status"] == "check_needed":
                    with store.transaction() as state:
                        c = wac.get(state, cid)
                        c["status"] = "draft"
                        c.pop("checkNote", None)
                        wac._log(c, _actor(), "check_found_nothing_sent")
                        store.save_state(state)
                    return "WhatsApp has no record of this campaign being sent, so nothing went out. It can be sent again."
                raise wac.CampaignError("WhatsApp has no record of this campaign being sent yet.")
            with store.transaction() as state:
                wac.adopt_send(wac.get(state, cid), entry, _actor())
                store.save_state(state)
            c = wac.get(store.load_state(), cid)
            note = f"Found this campaign's send on WhatsApp ({entry.get('sent', '?')} messages) and attached it. "
        raw = wa_bulk.delivery_status(c["jobId"])
        delivery, errors = wac.delivery_rows(raw), wac.delivery_errors(raw)
        phones = {r["phone"] for r in c["recipients"]}
        try:
            replies = wac.reply_rows(wa_bulk.incoming_messages(), phones, c.get("sentAt"))
        except wa_bulk.PlatformError:
            replies = None                                    # replies are a bonus: delivery status still updates
        with store.transaction() as state:
            c = wac.get(state, cid)
            c["delivery"].update(delivery)
            c["deliveryErrors"] = errors
            if replies is not None:
                c["replies"] = replies
            c["deliveryAt"] = wac._now()
            store.save_state(state)
        return (note + f"Updated: delivery status for {len(delivery)} numbers"
                + ("" if replies is None else f", {len(replies)} replies") + ".")
    msg = _ok_or_flash(run)
    if msg:
        flash(msg)
    return redirect(url_for("growth.whatsapp_campaign", cid=cid))


@growth_bp.get("/whatsapp/<cid>/export.csv")
def whatsapp_export(cid):
    """Per-CSP progress as CSV - the follow-up lists (AI calls, RM calls, reminders) start from here."""
    state = store.load_state()
    c = wac.get(state, cid)
    rows, _ = wac.funnel(state, c)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["CSP code", "Name", "Mobile", "RM", "Delivery", "Replied", "Clicked at", "Order", "Order status"])
    for r in rows:
        w.writerow([r["cspCode"], r["name"], r["phone"], r["rm"], r["delivery"], "yes" if r["replied"] else "",
                    r["clickedAt"] or "", r["orderId"] or "", r["orderStatus"] or ""])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={cid}_progress.csv", "Cache-Control": "no-store"})
