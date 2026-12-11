"""Central server DB (SQLite, local to wherever this server runs)."""
import os
import sqlite3
from datetime import datetime, timezone

_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(_DIR, "schema.sql")


def db_path() -> str:
    # Read lazily (not once at import time) so tests can point this at an
    # isolated temp file per test just by setting the env var before calling
    # get_connection()/setup() - no module reloading required.
    return os.environ.get("CSP_MONITOR_DB_PATH", os.path.join(_DIR, "monitor.db"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection() -> sqlite3.Connection:
    # Without WAL mode, SQLite's default rollback-journal locking means any
    # write (a CSP's heartbeat landing) blocks every other connection from
    # even reading until it finishes - with many CSPs reporting every few
    # minutes, an admin loading the dashboard can randomly stall waiting for
    # whichever write happened to be in flight. WAL mode lets readers proceed
    # concurrently with a single writer instead of blocking. busy_timeout is
    # a safety net for the remaining rare case (two writes overlapping)
    # instead of failing immediately with "database is locked".
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _migrate_admin_users(conn):
    """Accounts for relationship managers / data collectors (read-only). Existing rows keep working: they become role 'admin'
    with no forced password change, so the administrator's login and password are left exactly as they are."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(admin_users)").fetchall()}
    for name, ddl in (("role", "TEXT NOT NULL DEFAULT 'admin'"), ("full_name", "TEXT"), ("title", "TEXT"),
                      ("must_change_password", "INTEGER NOT NULL DEFAULT 0"), ("disabled", "INTEGER NOT NULL DEFAULT 0"),
                      ("last_login_at", "TEXT"), ("password_changed_at", "TEXT")):
        if name not in existing:
            conn.execute(f"ALTER TABLE admin_users ADD COLUMN {name} {ddl}")


def _migrate_api_keys_table(conn):
    """One-time migration: the original schema stored api_keys.api_key in
    PLAINTEXT. This rebuilds the table with api_key_hash/api_key_suffix
    instead, hashing every existing key IN PLACE - no CSP needs a new key,
    the actual secret value is unchanged, only how it's stored. Safe to run
    on every startup: no-ops once the new column already exists. Uses the
    create-new-table/copy/drop/rename pattern since SQLite can't relax a
    NOT NULL constraint or rename semantics with a plain ALTER TABLE."""
    from security import hash_api_key, key_suffix

    existing = {row["name"] for row in conn.execute("PRAGMA table_info(api_keys)").fetchall()}
    if "api_key_hash" in existing:
        return  # already migrated

    conn.execute("""
        CREATE TABLE api_keys_new (
            csp_id          TEXT PRIMARY KEY,
            api_key_hash    TEXT NOT NULL,
            api_key_suffix  TEXT NOT NULL DEFAULT '',
            name            TEXT,
            active          INTEGER NOT NULL DEFAULT 1,
            created_at      TEXT NOT NULL,
            last_used_at    TEXT
        )
    """)
    old_rows = conn.execute("SELECT * FROM api_keys").fetchall()
    for r in old_rows:
        plaintext = r["api_key"]
        conn.execute(
            """INSERT INTO api_keys_new
                   (csp_id, api_key_hash, api_key_suffix, name, active, created_at)
               VALUES (?,?,?,?,?,?)""",
            (r["csp_id"], hash_api_key(plaintext), key_suffix(plaintext),
             r["name"], r["active"], r["created_at"]))
    conn.execute("DROP TABLE api_keys")
    conn.execute("ALTER TABLE api_keys_new RENAME TO api_keys")


def _migrate_csps_columns(conn):
    """Add any csps columns introduced after this DB was first created, via
    ALTER TABLE ADD COLUMN - skipped if the column already exists. Safe to
    run on every startup, including against an already-migrated DB."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(csps)").fetchall()}
    new_columns = {
        "printer_test_ran": "INTEGER NOT NULL DEFAULT 0",
        "printer_test_ok": "INTEGER NOT NULL DEFAULT 0",
        "printer_test_detail": "TEXT",
        "printer_test_checked_at": "TEXT",
        "printer_present": "INTEGER NOT NULL DEFAULT 0",
        "microatm_present": "INTEGER NOT NULL DEFAULT 0",
        "agent_version": "TEXT",
        "schema_version": "INTEGER",
        "os_info": "TEXT",
        "hostname": "TEXT",
        "biometric_configured": "INTEGER NOT NULL DEFAULT 0",
        "biometric_present": "INTEGER NOT NULL DEFAULT 0",
        "biometric_ok": "INTEGER NOT NULL DEFAULT 0",
        "biometric_status": "TEXT",
        "gps_configured": "INTEGER NOT NULL DEFAULT 0",
        "gps_present": "INTEGER NOT NULL DEFAULT 0",
        "gps_ok": "INTEGER NOT NULL DEFAULT 0",
        "gps_status": "TEXT",
        # NULL = the agent does not report it (older versions); 0/1 = reported
        "printer_verified": "INTEGER",
        "microatm_verified": "INTEGER",
        "biometric_verified": "INTEGER",
        "gps_verified": "INTEGER",
        # Remote-update support. NULL = a legacy agent that has never reported it (cannot update itself:
        # it needs the one-time bootstrap). Reported by every agent that has the updater.
        "update_capable": "INTEGER",
        "updater_version": "TEXT",
        "agent_sequence": "INTEGER",
        # Morpho RD service state (READY / NOT_READY / NO_ANSWER) and since when - for fleet-wide outage detection
        "biometric_rd_state": "TEXT",
        "biometric_rd_since": "TEXT",
    }
    for col_name, col_type in new_columns.items():
        if col_name not in existing:
            conn.execute(f"ALTER TABLE csps ADD COLUMN {col_name} {col_type}")


