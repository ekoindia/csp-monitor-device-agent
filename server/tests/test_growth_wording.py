"""AI-written suggestions for the Business growth tab: what leaves the server, what is accepted back, and when it stops being shown.
The model is always a fake here."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from growth_intel import aiwording, ingest, notes_cli
from tests.test_diagnosis import DiagBase
from tests.test_growth_analytics import add_fleet, impact_grid, row, sheet

HIGH = row("1A850001", **{"Total Transaction Count August'26": 60, "Circle (LHO)": "Patna", "Relationship Manager": "Vandana"})
LOW = row("1A850002", **{"Total Transaction Count August'26": 150, "Aug'26": 9000})        # improving: a Low-priority suggestion
GOOD_TEXT = ("Total transactions fell 40.0% between 2026-07 and 2026-08, from 100 to 60, while commission held at 6000. "
             "This CSP has no agent data yet, so device health is unknown, and the agent's effect cannot be measured yet.")
GOOD_ACTION = "Arrange a business-development call to ask the operator about footfall and service availability, and agree one change to try before the next review."
FMT = aiwording.FORMAT


def reply(text=GOOD_TEXT, action=GOOD_ACTION):
    return json.dumps({"suggested_action": action, "explanation": text})


class Base(unittest.TestCase):
    def setUp(self):
        from tests.helpers import make_test_app
        self.app, self.path = make_test_app()
        self.conn = db.get_connection()
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        self.addCleanup(self.conn.close)

    def load(self, *rows):
        res = ingest.import_grid(self.conn, sheet(*rows), "upload")
        self.conn.commit()
        self.assertEqual(res["status"], "ok", res)
        add_fleet(self.conn, *[r["CSP ID"] for r in rows])                       # only CSPs on the Fleet page are exported

    def export(self, priority="All"):
        return aiwording.export_facts(self.conn, priority)


class WhatLeavesTheServer(Base):
    def test_only_numbers_under_an_opaque_reference_for_fleet_csps_with_a_suggestion(self):
        self.load(HIGH, LOW, row("1A850003"))                                  # the third has no suggestion at all
        doc = self.export()
        self.assertEqual(len(doc["items"]), 2)
        self.assertEqual(len(self.export("High")["items"]), 1)
        dump = json.dumps(doc)
        for secret in ("1A850001", "Patna", "Vandana", "1A85"):
            self.assertNotIn(secret, dump)
        item = next(i for i in doc["items"] if i["decided_by_the_system"]["priority"] == "High")
        self.assertRegex(item["ref"], r"^csp-[0-9a-f]{10}$")
        self.assertEqual(item["transactions"]["change_percent"], -40.0)
        self.assertEqual(doc["snapshot_sha256"], ingest.latest_snapshot(self.conn)["content_sha256"])
        self.assertNotIn("1A850001", aiwording.build_prompt(item))
        self.assertEqual((item["agent"]["agent_since"], item["agent"]["can_be_measured_yet"]), ("2026-10-10", False))
        self.assertIn("no complete month after the agent", item["agent"]["why_not"])

    def test_non_fleet_csps_are_never_exported(self):
        res = ingest.import_grid(self.conn, sheet(HIGH), "upload")
        self.conn.commit()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(self.export()["items"], [])

    def test_the_agent_comparison_is_included_once_it_can_be_measured(self):
        grid, fleet = impact_grid()
        ingest.import_grid(self.conn, grid, "upload")
        add_fleet(self.conn, *fleet, first_seen="2026-07-10")
        item = self.export()["items"][0]
        self.assertTrue(item["agent"]["can_be_measured_yet"])
        self.assertEqual(item["agent"]["this_csp_before_vs_after"]["total_txn"]["change_percent"], 50.0)
        self.assertEqual(item["agent"]["fleet_vs_other_csps_median_change_percent"]["total_txn"], {"fleet": 50.0, "other_csps": 10.0})
        aiwording.validate_text("The agent comparison shows a 50% rise for Fleet CSPs against 10% for the others, an observed difference.", item)
        with self.assertRaises(ValueError):
            aiwording.validate_text("The agent comparison shows a 55% rise for Fleet CSPs against 10% for the others, an observed difference.", item)

    def test_references_repeat_and_depend_on_the_data(self):
        self.assertEqual(aiwording.ref_for("a", "1A850001"), aiwording.ref_for("a", "1A850001"))
        self.assertNotEqual(aiwording.ref_for("a", "1A850001"), aiwording.ref_for("b", "1A850001"))

    def test_nothing_to_export_without_data(self):
        with self.assertRaises(ValueError):
            self.export()


class Checks(Base):
    def facts(self):
        self.load(HIGH)
        return self.export()["items"][0]

    def test_a_faithful_explanation_is_accepted_in_any_number_style(self):
        f = self.facts()
        self.assertEqual(aiwording.validate_text(GOOD_TEXT, f), GOOD_TEXT)
        aiwording.validate_text("Transactions fell 40% from 100 to 60 between 2026-07 and 2026-08, so a call about footfall seems reasonable.", f)

    def test_each_kind_of_bad_explanation_is_refused(self):
        f = self.facts()
        bad = {"an invented number": "Transactions fell 55% from 100 to 60 over the two months, so a call seems reasonable to arrange.",
               "a claimed cause": "Transactions fell 40.0% from 100 to 60 and this was caused by a broken device at the centre.",
               "a forecast": "Transactions fell 40.0% from 100 to 60 and they will recover quickly once the operator is called.",
               "a promise": "Transactions fell 40.0% from 100 to 60; a visit will guarantee better results for this operator soon.",
               "an offer": "Transactions fell 40.0% from 100 to 60; the operator could buy a printer to earn more from customers.",
               "markup": "Transactions fell 40.0% from 100 to 60 <script>alert(1)</script> so please arrange a call this week.",
               "personal data": "Transactions fell 40.0% from 100 to 60; call the operator on 9876543210 to discuss the drop soon.",
               "too short": "Fell 40%.", "not text": None}
        for label, text in bad.items():
            with self.assertRaises(ValueError, msg=label):
                aiwording.validate_text(text, f)

    def test_the_suggested_action_has_its_own_checks(self):
        f = self.facts()
        self.assertEqual(aiwording.validate_action(GOOD_ACTION, f), GOOD_ACTION)
        for label, text in {"an invented number": "Call the operator within 3 days and ask about footfall at the centre this month.",
                            "an offer": "Offer the operator a discount on a new printer so that footfall improves at the centre.",
                            "a promise": "Visit the operator; this will guarantee that transactions return to their earlier level.",
                            "too short": "Call them.", "not text": 5}.items():
            with self.assertRaises(ValueError, msg=label):
                aiwording.validate_action(text, f)
        try:
            aiwording.validate_action("Call within 3 days.", f)
        except ValueError as err:
            self.assertIn("suggested action", str(err))


class PcSide(Base):
    def doc(self):
        self.load(HIGH, row("1A850003", **{"Total Transaction Count August'26": 50}))
        return self.export()

    def test_good_answers_are_collected_and_bad_ones_are_retried_with_the_reason(self):
        doc = self.doc()
        prompts = []

        def complete(prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                return reply("Transactions fell 99% from 100 to 60 over two months, so a call about footfall seems reasonable here.")
            return reply(GOOD_TEXT if '"change_percent": -40.0' in prompt else GOOD_TEXT.replace("40.0%", "50.0%").replace("100 to 60", "100 to 50"))

        out = aiwording.write_notes(doc, complete, generator="claude-cli claude-fable-5-2")
        self.assertEqual((len(out["notes"]), len(out["rejected"])), (2, 0))
        self.assertIn("refused because the explanation used a number that is not in the facts", prompts[1])
        self.assertEqual(out["snapshot_sha256"], doc["snapshot_sha256"])
        self.assertEqual(out["generator"], "claude-cli claude-fable-5-2")
        self.assertEqual(out["notes"][0]["action"], GOOD_ACTION)

    def test_a_reply_without_a_suggested_action_is_refused(self):
        doc = self.doc()
        out = aiwording.write_notes(doc, lambda p: json.dumps({"explanation": GOOD_TEXT}), limit=1)
        self.assertEqual((len(out["notes"]), len(out["rejected"])), (0, 1))

    def test_persistent_refusals_are_listed_and_the_limit_applies(self):
        doc = self.doc()
        out = aiwording.write_notes(doc, lambda p: reply("Too short."), limit=1)
        self.assertEqual((len(out["notes"]), len(out["rejected"])), (0, 1))

    def test_a_model_that_keeps_failing_stops_the_run(self):
        doc = self.doc()
        doc["items"] = doc["items"] * 3

        def boom(prompt):
            raise ConnectionError("down")
        with self.assertRaises(RuntimeError):
            aiwording.write_notes(doc, boom, sleep=lambda s: None)

    def test_a_failed_call_is_retried_with_waits_and_the_error_is_reported_if_it_persists(self):
        doc = self.doc()
        calls, waits = {"n": 0}, []

        def flaky(prompt):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise ConnectionError("temporary network error")
            return reply(GOOD_TEXT if '"change_percent": -40.0' in prompt else GOOD_TEXT.replace("40.0%", "50.0%").replace("100 to 60", "100 to 50"))
        out = aiwording.write_notes(doc, flaky, sleep=waits.append)
        self.assertEqual((len(out["notes"]), len(out["rejected"])), (2, 0))
        self.assertEqual(waits, [6, 12])
        doc["items"] = doc["items"] * 3

        def boom(prompt):
            raise ConnectionError("usage limit reached")
        with self.assertRaises(RuntimeError) as ctx:
            aiwording.write_notes(doc, boom, sleep=lambda s: None)
        self.assertIn("usage limit reached", str(ctx.exception))

    def test_a_foreign_or_older_file_is_refused(self):
        with self.assertRaises(ValueError):
            aiwording.write_notes({"items": []}, lambda p: "")
        with self.assertRaises(ValueError):
            aiwording.write_notes({"format": 1, "items": []}, lambda p: "")


class ServerImport(Base):
    def prepared(self):
        self.load(HIGH)
        doc = self.export()
        return doc, {"format": FMT, "snapshot_sha256": doc["snapshot_sha256"], "generator": "claude-cli claude-fable-5-2",
                     "generated_at": "2026-11-12T10:00:00+00:00",
                     "notes": [{"ref": doc["items"][0]["ref"], "text": GOOD_TEXT, "action": GOOD_ACTION}]}

    def test_good_notes_are_stored_and_bad_ones_are_checked_again(self):
        doc, notes = self.prepared()
        ref = doc["items"][0]["ref"]
        notes["notes"] += [{"ref": "csp-0000000000", "text": GOOD_TEXT, "action": GOOD_ACTION},
                           {"ref": ref, "text": "Fell by 55%, because of the device.", "action": GOOD_ACTION},
                           {"ref": ref, "text": GOOD_TEXT, "action": "Offer a discount on a printer to the operator at once."},
                           {"ref": ref, "text": GOOD_TEXT}]                      # no action at all
        res = aiwording.import_notes(self.conn, notes, "tester")
        self.conn.commit()
        self.assertEqual(res["stored"], 1)
        self.assertEqual(len(res["rejected"]), 4)
        saved = self.conn.execute("SELECT text, action_text, generated_by FROM gi_ai_notes").fetchone()
        self.assertEqual((saved["text"], saved["action_text"], saved["generated_by"]), (GOOD_TEXT, GOOD_ACTION, "claude-cli claude-fable-5-2"))

    def test_notes_for_older_data_are_refused_and_importing_twice_keeps_one(self):
        doc, notes = self.prepared()
        with self.assertRaises(ValueError):
            aiwording.import_notes(self.conn, dict(notes, snapshot_sha256="0" * 64))
        aiwording.import_notes(self.conn, notes)
        aiwording.import_notes(self.conn, notes)
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM gi_ai_notes").fetchone()["n"], 1)

    def test_an_odd_generator_name_is_not_stored(self):
        doc, notes = self.prepared()
        notes["generator"] = "<b>x</b>" * 10
        aiwording.import_notes(self.conn, notes)
        self.assertEqual(self.conn.execute("SELECT generated_by FROM gi_ai_notes").fetchone()["generated_by"], "claude-cli")

    def test_the_server_commands_round_trip(self):
        self.load(HIGH)
        d = tempfile.mkdtemp()
        facts_path, notes_path = os.path.join(d, "facts.json"), os.path.join(d, "notes.json")
        self.assertEqual(notes_cli.main(["export", "--out", facts_path]), 0)
        with open(facts_path, encoding="utf-8") as fh:
            doc = json.load(fh)
        with open(notes_path, "w", encoding="utf-8") as fh:
            json.dump({"format": FMT, "snapshot_sha256": doc["snapshot_sha256"], "generator": "claude-cli",
                       "notes": [{"ref": doc["items"][0]["ref"], "text": GOOD_TEXT, "action": GOOD_ACTION}]}, fh)
        self.assertEqual(notes_cli.main(["import", notes_path]), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM gi_ai_notes").fetchone()["n"], 1)
        self.assertEqual(notes_cli.main(["import", os.path.join(d, "missing.json")]), 2)

    def test_an_existing_database_gets_the_new_column(self):
        self.conn.execute("DROP TABLE gi_ai_notes")
        self.conn.execute("CREATE TABLE gi_ai_notes (csp_code TEXT NOT NULL, source_sha256 TEXT NOT NULL, text TEXT NOT NULL, generated_by TEXT, "
                          "generated_at TEXT, imported_at TEXT NOT NULL, imported_by TEXT, PRIMARY KEY (csp_code, source_sha256))")
        self.conn.commit()
        db._migrate_gi_ai_notes(self.conn)
        self.assertIn("action_text", {r["name"] for r in self.conn.execute("PRAGMA table_info(gi_ai_notes)")})


class OnThePage(DiagBase):
    def load(self, *rows):
        with db.get_connection() as conn:
            ingest.import_grid(conn, sheet(*rows), "upload")
            conn.commit()
            add_fleet(conn, *[r["CSP ID"] for r in rows])

    def add_note(self, with_action=True):
        with db.get_connection() as conn:
            doc = aiwording.export_facts(conn)
            aiwording.import_notes(conn, {"format": FMT, "snapshot_sha256": doc["snapshot_sha256"], "generator": "claude-cli claude-fable-5-2",
                                         "notes": [{"ref": doc["items"][0]["ref"], "text": GOOD_TEXT, "action": GOOD_ACTION}]})
            if not with_action:
                conn.execute("UPDATE gi_ai_notes SET action_text=NULL")
            conn.commit()

    def test_the_ai_action_is_the_main_suggestion_and_disappears_when_the_data_changes(self):
        self._login()
        self.load(HIGH)
        self.add_note()
        page = self.client.get("/diagnosis-outcomes?view=growth").get_data(as_text=True)
        self.assertIn("Suggested action (AI):", page)
        self.assertIn(GOOD_ACTION[:40], page)
        self.assertIn(GOOD_TEXT[:40], page)
        self.assertNotIn("claude-cli claude-fable-5-2", page)                      # the credit line is no longer shown
        self.assertIn("Rules' baseline", page)                             # the rule-based wording is kept underneath
        detail = self.client.get("/diagnosis-outcomes/growth/1A850001").get_data(as_text=True)
        self.assertIn(GOOD_ACTION[:40], detail)
        csv = self.client.get("/diagnosis-outcomes/growth.csv").get_data(as_text=True)
        self.assertIn(GOOD_ACTION[:40], csv)
        self.assertIn(GOOD_TEXT[:40], csv)
        self.load(row("1A850001", **{"Total Transaction Count August'26": 59}))              # newer data: the old words describe other numbers
        page = self.client.get("/diagnosis-outcomes?view=growth").get_data(as_text=True)
        self.assertNotIn(GOOD_ACTION[:40], page)
        self.assertNotIn("Suggested action (AI):", page)

    def test_an_older_explanation_without_an_action_still_shows_with_the_rules_action(self):
        self._login()
        self.load(HIGH)
        self.add_note(with_action=False)
        page = self.client.get("/diagnosis-outcomes?view=growth").get_data(as_text=True)
        self.assertIn("AI explanation", page)
        self.assertIn("Business-development call", page)                        # the rules' sentence is the main suggestion
        self.assertNotIn("Suggested action (AI):", page)


if __name__ == "__main__":
    unittest.main()
