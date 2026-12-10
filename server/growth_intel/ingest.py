"""Growth intelligence, step 1: turn the Calling Sheet grid into validated, dated snapshots.

Pure and deterministic: no AI, no network. The input is a plain grid (list of rows) so the same code serves a Google Sheets API read,
an administrator upload or a reference file. Columns are found by HEADER TEXT (never by position), and the merged group label above a
header is used to tell apart the many bare "Jul'26" headers (commission, income bracket, growth, ...). A layout this code cannot read
with certainty raises LayoutError instead of guessing, so a changed sheet fails loudly and the last good snapshot stays in use.

What is stored: the CSP code, a few hierarchy and status fields, and five monthly metrics. NOT stored: names, phone numbers, emails.
"""
import calendar
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone

STALE_AFTER_DAYS = 35
CSP_CODE = re.compile(r"^\d[A-Z]\d{6}$")
MAX_WARNINGS = 40

_FULL = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_ABBR = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTH_LABEL = r"([A-Za-z]+'\d\d)"

# metric -> header pattern (whole header, case-insensitive) with the month label as group 1
FAMILIES = {
    "total_txn": rf"Total Transaction Count {_MONTH_LABEL}",
    "matm_txn": rf"mATM Transaction Count {_MONTH_LABEL}",
    "passbook_prints": rf"MTD Passbook printing count {_MONTH_LABEL}",
    "login_days": rf"Total Login Day \({_MONTH_LABEL}\)",
}
COMMISSION_GROUP = re.compile(r"CSP Commission", re.I)
BARE_MONTH = re.compile(rf"{_MONTH_LABEL}$")

PROFILE_FIELDS = {          # field -> accepted header patterns
    "csp_code": [r"CSP ID", r"CSP Code"],
    "category": [r"CSP Category"],
    "rm": [r"Relationship Manager"],
    "lho": [r"Circle \(LHO\)"],
    "state": [r"State"],
    "district": [r"District"],
    "terminal_status": [r"Terminal Status"],
    "matm_status": [r"mATM Status \(Yes/No\)"],
    "printer_status": [r"Passbook Printer Status"],
    "gps_status": [r"GPS Dongle Status"],
    "total_accounts": [r"Total Accounts"],
    "last_login": [r"Last login date"],
}


class LayoutError(ValueError):
    """The sheet's layout cannot be read with certainty."""


def _norm(v):
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def month_key(label):
    """"July'26" or "Jul'26" -> "2026-07". None when it is not a month label."""
    m = re.fullmatch(r"([A-Za-z]+)'(\d\d)", _norm(label))
    if not m:
        return None
    n = _FULL.get(m.group(1).lower()) or _ABBR.get(m.group(1).lower())
    return f"20{m.group(2)}-{n:02d}" if n else None


