"""Dashboard accounts: the one administrator, and read-only "viewer" accounts for relationship managers (RM) and data collectors (DC).

Rules that keep this safe:
  * A viewer can only LOOK (Fleet, a CSP's page, Software, Diagnosis Outcomes). Everything that changes something, sends something or
    shows keys stays administrator-only. Enforced on the server (see routes.login_required / read_access_required), not by hiding buttons.
  * Administrator accounts are never created, reset, disabled or deleted from the Users screen. An administrator's password is
    changed only by that administrator, through the account screen, if they choose to.
  * People get a one-time temporary password and must choose their own at first sign-in. Passwords are stored hashed only; the
    temporary password is shown once and never written to the database, the audit log or the logs.
"""
import re
import secrets
from datetime import datetime, timezone

from auth import hash_password, verify_password
from events import record_audit

ROLES = ("admin", "viewer")
TITLES = ("RM", "DC", "TECH")
LOGIN_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")
MAX_BULK = 60
MIN_PASSWORD = 8
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # no look-alikes (0/O, 1/l/I)
_WEAK = {"admin123", "password", "password1", "12345678", "123456789", "qwertyuiop", "iloveyou", "welcome1", "abcd1234", "eko12345"}


class UserError(ValueError):
    """The message is safe to show on the page."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def temp_password():
    while True:
        pw = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        if any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw):
            return pw


def check_new_password(password, login_id="", full_name=""):
    pw = password or ""
    if len(pw) < MIN_PASSWORD:
        raise UserError("The new password must be at least %d characters." % MIN_PASSWORD)
    if len(pw) > 128:
        raise UserError("The new password is too long.")
    if not (any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)):
        raise UserError("Use both letters and numbers in the new password.")
    low = pw.lower()
    if low in _WEAK or low == (login_id or "").lower() or (full_name and low == full_name.lower().replace(" ", "")):
        raise UserError("That password is too easy to guess. Please choose another.")


def get(conn, login_id):
    row = conn.execute("SELECT * FROM admin_users WHERE lower(login_id)=lower(?)", ((login_id or "").strip(),)).fetchone()
    return dict(row) if row else None


def list_users(conn):
    return [dict(r) for r in conn.execute(
        "SELECT id, login_id, full_name, title, role, disabled, must_change_password, last_login_at, created_at "
        "FROM admin_users ORDER BY (role='admin') DESC, title, login_id")]


def touch_login(conn, login_id):
    conn.execute("UPDATE admin_users SET last_login_at=? WHERE login_id=?", (_now(), login_id))


# ----------------------------------------------------------------------------------------------------------- creating
def _clean_name(name):
    name = " ".join(str(name or "").split())
    if not name:
        raise UserError("Enter the person's name.")
    return name[:80]


def create_viewer(conn, actor, login_id, full_name, title=""):
    """-> temporary password (shown once). Raises UserError."""
    login_id = (login_id or "").strip().lower()
    if not LOGIN_RX.match(login_id):
        raise UserError("The login must be 3-32 characters: lower-case letters, numbers, dot, dash or underscore.")
    title = (title or "").strip().upper()
    if title and title not in TITLES:
        raise UserError("The role must be RM, DC or TECH.")
    name = _clean_name(full_name)
    if get(conn, login_id):
        raise UserError("The login '%s' already exists." % login_id)
    pw = temp_password()
    conn.execute("INSERT INTO admin_users (login_id, password, created_at, role, full_name, title, must_change_password) VALUES (?,?,?,?,?,?,1)",
                 (login_id, hash_password(pw), _now(), "viewer", name, title or None))
    record_audit(conn, actor, "user_create", login_id, "view-only account%s" % (" (%s)" % title if title else ""))
    return pw


def parse_bulk(text):
    """One person per line: `login, Full name, RM|DC` (comma, tab or | between the parts). -> [(line_no, login, name, title)]."""
    out = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        parts = [p.strip() for p in re.split(r"[,\t|]", line)]
        out.append((n, parts[0] if parts else "", parts[1] if len(parts) > 1 else "", parts[2] if len(parts) > 2 else ""))
    return out


def create_many(conn, actor, text):
    rows = parse_bulk(text)
    if len(rows) > MAX_BULK:
        raise UserError("Add at most %d people at a time." % MAX_BULK)
    if not rows:
        raise UserError("Type at least one line: login, Full name, RM or DC.")
    created, skipped = [], []
    for n, login, name, title in rows:
        try:
            pw = create_viewer(conn, actor, login, name, title)
            created.append({"login": login.strip().lower(), "name": name, "title": title.strip().upper(), "password": pw})
        except UserError as err:
            skipped.append({"line": n, "text": login[:40], "reason": str(err)})
    return {"created": created, "skipped": skipped}


# ----------------------------------------------------------------------------------------------------------- managing
def _viewer(conn, login_id):
    u = get(conn, login_id)
    if not u:
        raise UserError("That account no longer exists.")
    if u["role"] != "viewer":
        raise UserError("Administrator accounts are not managed here. Only the administrator can change their own password.")
    return u


def reset_viewer(conn, actor, login_id):
    u = _viewer(conn, login_id)
    pw = temp_password()
    conn.execute("UPDATE admin_users SET password=?, must_change_password=1, password_changed_at=? WHERE id=?", (hash_password(pw), _now(), u["id"]))
    record_audit(conn, actor, "user_password_reset", u["login_id"])
    return pw


def set_active(conn, actor, login_id, active):
    u = _viewer(conn, login_id)
    conn.execute("UPDATE admin_users SET disabled=? WHERE id=?", (0 if active else 1, u["id"]))
    record_audit(conn, actor, "user_enable" if active else "user_disable", u["login_id"])


def delete_viewer(conn, actor, login_id):
    u = _viewer(conn, login_id)
    conn.execute("DELETE FROM admin_users WHERE id=?", (u["id"],))
    record_audit(conn, actor, "user_delete", u["login_id"])


def change_own_password(conn, login_id, current, new, confirm):
    u = get(conn, login_id)
    if not u or not verify_password(current or "", u["password"]):
        raise UserError("The current password is not correct.")
    if new != confirm:
        raise UserError("The two new passwords do not match.")
    if verify_password(new or "", u["password"]):
        raise UserError("The new password must be different from the current one.")
    check_new_password(new, u["login_id"], u.get("full_name") or "")
    conn.execute("UPDATE admin_users SET password=?, must_change_password=0, password_changed_at=? WHERE id=?", (hash_password(new), _now(), u["id"]))
    record_audit(conn, u["login_id"], "password_changed", u["login_id"])