def _migrate_device_issues(conn):
    """Unified issue record: transaction impact (confirmed / potential / none) and the device's serial number."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(device_issues)").fetchall()}
    for name, ddl in (("impact", "TEXT"), ("device_serial", "TEXT")):
        if name not in existing:
            conn.execute(f"ALTER TABLE device_issues ADD COLUMN {name} {ddl}")


def _migrate_gi_ai_notes(conn):
    """The AI-written suggested action was added after the table first shipped."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(gi_ai_notes)").fetchall()}
    if existing and "action_text" not in existing:
        conn.execute("ALTER TABLE gi_ai_notes ADD COLUMN action_text TEXT")


def _create_bootstrap_admin(conn):
    """First start on an empty database. There is NO built-in password:
    - CSP_MONITOR_ADMIN_PASSWORD (a deployment secret) is used if set, or
    - a random one-time password is generated, written to initial_admin_password.txt beside the database (owner-only) and the
      administrator is forced to choose their own at first login.
    Nothing readable in the source code can ever log in."""
    import logging
    import secrets
    from auth import hash_password
    log = logging.getLogger("csp_monitor.db")
    given = os.environ.get("CSP_MONITOR_ADMIN_PASSWORD", "")
    if given:
        if len(given) < 10:
            log.warning("CSP_MONITOR_ADMIN_PASSWORD is shorter than 10 characters - choose a stronger one")
        password, force = given, 0
    else:
        password, force = secrets.token_urlsafe(12), 1
        target = os.path.join(os.path.dirname(os.path.abspath(db_path())), "initial_admin_password.txt")
        try:
            with open(target, "w", encoding="utf-8") as f:
                f.write("Login ID: admin\nOne-time password: %s\nYou must change it at first login. Delete this file afterwards.\n" % password)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            log.warning("First start: a one-time admin password was written to %s - read it, sign in, change it, delete the file", target)
        except OSError:
            log.error("Could not write the one-time admin password file; set CSP_MONITOR_ADMIN_PASSWORD and restart with an empty database")
    conn.execute("INSERT INTO admin_users (login_id, password, created_at) VALUES (?,?,?)", ("admin", hash_password(password), _now()))
    return force


def setup():
    with get_connection() as conn:
        with open(SCHEMA, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        cur = conn.execute("SELECT COUNT(*) c FROM admin_users").fetchone()
        if cur["c"] == 0:
            force_change = _create_bootstrap_admin(conn)
        _migrate_csps_columns(conn)
        _migrate_admin_users(conn)
        if cur["c"] == 0 and force_change:
            conn.execute("UPDATE admin_users SET must_change_password=1 WHERE login_id='admin'")
        _migrate_api_keys_table(conn)
        _migrate_device_issues(conn)
        _migrate_gi_ai_notes(conn)
        import software
        software.seed_defaults(conn)
        conn.commit()
