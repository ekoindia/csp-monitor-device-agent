"""Device Sales -> WhatsApp campaigns: who is messaged, personal tracked links, the dry-run / typed-confirmation / send-once
guards, and the delivered / replied / clicked / ordered funnel. The WhatsApp platform is faked: nothing is ever sent."""
import json
import os
from unittest import mock

from growth_platform import wa_bulk, wa_campaigns as wac
from growth_platform.core import store as gstore
from tests.test_growth_platform import GrowthCase, operator
from tests.test_routes import _extract_csrf

LIVE = {"GROWTH_WHATSAPP_MODE": "live"}


class FakePlatform:
    def __init__(self, send_result=None):
        self.calls, self.send_result = [], send_result or {"action": "sent", "job_id": "job-1", "sent": 1, "failed": 0}
        self.history, self.send_raises = [], None

    def __call__(self, name, args):
        self.calls.append((name, args))
        if name == "smart_send_from_messages":
            if self.send_raises:
                raise self.send_raises
            return self.send_result
        if name == "get_send_history":
            return {"items": self.history} if len(self.history) != 1 else self.history[0]
        # Shapes as the real platform answers them (checked against it with read-only calls).
        if name == "get_delivery_status":
            return {"counts": {"read": 1}, "rows": [{"phone": "919000000001", "delivery_status": "read", "sent_status": "sent",
                                                     "wamid": "w1", "delivery_error": None, "delivery_updated_at": None}]}
        if name == "get_incoming_messages":
            return {"items": [{"from_phone": "919000000001", "body": "Mujhe call karein", "sent_at": "2099-01-01T10:00:00+00:00",
                               "msg_type": "text", "profile_name": "x", "wamid": "w2"},
                              {"from_phone": "919999999999", "body": "someone else", "sent_at": "2099-01-01T10:00:00+00:00"}]}
        raise AssertionError(name)

    def sends(self):
        return [a for n, a in self.calls if n == "smart_send_from_messages"]


class WhatsAppCase(GrowthCase):
    def setUp(self):
        super().setUp()
        ops = [dict(operator("1A000001"), mobile="9000000001"),                 # no device: can order a Micro ATM
               dict(operator("1A000002", matm=True), mobile="9000000002"),      # owns a Micro ATM: can order a printer
               dict(operator("1A000003", matm=True, printer=True), mobile="9000000003"),
               dict(operator("1A000004"), mobile="12345")]                      # no usable mobile
        with open(os.path.join(self.data_dir, "csps.json"), "w", encoding="utf-8") as f:
            json.dump({"source": "t", "sheet": "t", "importedAt": "2099-01-01T00:00:00+00:00", "rowCount": 4, "cspCount": 4,
                       "duplicateCodes": [], "csps": ops}, f)
        self.platform = FakePlatform()
        patcher = mock.patch.object(wa_bulk, "call_tool", self.platform)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._login()

    def token(self):
        return _extract_csrf(self.client.get("/growth/whatsapp").get_data(as_text=True))

    def post(self, url, **data):
        return self.client.post(url, data=dict(data, csrf_token=self.token()), follow_redirects=True)

    def create(self, product="MATM"):
        self.post("/growth/whatsapp/new", product=product, name="Test run", message=wac.DEFAULT_MESSAGE[product])
        return gstore.load_state()["waCampaigns"][-1]


