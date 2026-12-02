"""Read the passbook printing program's OWN log (TCSPassbookPrint.log).

Why this exists: on a CSP PC the banking application prints a passbook through the printer maker's library (the PLQ OCX / DLL)
straight to the printer's USB port. Windows' print queue is never involved, so Windows can say "printer fine" while every passbook
print fails. The library writes one line per step to C:\\TCSPASSBOOKDATA\\TCSPassbookPrint.log, including the exact failure
("Port Open ... Failed", "PRT_ERR_PAPERJAM", "Paper is not present", "Print Failed" ...). That is the evidence a complaint is about.

Read-only. Only the time and the KIND of each event are kept: never the barcode, account or any customer text on a log line.
The file is read from its tail (at most ~1 MB), so a log that has grown for years costs nothing.

An event is {"t": aware datetime, "kind": one of KINDS, "code": int or None}.
"""
import os
import re
from datetime import datetime, timedelta

LOG_NAME = "TCSPassbookPrint.log"
DIR_NAMES = ("TCSPASSBOOKDATA", "TCS_PASSBOOK")
MAX_BYTES = 1_000_000
LOOKBACK_HOURS = 24
KINDS = ("ok", "port", "jam", "status", "print_failed", "paper", "barcode")
FAILURES = ("port", "jam", "status", "print_failed")

_LINE = re.compile(r"^\[(\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2})\]\s*(?:\[v[\d.]+\])?\s*(\w+)\s*->\s*(.*)$")
_CODE = re.compile(r":\s*\[(-?\d+)\]")


def candidate_paths():
    """Where the log can live: the data folder on the system drive, then the other fixed drives."""
    drives = []
    sysdrive = os.environ.get("SystemDrive", "C:")
    for d in [sysdrive] + [chr(c) + ":" for c in range(ord("C"), ord("H"))]:
        if d.upper() not in [x.upper() for x in drives]:
            drives.append(d)
    return [os.path.join(d + os.sep, folder, LOG_NAME) for d in drives for folder in DIR_NAMES]


def classify(body):
    """(kind, code) for the text after '->' on one log line, or (None, None) when the line says nothing that matters."""
    b = body.lower()
    m = _CODE.search(body)
    code = int(m.group(1)) if m else None
    if "paperjam" in b or "paper jam" in b:
        return "jam", code
    if "exiting - success" in b:
        return "ok", code
    if "port open" in b and "failed" in b:
        return "port", code
    if "open failed" in b or "load failed" in b:
        return "port", code
    if "status check" in b and "failed" in b:
        return ("jam" if code == 33 else "status"), code        # 33 is the printer library's paper-jam code
    if "print failed" in b:
        return "print_failed", code
    if "paper is not present" in b or "paper not found" in b:
        return "paper", code
    if "barcode_not_detected" in b or "barcode_mismatch" in b:
        return "barcode", code
    return None, None


def parse(text, now=None, hours=LOOKBACK_HOURS):
    """Events from log text, last `hours` hours only. The log's clock is the PC's local time."""
    now = now or datetime.now().astimezone()
    floor, ceil = now - timedelta(hours=hours), now + timedelta(minutes=5)
    events = []
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        try:
            t = datetime.strptime(m.group(1), "%d-%m-%Y %H:%M:%S").astimezone()      # naive local time -> aware
        except ValueError:
            continue
        if not floor <= t <= ceil:
            continue
        kind, code = classify(m.group(3))
        if kind:
            events.append({"t": t, "kind": kind, "code": code})
    events.sort(key=lambda e: e["t"])
    return events


def find_log():
    for p in candidate_paths():
        try:
            if os.path.isfile(p):
                return p
        except OSError:
            continue
    return None


def collect(now=None):
    """None = the log exists but could not be read. Otherwise {"found": bool, "path": str, "events": [...], "modified": aware datetime}."""
    path = find_log()
    if not path:
        return {"found": False, "path": "", "events": [], "modified": None}
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > MAX_BYTES:
                fh.seek(size - MAX_BYTES)
                fh.readline()                                   # drop the partial first line
            text = fh.read().decode("latin-1", "replace")
        modified = datetime.fromtimestamp(os.path.getmtime(path)).astimezone()
    except OSError:
        return None
    return {"found": True, "path": path, "events": parse(text, now), "modified": modified}
