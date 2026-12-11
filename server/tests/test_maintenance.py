import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import maintenance  # noqa: E402


class Maintenance(unittest.TestCase):
    def test_backup_is_a_readable_copy_and_only_the_newest_are_kept(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "m.db")
        c = sqlite3.connect(f); c.execute("CREATE TABLE t(x)"); c.execute("INSERT INTO t VALUES (7)"); c.commit(); c.close()
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for i in range(10):
            target = maintenance.backup(f, keep=3, now=base + timedelta(days=i))
        kept = os.listdir(os.path.join(d, "backups"))
        self.assertEqual(len(kept), 3)
        self.assertEqual(sqlite3.connect(target).execute("SELECT x FROM t").fetchone()[0], 7)

    def test_old_events_are_removed_and_recent_ones_stay(self):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, occurred_at TEXT)")
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        for days in (400, 181, 10):
            c.execute("INSERT INTO events (occurred_at) VALUES (?)", ((now - timedelta(days=days)).isoformat(),))
        self.assertEqual(maintenance.purge_old_events(c, 180, now), 2)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