class Audience(WhatsAppCase):
    def test_only_csps_who_can_order_with_a_mobile(self):
        state = gstore.load_state()
        matm, skipped = wac.audience(state, "MATM")
        printer, _ = wac.audience(state, "PRINTER")
        self.assertEqual([r["cspCode"] for r in matm], ["1A000001"])
        self.assertEqual(skipped["no_mobile"], 1)
        self.assertEqual([r["cspCode"] for r in printer], ["1A000002"])     # a printer needs a Micro ATM first
        self.assertEqual(matm[0]["phone"], "919000000001")

    def test_a_draft_gives_each_csp_a_personal_tracked_link_and_sends_nothing(self):
        c = self.create()
        r = c["recipients"][0]
        self.assertIn(f"/growth/go/{r['token']}", r["message"])
        self.assertIn("1A000001", r["message"])
        self.assertIn(r["token"], gstore.load_state()["tokens"])
        self.assertEqual((c["status"], self.platform.calls), ("draft", []))

    def test_message_rules(self):
        for bad in ("Hello {name}", "{name} order here {link} thanks", "Hi {link} {phone} ok", ""):
            with self.assertRaises(wac.CampaignError):
                wac.validate_message(bad)
        wac.validate_message("Hi {name}, order: {link} - Team Eko")


class Sending(WhatsAppCase):
    def test_dry_mode_never_calls_the_platform(self):
        c = self.create()
        page = self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1").get_data(as_text=True)
        self.assertIn("Dry run", page)
        self.post(f"/growth/whatsapp/{c['id']}/test", phone="8789053504")
        self.assertEqual(self.platform.sends(), [])
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "draft")

    def test_live_send_needs_the_exact_count_and_happens_once(self):
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.assertIn("Type the exact number", self.post(f"/growth/whatsapp/{c['id']}/send", confirm="5").get_data(as_text=True))
            self.assertEqual(self.platform.sends(), [])
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
            page = self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1").get_data(as_text=True)
        self.assertEqual(len(self.platform.sends()), 1)
        self.assertIn("already been sent", page)
        sent = self.platform.sends()[0]
        self.assertEqual((sent["category"], sent["phone_column"], sent["message_column"]), ("MARKETING", "phone", "message"))
        self.assertEqual(sent["contacts"][0]["phone"], "919000000001")
        c = gstore.load_state()["waCampaigns"][-1]
        self.assertEqual((c["status"], c["jobId"]), ("sent", "job-1"))

    def test_waiting_for_meta_approval_can_be_sent_again(self):
        self.platform.send_result = {"action": "created", "template_name": "auto_x"}
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
            self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "awaiting_approval")
            self.platform.send_result = {"action": "sent", "job_id": "job-2", "sent": 1}
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "sent")
        self.assertEqual(len(self.platform.sends()), 2)

    def test_a_test_goes_to_one_typed_number_with_no_csp_link(self):
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.post(f"/growth/whatsapp/{c['id']}/test", phone="8789053504")
        contacts = self.platform.sends()[0]["contacts"]
        self.assertEqual([x["phone"] for x in contacts], ["918789053504"])
        self.assertNotIn("/go/", contacts[0]["message"])

    def test_posts_need_the_csrf_token(self):
        c = self.create()
        r = self.client.post(f"/growth/whatsapp/{c['id']}/send", data={"confirm": "1"})
        self.assertEqual(r.status_code, 400)


