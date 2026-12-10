"""Admin-editable thresholds for fleet-wide detection. Defaults live here; an administrator's value (detection_settings
table) overrides them. Every value is validated, so a bad edit can never break a heartbeat."""
from datetime import datetime, timezone

from events import record_audit

# key: (default, minimum, maximum, label, help)
SETTINGS = {
    "outage_window_minutes": (15, 3, 120, "Outage time window (minutes)",
                              "Scanners must go from READY to NOT READY within this many minutes of each other."),
    "outage_min_scanners": (5, 2, 1000, "Minimum scanners affected",
                            "Never call it an outage below this many scanners, whatever the percentage."),
    "outage_min_percent": (20, 1, 100, "Minimum share of monitored scanners (%)",
                           "Share of the online, READY-capable Morpho scanners that went NOT READY in the window."),
    "outage_online_minutes": (15, 5, 120, "Agent counts as online for (minutes)",
                              "A CSP whose agent has not reported for longer is treated as a connectivity problem, not counted."),
    "confirm_readings": (3, 1, 12, "Checks in a row before a problem is shown",
                         "A finding must appear on this many consecutive agent checks (one every 5 minutes) before it becomes an issue. "
                         "Findings based on repeated evidence already (crashes, rapid disconnects, outage) are shown at once."),
    "clear_readings": (2, 1, 12, "Clean checks in a row before a problem closes",
                       "An open issue closes only after it has been absent on this many consecutive checks. A check where Windows "
                       "could not be read does not count."),
    "escalate_minutes": (120, 10, 1440, "Minutes before a technical warning becomes an action",
                         "A stopped service, an offline printer or a not-connected device stays at medium (monitor) until it has "
                         "lasted this long."),
}
TEXT_SETTINGS = {
    # The emulation the passbook printer's Windows driver must use. Empty = do not check.
    "passbook_emulation": ("PR2", "Required passbook printer emulation",
                           "Text that must appear in the passbook printer's Windows driver name (e.g. PR2). Leave empty to switch the check off."),
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stored(conn):
    try:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM detection_settings").fetchall()}
    except Exception:                     # table missing on a DB that has not run setup() yet
        return {}


def get_all(conn):
    stored = _stored(conn)
    out = {}
    for key, (default, lo, hi, _label, _help) in SETTINGS.items():
        try:
            v = int(stored.get(key, default))
        except (TypeError, ValueError):
            v = default
        out[key] = max(lo, min(hi, v))
    for key, (default, _label, _help) in TEXT_SETTINGS.items():
        out[key] = " ".join(str(stored.get(key, default)).split())[:20]
    return out


class SettingsError(ValueError):
    """Safe to show to the administrator."""


def set_values(conn, values, actor):
    changes = []
    current = get_all(conn)
    for key, (_default, lo, hi, label, _help) in SETTINGS.items():
        if key not in values:
            continue
        try:
            v = int(str(values[key]).strip())
        except ValueError:
            raise SettingsError(f"{label}: enter a whole number.")
        if not lo <= v <= hi:
            raise SettingsError(f"{label}: must be between {lo} and {hi}.")
        if v != current[key]:
            changes.append((key, str(v)))
    for key, (_default, label, _help) in TEXT_SETTINGS.items():
        if key not in values:
            continue
        v = " ".join(str(values[key]).split())[:20]
        if v and not all(c.isalnum() or c in " -/." for c in v):
            raise SettingsError(f"{label}: letters, numbers, space, - / . only.")
        if v != current[key]:
            changes.append((key, v))
    for key, v in changes:
        conn.execute("INSERT INTO detection_settings (key, value, updated_by, updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, "
                     "updated_at=excluded.updated_at", (key, v, actor, _now()))
        record_audit(conn, actor, "detection_setting_set", "", f"{key} = {v} (was {current[key]})")
    return len(changes)
