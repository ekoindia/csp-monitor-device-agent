"""Link a SUB CODE to its main CSP, and tell an L0 scanner from an L1 scanner.

Some CSPs run a second PC (for example the one with the L0 scanner) enrolled under its own sub code. The platform keeps one
row per code, so that PC is a separate entry on the dashboard. This module lets an administrator say "this code is the second PC
of that main CSP", and both pages then show the other one. Nothing here changes how any agent reports or how any device is judged.

Scanner type: the Morpho / IDEMIA RD service names itself in its answer to the agent. L1 = "IDEMIA_L1_RDSERVICE",
L0 = "Morpho_RD_Service" / "MORPHO_RD_SERVICE" (the names the vendor's own test page looks for). The agent already puts the
service's name into the scanner's status text, so the type is read from that text; older agents need no update.
"""
import re
from datetime import datetime, timezone

from device_state import ONLINE
from events import record_audit

CODE_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")


class LinkError(ValueError):
    """A reason the link was refused, safe to show."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scanner_kind(status_text):
    """'L1' | 'L0' | None, from the scanner's status text."""
    t = str(status_text or "").lower()
    if "idemia_l1_rdservice" in t or "idemia l1 rd" in t:
        return "L1"
    if "morpho_rd_service" in t:
        return "L0"
    return None


def parent_of(conn, csp_id):
    r = conn.execute("SELECT parent_csp_id FROM csp_links WHERE child_csp_id=?", (csp_id,)).fetchone()
    return r["parent_csp_id"] if r else None


def children_of(conn, csp_id):
    return [r["child_csp_id"] for r in conn.execute(
        "SELECT child_csp_id FROM csp_links WHERE parent_csp_id=? ORDER BY child_csp_id", (csp_id,)).fetchall()]


def set_link(conn, child, parent, actor):
    child, parent = str(child or "").strip(), str(parent or "").strip()
    if not CODE_RE.match(child) or not CODE_RE.match(parent):
        raise LinkError("Enter the main CSP's code (letters and numbers only).")
    if child.lower() == parent.lower():
        raise LinkError("A code cannot be linked to itself.")
    if not conn.execute("SELECT 1 FROM csps WHERE csp_id=?", (parent,)).fetchone():
        raise LinkError("The main CSP code %s has not reported to the dashboard yet." % parent)
    if parent_of(conn, parent):
        raise LinkError("%s is itself a sub code. Link to the main CSP instead." % parent)
    if children_of(conn, child):
        raise LinkError("%s already has sub codes linked to it, so it cannot become one." % child)
    old = parent_of(conn, child)
    conn.execute("INSERT INTO csp_links (child_csp_id, parent_csp_id, created_by, created_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(child_csp_id) DO UPDATE SET parent_csp_id=excluded.parent_csp_id, created_by=excluded.created_by, "
                 "created_at=excluded.created_at", (child, parent, actor, _now()))
    record_audit(conn, actor, "csp_link_set", child, "sub code of %s%s" % (parent, "" if not old or old == parent else " (was %s)" % old))


def remove_link(conn, child, actor):
    if conn.execute("DELETE FROM csp_links WHERE child_csp_id=?", (child,)).rowcount:
        record_audit(conn, actor, "csp_link_removed", child, "no longer linked to a main CSP")


def info(conn, csp_id, derive_state):
    """What the CSP page shows: its main CSP (if it is a sub code) and its sub codes (if it is a main CSP). `derive_state` turns
    last_seen into 'online' / 'offline' etc. (the same rule the fleet page uses)."""
    def row(code):
        r = conn.execute("SELECT c.csp_id, c.name, c.last_seen, c.biometric_configured, c.biometric_ok, c.biometric_status, "
                         "k.name AS label FROM csps c LEFT JOIN api_keys k ON k.csp_id=c.csp_id WHERE c.csp_id=?", (code,)).fetchone()
        if not r:
            return {"csp_id": code, "name": "", "online": False, "kind": None, "scanner_ok": None, "known": False}
        return {"csp_id": code, "name": (r["label"] or r["name"] or "").strip(), "known": True,
                "online": derive_state(r["last_seen"]) == ONLINE, "kind": scanner_kind(r["biometric_status"]),
                "scanner_ok": bool(r["biometric_ok"]) if r["biometric_configured"] else None}
    parent = parent_of(conn, csp_id)
    return {"parent": row(parent) if parent else None, "children": [row(c) for c in children_of(conn, csp_id)]}
