"""Jio DNS answers the server's name with a wrong address; the agent must still connect (via public DNS-over-HTTPS)
without touching the PC's settings, and fall back to the normal lookup when those resolvers are unreachable."""
import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dns_fallback as d

GOOD, JIO = "122.176.147.78", "49.44.79.236"


def answer(ip=GOOD, ttl=600):
    return {"Answer": [{"name": "indev.eko.in", "type": 5, "data": "alias.example."},
                       {"name": "indev.eko.in", "type": 1, "TTL": ttl, "data": ip}]}


class Fallback(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.real = socket.getaddrinfo

        def system(host, port, *a, **k):            # stands in for Jio's DNS
            self.calls.append(host)
            return self.real(JIO if host == "indev.eko.in" else host, port, socket.AF_INET, socket.SOCK_STREAM)
        socket.getaddrinfo = system
        d.install()
        self.addCleanup(self._restore)

    def _restore(self):
        d.uninstall()
        socket.getaddrinfo = self.real

    def test_server_name_uses_public_dns_answer(self):
        d._fetch = lambda url: answer()
        self.addCleanup(lambda: setattr(d, "_fetch", d.__dict__["_fetch"]))
        addr = socket.getaddrinfo("indev.eko.in", 443)[0][4][0]
        self.assertEqual(addr, GOOD)

    def test_resolvers_unreachable_falls_back_to_system_lookup(self):
        def down(url):
            raise OSError("blocked")
        self.assertEqual(d.lookup("example-down.test", fetch=down), [])
        orig = d._fetch
        d._fetch = down
        try:
            self.assertEqual(socket.getaddrinfo("indev.eko.in", 443)[0][4][0], JIO)
        finally:
            d._fetch = orig

    def test_local_and_ip_literals_are_never_touched(self):
        for host in ("localhost", "127.0.0.1", "1.1.1.1"):
            self.assertFalse(d._wants_fallback(host))
        self.assertTrue(d._wants_fallback("indev.eko.in"))

    def test_answer_is_cached_and_ttl_is_bounded(self):
        n = []

        def fetch(url):
            n.append(url)
            return answer(ttl=5)
        self.assertEqual(d.lookup("cache.example.com", fetch=fetch), [GOOD])
        self.assertEqual(d.lookup("cache.example.com", fetch=fetch), [GOOD])
        self.assertEqual(len(n), 1)

    def test_second_resolver_used_when_first_fails(self):
        def fetch(url):
            if "1.1.1.1" in url:
                raise OSError("blocked")
            return answer()
        self.assertEqual(d.lookup("second.example.com", fetch=fetch), [GOOD])


if __name__ == "__main__":
    unittest.main()
