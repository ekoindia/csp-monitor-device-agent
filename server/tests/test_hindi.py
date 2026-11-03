"""Hindi on the CSP page: the English / हिंदी switch, and that a diagnosis written in English by the agent is shown in
Hindi when chosen (relationship managers who do not read English), with English unchanged for everyone else."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hindi
import software
from tests.test_diagnosis import DiagBase, diag


def missing_llt():
    """The finding the server itself raises when Ingenico LLT is missing (the one RMs could not read)."""
    return software.findings_for([{"key": "llt", "name": "Ingenico LLT", "verdict": "missing", "required": "5.2.4",
                                   "version": "", "source": ""}])[0]


class TranslateTests(unittest.TestCase):
    def test_a_known_sentence_becomes_hindi(self):
        self.assertEqual(hindi.translate("Symptom"), "समस्या क्या दिख रही है")

    def test_variable_parts_are_carried_over_and_translated_in_turn(self):
        self.assertEqual(hindi.translate("The micro-ATM software (Ingenico LLT) is not installed"),
                         "माइक्रो-ATM सॉफ्टवेयर (Ingenico LLT) इंस्टॉल नहीं है")
        self.assertEqual(hindi.translate("The micro-ATM is not detected"), "माइक्रो-ATM नहीं दिख रहा")
        self.assertEqual(hindi.translate("It was last detected 3 h ago"), "यह आखिरी बार 3 घंटे पहले दिखा था")

    def test_every_text_of_the_missing_software_finding_is_hindi(self):
        f = missing_llt()
        for text in [f["title"], f["symptom"], f["root_cause"]] + f["evidence"] + f["actions"]:
            out = hindi.translate(text)
            self.assertNotEqual(out, text)
            self.assertNotRegex(out, r"\b(the|is|not|from)\b", out)

    def test_an_unknown_sentence_stays_english_rather_than_being_guessed(self):
        self.assertEqual(hindi.translate("Something the rules have never seen"), "Something the rules have never seen")


class PageTests(DiagBase):
    def setUp(self):
        super().setUp()
        self._login()

    def show(self, lang=None):
        self.report(diag("SOFTWARE_ISSUE", "high", [dict(missing_llt(), device="biometric", blocks=True)],
                         summary="The micro-ATM software (Ingenico LLT) is not installed"))
        if lang:
            self.client.get("/lang/" + lang + "?next=/csp/CSP001")
        return self.client.get("/csp/CSP001").get_data(as_text=True)

    def test_english_is_the_default_and_unchanged(self):
        page = self.show()
        self.assertIn("Likely root cause", page)
        self.assertIn("The micro-ATM software (Ingenico LLT) is not installed", page)
        self.assertIn("हिंदी", page)                          # the switch is always offered

    def test_choosing_hindi_shows_the_diagnosis_in_hindi(self):
        page = self.show("hi")
        for text in ("संभावित असली कारण", "माइक्रो-ATM सॉफ्टवेयर (Ingenico LLT) इंस्टॉल नहीं है",
                     "इंस्टॉल करने के बाद PC रीस्टार्ट करें", "सॉफ्टवेयर की समस्या", "CSP के PC पर किसी व्यक्ति को यह काम करना होगा"):
            self.assertIn(text, page)
        self.assertNotIn("Likely root cause", page)

    def test_switching_back_to_english(self):
        self.show("hi")
        self.client.get("/lang/en")
        self.assertIn("Likely root cause", self.client.get("/csp/CSP001").get_data(as_text=True))

    def test_the_fleet_page_in_hindi(self):
        self.show("hi")
        page = self.client.get("/").get_data(as_text=True)
        for text in ("सभी CSP का हाल", "कुल CSP", "ऑनलाइन", "ध्यान देने की ज़रूरत", "स्थिति कैसे तय होती है",
                     "सॉफ्टवेयर की समस्या", "माइक्रो-ATM सॉफ्टवेयर (Ingenico LLT) इंस्टॉल नहीं है", "लॉग आउट"):
            self.assertIn(text, page)
        for text in ("Fleet Overview", "Total CSPs", "Needs attention", "How statuses are decided", "Logout"):
            self.assertNotIn(text, page)

    def test_the_fleet_page_stays_english_by_default(self):
        self.show()
        page = self.client.get("/").get_data(as_text=True)
        for text in ("Fleet Overview", "Total CSPs", "Needs attention", "Software issue", "Logout"):
            self.assertIn(text, page)

    def test_the_switch_returns_to_the_same_page_and_never_redirects_off_site(self):
        self.assertTrue(self.client.get("/lang/hi?next=/csp/CSP001").headers["Location"].endswith("/csp/CSP001"))
        for bad in ("//evil.example", "https://evil.example", "/\\evil.example"):
            loc = self.client.get("/lang/hi?next=" + bad).headers["Location"]
            self.assertNotIn("evil", loc)


if __name__ == "__main__":
    unittest.main()
