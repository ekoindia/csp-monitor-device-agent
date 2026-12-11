"""Daily housekeeping: a consistent backup of the database, and removal of old operational events.

- Backup: SQLite's online backup API (safe while the server is running) into <database folder>/backups/, newest KEEP_BACKUPS kept.
- Retention: device events older than EVENT_RETENTION_DAYS are deleted. The admin audit log is NOT purged here (it is evidence).
Backups hold the same data as the live database, so they must be protected the same way (owner-only folder, never copied to
shared or public locations)."""
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger("csp_monitor.maintenance")

KEEP_BACKUPS = 7
EVENT_RETENTION_DAYS = 180


def backup(db_file: str, keep: int = KEEP_BACKUPS, now: datetime = None) -> str:
    now = now or datetime.now(timezone.utc)
    folder = os.path.join(os.path.dirname(os.path.abspath(db_file)), "backups")
    os.makedirs(folder, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    target = os.path.join(folder, "monitor-%s.db" % now.strftime("%Y%m%d-%H%M%S"))
    src = sqlite3.connect(db_file)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    old = sorted(f for f in os.listdir(folder) if f.startswith("monitor-") and f.endswith(".db"))[:-keep]
    for f in old:
        try:
            os.remove(os.path.join(folder, f))
        except OSError:
            pass
    return target


def purge_old_events(conn, days: int = EVENT_RETENTION_DAYS, now: datetime = None) -> int:
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat(timespec="seconds")
    cur = conn.execute("DELETE FROM events WHERE occurred_at < ?", (cutoff,))
    conn.commit()
    return cur.rowcount


def run_once(db_file: str, get_connection) -> None:
    try:
        path = backup(db_file)
        log.info("database backup written: %s", path)
    except Exception:
        log.exception("database backup failed")
    try:
        with get_connection() as conn:
            n = purge_old_events(conn)
        log.info("retention: %d old events removed", n)
    except Exception:
        log.exception("retention purge failed")


def start(db_file_fn, get_connection, first_delay=120, every=24 * 3600):
    def loop():
        time.sleep(first_delay)
        while True:
            run_once(db_file_fn(), get_connection)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="csp-monitor-maintenance").start()
