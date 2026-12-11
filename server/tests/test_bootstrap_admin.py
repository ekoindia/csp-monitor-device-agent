"""There is no built-in admin password: a fresh database uses a deployment secret or a random one-time password."""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402
from auth import verify_password  # noqa: E402


class Bootstrap(unittest.TestCase):
    def fresh(self, env):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "m.db")
        with mock.patch.dict(os.environ, dict(env, CSP_MONITOR_DB_PATH=path), clear=False):
            if "CSP_MONITOR_ADMIN_PASSWORD" not in env:
                os.environ.pop("CSP_MONITOR_ADMIN_PASSWORD", None)
            db.setup()
        c = sqlite3.connect(path); c.row_factory = sqlite3.Row
        return d, c.execute("SELECT * FROM admin_users WHERE login_id='admin'").fetchone()

    def test_env_secret_is_used_and_nothing_else_works(self):
        _, row = self.fresh({"CSP_MONITOR_ADMIN_PASSWORD": "Str0ng-Deploy-Secret"})
        self.assertTrue(verify_password("Str0ng-Deploy-Secret", row["password"]))
        self.assertFalse(verify_password("admin123", row["password"]))

    def test_without_a_secret_a_random_one_time_password_is_generated_and_must_be_changed(self):
        d, row = self.fresh({})
        self.assertFalse(verify_password("admin123", row["password"]))
        self.assertEqual(row["must_change_password"], 1)
        text = open(os.path.join(d, "initial_admin_password.txt"), encoding="utf-8").read()
        pw = text.split("One-time password: ")[1].splitlines()[0]
        self.assertTrue(verify_password(pw, row["password"]))
        self.assertGreaterEqual(len(pw), 12)


if __name__ == "__main__":
    unittest.main()
