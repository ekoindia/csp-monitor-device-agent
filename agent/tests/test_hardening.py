"""Local page cannot be driven by a web page; the server address must be https; installer rejects http://."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config_store  # noqa: E402
import local_ui  # noqa: E402


class LocalGuard(unittest.TestCase):
    def setUp(self):
        self.c = local_ui.app.test_client()

    def test_a_foreign_host_name_is_refused(self):
        self.assertEqual(self.c.get("/status", headers={"Host": "evil.example.com:5057"}).status_code, 403)

    def test_a_cross_site_post_is_refused_but_a_local_one_is_not(self):
        r = self.c.post("/report_now", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/configure", json={}, headers={"Origin": "http://127.0.0.1:5057"})
        self.assertNotEqual(r.status_code, 403)

    def test_the_page_itself_still_loads_on_localhost(self):
        self.assertEqual(self.c.get("/", headers={"Host": "127.0.0.1:5057"}).status_code, 200)

    def test_plain_http_server_address_is_not_saved(self):
        r = self.c.post("/configure", json={"server_url": "http://indev.eko.in/x"}).get_json()
        self.assertFalse(r["ok"])


class SecureUrl(unittest.TestCase):
    def test_rules(self):
        ok = config_store.is_secure_server_url
        self.assertTrue(ok("https://indev.eko.in/csp-device-heartbeat"))
        self.assertTrue(ok("http://127.0.0.1:5100"))
        self.assertTrue(ok("http://localhost:5100"))
        self.assertFalse(ok("http://indev.eko.in"))
        self.assertFalse(ok("http://localhost.evil.com"))
        self.assertFalse(ok("http://127.0.0.1@evil.com"))
        self.assertFalse(ok("ftp://x"))
        self.assertFalse(ok(""))


if __name__ == "__main__":
    unittest.main()