def parse_number(v):
    """Number or None. Accepts rupee signs and Indian digit grouping ("Rs 1,00,390.77"). Blank or unreadable -> None (never 0)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    s = _norm(v).replace("₹", "").replace(",", "").replace(" ", "")
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def _text(v):
    s = _norm(v)
    return s or None


def _date(v):
    s = _norm(v)[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def _yes_no(v):
    s = _norm(v).lower()
    return "Yes" if s == "yes" else "No" if s == "no" else None


def grid_hash(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


class ParsedSheet:
    def __init__(self):
        self.profiles, self.metrics, self.warnings = [], [], []
        self.layout, self.data_as_of, self.partial_months = {}, None, []
        self.rows_total = self.rows_ok = self.rows_skipped = 0

    def warn(self, text):
        if len(self.warnings) < MAX_WARNINGS:
            self.warnings.append(text)


def _locate(headers, patterns, field, required):
    hits = [i for i, h in enumerate(headers) if any(re.fullmatch(p, _norm(h), re.I) for p in patterns)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        if required:
            raise LayoutError(f"The required column '{patterns[0]}' was not found.")
        return None
    if required:
        raise LayoutError(f"The column '{patterns[0]}' appears {len(hits)} times, so it cannot be read with certainty.")
    return None


def _group_of(group_row, col):
    label = None
    for j in range(min(col + 1, len(group_row))):
        if _norm(group_row[j]):
            label = _norm(group_row[j])
    return label


def _metric_columns(headers, group_row):
    """{(metric, 'YYYY-MM'): column}. Raises LayoutError when two columns claim the same metric and month."""
    cols = {}

    def add(metric, month, j, label):
        if (metric, month) in cols:
            raise LayoutError(f"Two columns ('{label}') both claim {metric} for {month}; the layout is ambiguous.")
        cols[(metric, month)] = j

    for j, h in enumerate(headers):
        text = _norm(h)
        for metric, pat in FAMILIES.items():
            m = re.fullmatch(pat, text, re.I)
            if m and month_key(m.group(1)):
                add(metric, month_key(m.group(1)), j, text)
        if BARE_MONTH.fullmatch(text) and month_key(text) and COMMISSION_GROUP.search(_group_of(group_row, j) or ""):
            add("commission", month_key(text), j, text)
    return cols


def parse_grid(rows):
    """rows: list of lists. -> ParsedSheet. Raises LayoutError for an unreadable layout."""
    h = next((i for i, r in enumerate(rows[:6]) if any(_norm(c).lower() in ("csp id", "csp code") for c in r)), None)
    if h is None:
        raise LayoutError("No header row with 'CSP ID' or 'CSP Code' was found in the first rows.")
    headers = list(rows[h])
    group_row = list(rows[h - 1]) if h >= 1 else []
    p = ParsedSheet()

    fields = {f: _locate(headers, pats, f, required=(f == "csp_code")) for f, pats in PROFILE_FIELDS.items()}
    for f, j in fields.items():
        if j is None:
            p.warn(f"Optional column for '{f}' was not found or is ambiguous; it is left empty.")
    metric_cols = _metric_columns(headers, group_row)
    if not metric_cols:
        raise LayoutError("No monthly metric columns (transactions, passbook, login days, commission) were found.")
    p.layout = {f"{m}:{mo}": _norm(headers[j]) for (m, mo), j in sorted(metric_cols.items())}

    def cell(r, j):
        return r[j] if j is not None and j < len(r) else None

    data = rows[h + 1:]
    codes = {}
    for r in data:
        c = _norm(cell(r, fields["csp_code"]))
        if c:
            codes[c] = codes.get(c, 0) + 1
    duplicated = sorted(c for c, n in codes.items() if n > 1)
    if duplicated:
        p.warn(f"Duplicate CSP codes were skipped entirely: {', '.join(duplicated[:20])}.")

    unreadable = {}
    for r in data:
        if not any(_norm(c) for c in r):
            continue
        p.rows_total += 1
        code = _norm(cell(r, fields["csp_code"]))
        if not code:
            p.rows_skipped += 1
            p.warn("A row with no CSP code was skipped.")
            continue
        if not CSP_CODE.match(code):
            p.rows_skipped += 1
            p.warn(f"A row was skipped because '{code[:20]}' is not a CSP code.")
            continue
        if code in duplicated:
            p.rows_skipped += 1
            continue
        accounts = parse_number(cell(r, fields["total_accounts"]))
        profile = {"csp_code": code, "category": _text(cell(r, fields["category"])), "rm": _text(cell(r, fields["rm"])),
                   "lho": _text(cell(r, fields["lho"])), "state": _text(cell(r, fields["state"])), "district": _text(cell(r, fields["district"])),
                   "terminal_status": _text(cell(r, fields["terminal_status"])), "matm_status": _yes_no(cell(r, fields["matm_status"])),
                   "printer_status": _yes_no(cell(r, fields["printer_status"])), "gps_status": _yes_no(cell(r, fields["gps_status"])),
                   "total_accounts": int(accounts) if accounts is not None else None, "last_login": _date(cell(r, fields["last_login"]))}
        p.profiles.append(profile)
        p.rows_ok += 1
        if profile["last_login"] and (p.data_as_of is None or profile["last_login"] > p.data_as_of):
            p.data_as_of = profile["last_login"]
        for (metric, month), j in metric_cols.items():
            raw = cell(r, j)
            val = parse_number(raw)
            if val is None:
                if _norm(raw):
                    unreadable[(metric, month)] = unreadable.get((metric, month), 0) + 1
                continue
            p.metrics.append((code, month, metric, val))
    for (metric, month), n in sorted(unreadable.items()):
        p.warn(f"{n} value(s) in {metric} for {month} could not be read as numbers and were left empty.")

    if p.data_as_of:
        d = date.fromisoformat(p.data_as_of)
        if d.day < calendar.monthrange(d.year, d.month)[1]:
            p.partial_months = [f"{d.year}-{d.month:02d}"]
    return p


# ------------------------------------------------------------------------------------------------ storage
def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def latest_snapshot(conn):
    return conn.execute("SELECT * FROM gi_snapshots WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()


def store(conn, parsed, sha, source, source_ref=None, actor=None, now=None):
    """Save one snapshot. Identical content to the latest good snapshot is recorded as 'unchanged' and adds no data rows.
    -> (snapshot_id, status). The caller commits."""
    now = now or _now()
    last = latest_snapshot(conn)
    status = "unchanged" if last and last["content_sha256"] == sha else "ok"
    cur = conn.execute(
        """INSERT INTO gi_snapshots (created_at, source, source_ref, created_by, status, content_sha256, data_as_of, partial_months,
               rows_total, rows_ok, rows_skipped, layout_json, warnings_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (now, source, source_ref, actor, status, sha, parsed.data_as_of, json.dumps(parsed.partial_months), parsed.rows_total,
         parsed.rows_ok, parsed.rows_skipped, json.dumps(parsed.layout), json.dumps(parsed.warnings)))
    sid = cur.lastrowid
    if status == "ok":
        conn.executemany(
            """INSERT INTO gi_csp_profile (snapshot_id, csp_code, category, rm, lho, state, district, terminal_status, matm_status,
                   printer_status, gps_status, total_accounts, last_login) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(sid, q["csp_code"], q["category"], q["rm"], q["lho"], q["state"], q["district"], q["terminal_status"], q["matm_status"],
              q["printer_status"], q["gps_status"], q["total_accounts"], q["last_login"]) for q in parsed.profiles])
        conn.executemany("INSERT INTO gi_csp_monthly (snapshot_id, csp_code, month, metric, value) VALUES (?,?,?,?,?)",
                         [(sid, c, mo, me, v) for c, mo, me, v in parsed.metrics])
    return sid, status


def record_failure(conn, source, error, source_ref=None, actor=None, now=None):
    """A failed sync is kept visible. The previous good snapshot stays in use."""
    cur = conn.execute("INSERT INTO gi_snapshots (created_at, source, source_ref, created_by, status, error) VALUES (?,?,?,?,'failed',?)",
                       (now or _now(), source, source_ref, actor, str(error)[:500]))
    return cur.lastrowid


def import_grid(conn, rows, source, source_ref=None, actor=None, now=None):
    """Parse and store, or record the failure. -> {"status": ok|unchanged|failed, "snapshot_id", "error"?, "warnings"?}. The caller commits."""
    try:
        parsed = parse_grid(rows)
    except LayoutError as err:
        return {"status": "failed", "snapshot_id": record_failure(conn, source, err, source_ref, actor, now), "error": str(err)}
    sid, status = store(conn, parsed, grid_hash(rows), source, source_ref, actor, now)
    return {"status": status, "snapshot_id": sid, "rows_ok": parsed.rows_ok, "rows_skipped": parsed.rows_skipped,
            "warnings": parsed.warnings, "data_as_of": parsed.data_as_of, "partial_months": parsed.partial_months}


def freshness(conn, today=None):
    """How old the data is. The sheet is NOT assumed to be current: stale data is reported as stale."""
    snap = latest_snapshot(conn)
    if not snap:
        return {"has_data": False, "stale": True, "message": "No Calling Sheet data has been imported yet."}
    today = today or date.today()
    last_sync = datetime.fromisoformat(snap["created_at"]).date()
    out = {"has_data": True, "snapshot_id": snap["id"], "data_as_of": snap["data_as_of"], "last_sync": snap["created_at"],
           "partial_months": json.loads(snap["partial_months"] or "[]")}
    if not snap["data_as_of"]:
        out.update(stale=True, message="The data has no recognisable 'last login' date, so its age is unknown.")
        return out
    age = (today - date.fromisoformat(snap["data_as_of"])).days
    out.update(age_days=age, stale=age > STALE_AFTER_DAYS,
               message=(f"The newest activity in the data is {age} days old." + (" Treat it as out of date." if age > STALE_AFTER_DAYS else "")))
    out["last_sync_age_days"] = (today - last_sync).days
    return out