class NeverTwice(WhatsAppCase):
    """A send whose answer is lost (it went out, the dashboard did not hear back) must never be sent again."""
    def history_entry(self, cid, job="job-9"):
        return {"sheet_name": f"device-sales-{cid}-MATM", "job_id": job, "sent": 1, "failed": 0, "skipped": 0,
                "timestamp": "2026-11-30T10:04:04.17+00:00", "type": "template"}

    def test_a_lost_answer_marks_check_needed_and_blocks_every_resend(self):
        self.platform.send_raises = wa_bulk.PlatformError("The WhatsApp platform could not be reached (TimeoutError).")
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            page = self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1").get_data(as_text=True)
            self.assertIn("check needed", page)
            self.platform.send_raises = None
            self.assertIn("not certain", self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1").get_data(as_text=True))
            self.post(f"/growth/whatsapp/{c['id']}/test", phone="8789053504")
        self.assertEqual(len(self.platform.sends()), 1)                # only the first attempt
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "check_needed")

    def test_check_with_whatsapp_attaches_the_missed_send_and_its_failures(self):
        c = self.create()
        self.platform.history = [self.history_entry(c["id"])]
        self.post(f"/growth/whatsapp/{c['id']}/refresh")
        c = gstore.load_state()["waCampaigns"][-1]
        self.assertEqual((c["status"], c["jobId"], c["sendCounts"]["sent"]), ("sent", "job-9", 1))
        self.assertEqual(c["delivery"], {"919000000001": "read"})

    def test_send_attaches_an_existing_platform_send_instead_of_sending_again(self):
        c = self.create()
        self.platform.history = [self.history_entry(c["id"]), {"sheet_name": f"device-sales-{c['id']}-test", "job_id": "t",
                                                              "sent": 1, "timestamp": "2026-11-30T11:00:00+00:00"}]
        with mock.patch.dict(os.environ, LIVE):
            page = self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1").get_data(as_text=True)
        self.assertEqual(self.platform.sends(), [])
        self.assertIn("already sent", page)
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["jobId"], "job-9")   # the real send, not the test

    def test_check_that_finds_nothing_lets_it_be_sent_again(self):
        self.platform.send_raises = wa_bulk.PlatformError("lost")
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
        self.post(f"/growth/whatsapp/{c['id']}/refresh")
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "draft")

    def test_an_unreadable_answer_is_check_needed_not_draft(self):
        self.platform.send_result = {"action": "something-new"}
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
        self.assertEqual(gstore.load_state()["waCampaigns"][-1]["status"], "check_needed")

    def test_failure_reasons_are_counted_and_shown(self):
        raw = {"rows": [{"phone": "919000000001", "delivery_status": "failed", "delivery_error": "Business eligibility payment issue"},
                        {"phone": "919000000002", "delivery_status": "failed", "delivery_error": "Business eligibility payment issue"},
                        {"phone": "919000000003", "delivery_status": "failed", "delivery_error": "Message undeliverable"},
                        {"phone": "919000000004", "delivery_status": "read", "delivery_error": None}]}
        self.assertEqual(wac.delivery_errors(raw), {"Business eligibility payment issue": 2, "Message undeliverable": 1})
        c = self.create()
        self.platform.history = [self.history_entry(c["id"])]
        with mock.patch.object(wa_bulk, "delivery_status", return_value=raw):
            page = self.post(f"/growth/whatsapp/{c['id']}/refresh").get_data(as_text=True)
        self.assertIn("Business eligibility payment issue", page)
        self.assertIn("Meta billing", page)


class Tracking(WhatsAppCase):
    def test_delivery_replies_clicks_and_orders(self):
        c = self.create()
        with mock.patch.dict(os.environ, LIVE):
            self.post(f"/growth/whatsapp/{c['id']}/send", confirm="1")
        self.post(f"/growth/whatsapp/{c['id']}/refresh")
        token = c["recipients"][0]["token"]
        self.client.get(f"/growth/go/{token}")                      # the CSP taps their link
        with gstore.transaction() as state:
            state["orders"].append({"id": "ORD-9", "cspCode": "1A000001", "productId": "MATM", "status": "SUBMITTED",
                                    "createdAt": "2999-01-01T00:00:00+00:00"})
            gstore.save_state(state)
        state = gstore.load_state()
        rows, totals = wac.funnel(state, state["waCampaigns"][-1])
        self.assertEqual({k: totals[k] for k in ("delivered", "read", "replied", "clicked", "ordered")},
                         {"delivered": 1, "read": 1, "replied": 1, "clicked": 1, "ordered": 1})
        page = self.client.get(f"/growth/whatsapp/{c['id']}").get_data(as_text=True)
        self.assertIn("Mujhe call karein", page)
        csv_text = self.client.get(f"/growth/whatsapp/{c['id']}/export.csv").get_data(as_text=True)
        self.assertIn("1A000001", csv_text)
        self.assertIn("ORD-9", csv_text)

    def test_pages_need_the_console_login(self):
        self.client.get("/logout")
        self.assertEqual(self.client.get("/growth/whatsapp").status_code, 302)
