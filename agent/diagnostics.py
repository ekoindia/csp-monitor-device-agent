"""Root-cause diagnosis for the four CSP devices.

The older checks answered "is it plugged in and does Windows list it?". This
module answers the questions an operator actually needs answered when a
revenue service stops:

    WHAT is wrong?  WHY (root cause, how sure)?  WHICH workflow does it hit?
    HOW severe?  WHAT should be done, step by step?  Did the fix WORK?

Rules that keep it honest (each one exists because a real field CSP was shown a
false alarm by an earlier version):
  * Everything is built from evidence read from Windows or a vendor endpoint:
    Device Manager error codes + descriptions, driver version/signature, service
    state and start mode, recent service/driver error events, printer error
    state, the vendor RD service's own answer, the agent's own observation
    history. Nothing is simulated.
  * Every finding carries a CONFIDENCE: "confirmed" (Windows/the device itself
    says so), "likely" (the evidence points there), "possible" (a lead only).
    Only confirmed/likely findings can make a device look faulty. A status the
    agent cannot prove (RD "NOTREADY", a silent GPS port) is a NOTE, never a fault.
  * Severity comes from confidence x whether the workflow needs the device x
    whether a workaround exists - never from the device type alone - and a
    device is only CRITICAL on its own when operations has confirmed the impact.
  * Hardware failure is only suspected on repeated evidence (Windows reporting
    the device itself stopped, or repeated disconnects). Replacement is advised
    only after cable/port/software causes were ruled out - never for one miss.
  * Revenue is never estimated: no transaction data is connected to the agent.
  * Potentially disruptive fixes (starting a service) are never automatic: they
    run only when the operator clicks, once, and the result is verified.

Never raises: a broken scan degrades to "could not be checked", not a crash.
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import deep_checks
import device_health as dh
import impact_map
import usb_watch
import outcomes
import passbook_log

DEVICES = ("printer", "microatm", "biometric", "gps")
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
STATE_PRIORITY = ["SERVICE_UNAVAILABLE", "DRIVER_ISSUE", "SOFTWARE_ISSUE", "SUSPECTED_HARDWARE",
                  "DEGRADED", "DIAGNOSIS_REQUIRED", "NOT_CONNECTED"]
FLAP_THRESHOLD = 3            # disconnect/reconnect cycles within FLAP_HOURS
FLAP_HOURS = 24
STABLE_HOURS = 3              # connected this long without a break: earlier disconnects stop counting (a fix worked)
CRASH_THRESHOLD = 2           # service-crash events within 24 h
FIX_COOLDOWN_HOURS = 6        # never retry a failed fix sooner (no restart loops)
TESTPRINT_FAILS_FOR_HARDWARE = 3

# ---------------------------------------------------------------------------
# Windows Device Manager error codes (CM_PROB_*): code -> (state, confidence,
# blocks_device, plain-language cause). Source: Microsoft's documented codes.
# ---------------------------------------------------------------------------
CM_CODES = {
    1: ("DRIVER_ISSUE", "confirmed", True, "Windows reports the device is not configured correctly (driver set-up is incomplete)."),
    3: ("DRIVER_ISSUE", "likely", True, "The driver may be corrupted, or the PC is low on memory."),
    10: ("DRIVER_ISSUE", "likely", True, "Windows cannot start the device - usually a faulty or incompatible driver; the device itself is a less likely cause."),
    12: ("DRIVER_ISSUE", "likely", True, "Windows cannot find enough free resources for the device (a conflict with another device)."),
    14: ("DEGRADED", "confirmed", False, "The device will not work properly until the PC is restarted."),
    18: ("DRIVER_ISSUE", "confirmed", True, "The device's drivers need to be reinstalled."),
    19: ("DRIVER_ISSUE", "confirmed", True, "Windows has a damaged configuration record (registry) for this device."),
    22: ("SOFTWARE_ISSUE", "confirmed", True, "The device has been DISABLED in Windows (a configuration setting, not a fault)."),
    24: ("DRIVER_ISSUE", "likely", True, "Windows says the device is not working properly or does not have all its drivers installed."),
    28: ("DRIVER_ISSUE", "confirmed", True, "No driver is installed for this device."),
    31: ("DRIVER_ISSUE", "confirmed", True, "Windows cannot load the driver this device needs."),
    32: ("SOFTWARE_ISSUE", "confirmed", True, "The device's driver service is disabled in Windows."),
    37: ("DRIVER_ISSUE", "confirmed", True, "The device's driver failed while starting."),
    39: ("DRIVER_ISSUE", "confirmed", True, "The device's driver is corrupted or missing."),
    40: ("DRIVER_ISSUE", "confirmed", True, "The driver's registry information is missing or damaged."),
    41: ("SUSPECTED_HARDWARE", "likely", True, "Windows loaded the driver but cannot find the device itself - the device or its connection may be faulty."),
    43: ("SUSPECTED_HARDWARE", "likely", True, "Windows stopped the device because the DEVICE REPORTED A PROBLEM to it (a hardware, firmware or USB power fault is the usual cause)."),
    44: ("SOFTWARE_ISSUE", "confirmed", True, "An application or service shut this device down."),
    45: ("NOT_CONNECTED", "confirmed", True, "Windows knows the device but it is not currently connected."),
    47: ("NOT_CONNECTED", "confirmed", True, "The device was prepared for safe removal."),
    48: ("DRIVER_ISSUE", "confirmed", True, "The driver was blocked because of a known compatibility problem."),
    52: ("DRIVER_ISSUE", "confirmed", True, "Windows cannot verify the digital signature of the driver (it will not load it)."),
}

# Printer: Win32_Printer.DetectedErrorState
PRINTER_ERRORS = {
    3: ("DEGRADED", False, "paper is running low", ["Refill paper soon."]),
    4: ("DEGRADED", True, "the printer reports it is OUT OF PAPER", ["Load paper (or the passbook feeder) and press the printer's feed/online button."]),
    7: ("DEGRADED", True, "the printer reports its door or cover is OPEN", ["Close the printer's door/cover completely."]),
    8: ("DEGRADED", True, "the printer reports a PAPER JAM", ["Switch the printer off, remove the jammed paper carefully, switch on again.",
                                                              "If jams keep returning with clean, correct paper, the paper path may need servicing."]),
    9: ("DEGRADED", True, "the printer reports it is OFFLINE", ["Check the printer is switched on and its cable is firmly connected.",
                                                              "Press the printer's online button; clear any error light."]),
    10: ("DEGRADED", True, "the printer reports it needs SERVICE", ["Switch it off and on. If the error light returns, contact the printer vendor for service."]),
    5: ("DEGRADED", False, "ribbon/toner is running low", ["Replace the ribbon/toner soon."]),
    6: ("DEGRADED", True, "the printer reports NO RIBBON/TONER", ["Replace the ribbon/toner."]),
    11: ("DEGRADED", False, "the output tray is full", ["Empty the output tray."]),
}

SERVICE_ERROR_EVENTS = {7000, 7001, 7009, 7011, 7023, 7024, 7031, 7034}
CRASH_EVENTS = {7031, 7034}

# Windows services that match a vendor keyword but are NOT the vendor's
# software (Windows' own biometric service for Windows Hello, etc.).
_SYSTEM_PATH = re.compile(r"\\windows\\system32\\|\\windows\\syswow64\\|\\windows defender\\|svchost\.exe", re.I)
SERVICE_KEYWORDS = {
    "biometric": ("rdservice", "rd service", "rd_service", "mantra", "morpho", "idemia", "secugen",
                  "startek", "evolute", "tatvik", "aratek", "bioenable", "precision biometric", "fingerprint"),
    "microatm": ("ingenico", "ezetap", "mswipe", "verifone", "morefun", "telium", "minipos", "micro atm", "microatm", "pax ",
                 "periservice", "peri service", "peri_service", "pinpadservice", "pinpad service"),
    "gps": ("gps", "gnss", "u-blox", "ublox"),
    # Epson services only when the passbook printer itself is an Epson (see _device_rules); PeriService on any printer.
    "printer": ("epson", "periservice", "peri service", "peri_service", "pinpadservice", "pinpad service"),
}
LABEL = {"printer": "passbook printer", "microatm": "micro-ATM",
         "biometric": "fingerprint scanner", "gps": "GPS dongle"}

NOT_CHECKED = {
    "biometric": ["A live fingerprint capture (never done: the agent never collects biometric data)",
                  "The banking application's own connection to the scanner (needs the application's logs or an API)"],
    "microatm": ["A transaction-level self-test of the micro-ATM (needs the vendor's SDK or diagnostic tool; "
                 "a live financial transaction is never used as a test)",
                 "Device error codes and logs held by the vendor's software (vendor-specific, not exposed to the agent)"],
    "printer": ["Print quality or alignment on the passbook (only a once-a-day test page is sent)",
                "The printer's own emulation (PR2) setting inside the printer: Windows does not expose it, so only the "
                "Windows driver is checked (querying the printer directly could disturb a live passbook print)",
                "How good the printed barcode looks on the passbook (the agent only counts 'barcode not read' lines in the "
                "printing program's own log, TCSPassbookPrint.log, when that file exists on this PC)"],
    "gps": ["Location accuracy / satellite fix quality as used by the CSP application",
            "How the CSP application uses the GPS dongle (not known to the agent)"],
}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse_time(value):
    """ISO string, or PowerShell's /Date(ms)/ form -> aware datetime, else None."""
    if not value:
        return None
    try:
        s = str(value)
        m = re.search(r"/Date\((-?\d+)", s)
        if m:
            return datetime.fromtimestamp(int(m.group(1)) / 1000.0, tz=timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _clip(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _ago(dt, now):
    if not dt:
        return "never"
    secs = max(0, int((now - dt).total_seconds()))
    if secs < 3600:
        return f"{max(1, secs // 60)} min ago"
    if secs < 172800:
        return f"{secs // 3600} h ago"
    return f"{secs // 86400} days ago"


# ---------------------------------------------------------------------------
# the agent's own observation history (flapping, last healthy, actions, ...)
# ---------------------------------------------------------------------------
class History:
    def __init__(self, path=None):
        self.path = path or os.environ.get("CSP_AGENT_HISTORY_PATH") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "diagnostic_history.json")
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {"devices": {}}

    def _save(self, data):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except Exception:
            pass

    @staticmethod
    def _dev(data, dev):
        d = data.setdefault("devices", {}).setdefault(dev, {})
        for k, v in (("transitions", []), ("test_prints", []), ("actions", []), ("open_codes", []), ("recovered", [])):
            d.setdefault(k, v)
        return d

    @staticmethod
    def _prune(items, now, days=30, key="t"):
        cutoff = now - timedelta(days=days)
        return [i for i in items if (_parse_time(i.get(key)) or now) >= cutoff][-200:]

    def observe(self, dev, present, now=None):
        """Record whether the device is currently present; log only CHANGES."""
        now = now or _now()
        with self._lock:
            data = self._load()
            d = self._dev(data, dev)
            was = d.get("was_present")
            if present:
                d["last_present"] = _iso(now)
            if was is not None and bool(was) != bool(present):
                d["transitions"].append({"t": _iso(now), "present": bool(present)})
            d["was_present"] = bool(present)
            d["transitions"] = self._prune(d["transitions"], now)
            self._save(data)

    def flaps(self, dev, now=None, hours=FLAP_HOURS):
        """How many times the device DISAPPEARED (after having been present) recently."""
        now = now or _now()
        with self._lock:
            d = self._dev(self._load(), dev)
        last = d["transitions"][-1] if d["transitions"] else None
        if last and last.get("present") and d.get("was_present"):
            since = _parse_time(last.get("t"))
            if since and now - since >= timedelta(hours=STABLE_HOURS):
                return 0          # connected without a break for hours: older drops no longer describe the device
        cutoff = now - timedelta(hours=hours)
        return sum(1 for t in d["transitions"]
                   if not t.get("present") and (_parse_time(t.get("t")) or now) >= cutoff)

    def last_present(self, dev):
        with self._lock:
            return _parse_time(self._dev(self._load(), dev).get("last_present"))

    def last_healthy(self, dev):
        with self._lock:
            return _parse_time(self._dev(self._load(), dev).get("last_healthy"))

    def mark_healthy(self, dev, now=None):
        with self._lock:
            data = self._load()
            self._dev(data, dev)["last_healthy"] = _iso(now or _now())
            self._save(data)

    def record_test_print(self, ok, now=None):
        now = now or _now()
        with self._lock:
            data = self._load()
            d = self._dev(data, "printer")
            today = now.date().isoformat()
            if not any(t.get("t", "").startswith(today) for t in d["test_prints"]):   # one per day
                d["test_prints"].append({"t": _iso(now), "ok": bool(ok)})
            d["test_prints"] = self._prune(d["test_prints"], now)
            self._save(data)

    def test_print_failures(self, now=None, days=7):
        """(failed test prints, distinct days) in the last `days`, ONLY counting
        the unbroken run of failures up to now (a success resets it)."""
        now = now or _now()
        with self._lock:
            tests = list(self._dev(self._load(), "printer")["test_prints"])
        run = []
        for t in reversed(tests):
            if (_parse_time(t.get("t")) or now) < now - timedelta(days=days):
                break
            if t.get("ok"):
                break
            run.append(t)
        return len(run), len({(t.get("t") or "")[:10] for t in run})

    def record_action(self, dev, action, target, result, now=None):
        now = now or _now()
        with self._lock:
            data = self._load()
            d = self._dev(data, dev)
            d["actions"].append({"t": _iso(now), "action": action, "target": target, "result": result})
            d["actions"] = self._prune(d["actions"], now)
            self._save(data)

    def recent_failed_action(self, dev, action, target, now=None, hours=FIX_COOLDOWN_HOURS):
        now = now or _now()
        with self._lock:
            acts = list(self._dev(self._load(), dev)["actions"])
        cutoff = now - timedelta(hours=hours)
        for a in reversed(acts):
            if (a.get("action") == action and a.get("target") == target and a.get("result") != "ok"
                    and (_parse_time(a.get("t")) or now) >= cutoff):
                return a
        return None

    def reconcile(self, dev, open_codes, now=None):
        """Compare this check's open issue codes with the last check's. Issues that
        DISAPPEARED are recorded as recovered (verification). Returns the list of
        codes recovered within the last 24 h."""
        now = now or _now()
        with self._lock:
            data = self._load()
            d = self._dev(data, dev)
            gone = [c for c in d["open_codes"] if c not in open_codes]
            for c in gone:
                d["recovered"].append({"t": _iso(now), "code": c})
            d["open_codes"] = sorted(open_codes)
            d["recovered"] = self._prune(d["recovered"], now, days=30)
            self._save(data)
            cutoff = now - timedelta(hours=24)
            return [r for r in d["recovered"] if (_parse_time(r.get("t")) or now) >= cutoff]

    def actions(self, dev):
        with self._lock:
            return list(self._dev(self._load(), dev)["actions"])


# ---------------------------------------------------------------------------
# evidence collection (real Windows queries, cached because most of it changes slowly)
# ---------------------------------------------------------------------------
_cache = {}
_cache_lock = threading.Lock()


def clear_cache():
    """Forget every cached Windows answer, so the next check reads everything fresh ("Report now" after a fix)."""
    with _cache_lock:
        _cache.clear()


def reset_cache():
    with _cache_lock:
        _cache.clear()


def _cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    try:
        value = fn()
    except Exception:
        value = None
    if value is not None:                      # never cache a failed collection
        with _cache_lock:
            _cache[key] = (now, value)
    return value


def _ps(script, timeout=45):
    return dh._run_ps(script, timeout)


def collect_services():
    data = _ps("Get-CimInstance Win32_Service | Select-Object Name,DisplayName,State,StartMode,ExitCode,PathName "
               "| ConvertTo-Json -Compress")
    if data is None:
        return None
    return [{"name": str(s.get("Name") or ""), "display": str(s.get("DisplayName") or ""),
             "state": str(s.get("State") or ""), "start": str(s.get("StartMode") or ""),
             "exit": s.get("ExitCode"), "path": str(s.get("PathName") or "")}
            for s in dh._as_list(data) if isinstance(s, dict)]


def collect_drivers():
    data = _ps("Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceName } | "
               "Select-Object DeviceName,DriverVersion,DriverDate,Manufacturer,IsSigned,DeviceID | ConvertTo-Json -Compress", 60)
    if data is None:
        return None
    return [{"device_id": str(d.get("DeviceID") or ""), "name": str(d.get("DeviceName") or ""),
             "version": str(d.get("DriverVersion") or ""), "date": _parse_time(d.get("DriverDate")),
             "maker": str(d.get("Manufacturer") or ""), "signed": d.get("IsSigned")}
            for d in dh._as_list(data) if isinstance(d, dict)]


def collect_events():
    script = (
        "$s=(Get-Date).AddHours(-24);"
        "$a=@(Get-WinEvent -FilterHashtable @{LogName='System';Level=1,2,3;StartTime=$s} -MaxEvents 600 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ProviderName -in 'Service Control Manager','Microsoft-Windows-Kernel-PnP',"
        "'Microsoft-Windows-USB-USBHUB3','Microsoft-Windows-USB-USBHUB','Microsoft-Windows-UserPnp' } | "
        "ForEach-Object { $m=($_.Message -replace '[\r\n]+',' '); "
        "[pscustomobject]@{P=$_.ProviderName;I=$_.Id;T=$_.TimeCreated.ToString('o');M=$m.Substring(0,[Math]::Min(300,$m.Length))} });"
        "if($a.Count -eq 0){'[]'}else{$a | ConvertTo-Json -Compress}")
    data = _ps(script, 60)
    if data is None:            # '[]' means "no matching events"; None means the log could not be read
        return None
    return [{"provider": str(e.get("P") or ""), "id": e.get("I"), "t": _parse_time(e.get("T")),
             "msg": str(e.get("M") or "")} for e in dh._as_list(data) if isinstance(e, dict)]


def collect_printers():
    data = _ps("Get-CimInstance Win32_Printer | Select-Object Name,PrinterStatus,DetectedErrorState,"
               "ExtendedDetectedErrorState,WorkOffline,PortName,DriverName | ConvertTo-Json -Compress")
    if data is None:
        return None
    return [p for p in dh._as_list(data) if isinstance(p, dict)]


def collect_jobs():
    data = _ps("$j=@(Get-CimInstance Win32_PrintJob | Select-Object Name,JobStatus,Status,StatusMask,TimeSubmitted); "
               "if($j.Count -eq 0){'[]'}else{$j | ConvertTo-Json -Compress}")
    if data is None:
        return None
    return [j for j in dh._as_list(data) if isinstance(j, dict)]       # [] = no jobs (valid)


def collect_print_errors():
    """Windows print-failure / warning events of the last 24 h (Microsoft-Windows-PrintService/Admin, enabled by default).
    [] = none; None = the log could not be read."""
    script = (
        "$s=(Get-Date).AddHours(-24);"
        "$a=@(Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-PrintService/Admin';StartTime=$s;Level=1,2,3} "
        "-MaxEvents 200 -ErrorAction SilentlyContinue | ForEach-Object { $m=($_.Message -replace '[\r\n]+',' '); "
        "[pscustomobject]@{I=$_.Id;T=$_.TimeCreated.ToString('o');M=$m.Substring(0,[Math]::Min(400,$m.Length))} });"
        "if($a.Count -eq 0){'[]'}else{$a | ConvertTo-Json -Compress}")
    data = _ps(script, 45)
    if data is None:
        return None
    return [{"id": e.get("I"), "t": _parse_time(e.get("T")), "msg": str(e.get("M") or "")}
            for e in dh._as_list(data) if isinstance(e, dict)]


# Vendor software that drives the devices. Read-only inventory: is it installed, which version, is it open, did Windows record it
# crashing or hanging (Application Error = event 1000, Application Hang = 1002). The agent only reports FACTS; whether a version is
# "up to date" is decided on the server from the required versions the administrator sets.
#   device      which device's diagnosis carries it
#   tokens/vids the program is EXPECTED only when the attached device's name/maker contains a token or its USB vendor id matches
#               (so a PC with another make of device is never told it is missing this program)
#   process     program to watch for "open" and crashes;  service  Windows service whose state/program version is read
#   paths       program files under Program Files;  sysfiles  files under System32 (driver files);  uninstall  installed-programs name
#   pnp_maker   fallback: the version of the newest Windows driver from this maker
WATCHED_SOFTWARE = (
    {"key": "llt", "device": "microatm", "name": "Ingenico LLT", "process": "jLLT", "alt_processes": ("LLT",), "image": "LLT.exe",   # crash records of jLLT.exe / LLT.exe / Ingenico LLT.exe
     "paths": (r"Ingenico\LLT\jLLT.exe", r"Ingenico\LLT\LLT.exe", r"Ingenico\jLLT\jLLT.exe"), "sysfiles": (), "service": "",
     "uninstall": r"(^| )j?LLT( |$|_|-)|Local.?Loader", "pnp_maker": "",
     "search": ("Ingenico", "*LLT*.exe"), "inf_provider": "",
     "tokens": ("ingenico",), "vids": ("0B00",)},
    {"key": "usb_drivers", "device": "microatm", "name": "Ingenico USB Drivers", "process": "", "image": "",
     "paths": (), "sysfiles": (), "service": "", "uninstall": r"Ingenico.*(USB|Driver)|Telium.*USB", "pnp_maker": "Ingenico",
     "inf_provider": "Ingenico",
     "tokens": ("ingenico",), "vids": ("0B00",)},
    {"key": "gps_driver", "device": "gps", "name": "GPS dongle driver (WCH CH341)", "process": "", "image": "",
     "paths": (), "sysfiles": (r"drivers\CH341S64.SYS", r"drivers\CH341SER.SYS"), "service": "", "uninstall": "",
     "pnp_maker": "wch", "tokens": ("ch340", "ch341", "ch330", "wch", "qinheng"), "vids": ("1A86", "4348")},
    {"key": "morpho_rd", "device": "biometric", "name": "Morpho / IDEMIA RD Service", "process": "", "image": "",
     "paths": (), "sysfiles": (), "service": r"IDEMIA|Morpho|L1.?RD", "uninstall": r"IDEMIA.*RD|Morpho.*RD|L1.?RD.?Service",
     "pnp_maker": "", "tokens": ("morpho", "idemia", "sagem", "mso"), "vids": ("079B",)},
    # PeriService (TCS): the service that passbook printing and micro-ATM transactions both go through, so it is carried by
    # BOTH devices' diagnosis ("devices"). Judged against the approved version set on the server (Software page). Expected on any
    # PC that has a passbook printer or a micro-ATM attached, whatever its make. Its service stops/crashes are caught by the
    # service rules (SERVICE_KEYWORDS) and its program crashes by the Application log.
    {"key": "periservice", "device": "printer", "devices": ("printer", "microatm"), "name": "PeriService", "process": "PeriService",
     "image": "WindowsServiceHost.exe", "paths": (), "sysfiles": (), "service": r"Peri.?Service|Pinpad.?Service",
     "uninstall": r"Peri.?Service",
     "alt_processes": ("WindowsServiceHost",),      # real PCs run it as service "PinpadService" (C:\TCSKioskPinpad\bin\WindowsServiceHost.exe)
     "pnp_maker": "", "inf_provider": "", "tokens": (), "vids": (), "any_device": True},
    # Epson passbook printers (PLQ series). Names below were read from a real CSP PC (Nov 2026):
    #   driver   installed-programs entry "EPSON PLQ-22CS/CSM Scanner Driver Ver.1.12d" - the version is in the NAME, its
    #            DisplayVersion is blank (the script reads it from the name). A second entry, "...Scanner Driver DotNetWrapper",
    #            is a different component and is deliberately not matched.
    #   software the "Epson Puras Service" (EPuras.exe, Windows service "EpsonPuras"); the "Epson Puras Log Service" is not it.
    # Only "plq" marks a passbook printer: Epson also makes ordinary printers (e.g. LX-310) that must not be judged here.
    {"key": "epson_driver", "device": "printer", "name": "Epson passbook printer driver", "process": "", "image": "",
     "paths": (), "sysfiles": (), "service": "", "uninstall": r"EPSON PLQ.*Scanner Driver Ver", "pnp_maker": "",
     "inf_provider": "", "tokens": ("plq",), "vids": ()},
    {"key": "epson_software", "device": "printer", "name": "Epson printer software (Puras service)",
     "process": "", "image": "EPuras.exe", "paths": (r"EPSON\EPuras\EPuras.exe",), "sysfiles": (),
     "service": r"^EpsonPuras$|Epson Puras Service",
     "uninstall": r"EPSON.*(Status Monitor|Barcode|PLQ.*Utility|Passbook|Peripheral|Puras)|^EPuras",
     "pnp_maker": "", "inf_provider": "", "search": ("EPSON", "EPuras.exe"),
     "tokens": ("plq",), "vids": ()},
)
def sw_devices(sw):
    """The devices whose diagnosis carries this program (one, unless the program lists several)."""
    return tuple(sw.get("devices") or (sw["device"],))


MICROATM_SOFTWARE = tuple(s for s in WATCHED_SOFTWARE if "microatm" in sw_devices(s))      # kept for the micro-ATM crash watch
SOFTWARE_BY_KEY = {s["key"]: s for s in WATCHED_SOFTWARE}
SOFTWARE_LOOKBACK_DAYS = 7
SOFTWARE_UNSTABLE_CRASHES = 3          # crashes/hangs within the look-back = "keeps crashing" (only while it is NOT running)
SOFTWARE_FLAPPING_MINUTES = 60         # running now, but crashed this often in the last hour = crashing right now
SOFTWARE_FLAPPING_CRASHES = 2
_NAME_OK = re.compile(r"[A-Za-z0-9_.\-]{0,60}")
_REGEX_OK = re.compile(r"[A-Za-z0-9 .*^$()|+?\\_\-]{0,80}")
_PATH_OK = re.compile(r"[A-Za-z0-9_.\\\- ()]{1,80}")
_GLOB_OK = re.compile(r"[A-Za-z0-9_.*\-]{0,40}")
_UNINSTALL_KEYS = ("'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
                   "'HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
                   "'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'")


def _software_script(sw):
    """One read-only PowerShell query for one watched program. Every value put into it comes from the constants above
    and is checked against a strict character set first."""
    proc, image, maker = sw["process"], sw["image"], sw["pnp_maker"]
    procs = tuple(p for p in (proc,) + tuple(sw.get("alt_processes", ())) if p)
    svc, unins = sw.get("service", ""), sw["uninstall"]
    paths, sysfiles = tuple(sw["paths"]), tuple(sw.get("sysfiles", ()))
    search_dir, search_glob = sw.get("search") or ("", "")
    inf = sw.get("inf_provider", "")
    if not (all(_NAME_OK.fullmatch(p) for p in procs) and _NAME_OK.fullmatch(image) and _NAME_OK.fullmatch(maker)
            and _NAME_OK.fullmatch(inf) and _NAME_OK.fullmatch(search_dir) and _GLOB_OK.fullmatch(search_glob)
            and _REGEX_OK.fullmatch(unins) and _REGEX_OK.fullmatch(svc)
            and all(_PATH_OK.fullmatch(p) for p in paths + sysfiles)):
        return None
    parts = ["$inst=$false;$ver='';$src='';$svcrun=$null;$svcstate='';"]
    if sysfiles:                                    # driver files first: their version is clean (e.g. 3.8.2023.2)
        parts.append("foreach($rel in '" + ";".join(sysfiles) + "'.Split(';')) { $f=Join-Path $env:SystemRoot ('System32\\'+$rel); "
                     "if(Test-Path $f){ $inst=$true; if(-not $ver){$ver=[string](Get-Item $f).VersionInfo.FileVersion;$src='driver file'} } };")
    if paths:
        parts.append("foreach($rel in '" + ";".join(paths) + "'.Split(';')) { foreach($base in ${env:ProgramFiles(x86)},$env:ProgramFiles) "
                     "{ $f=if($base){Join-Path $base $rel}else{''}; if($f -and (Test-Path $f)) { $inst=$true; "
                     "if(-not $ver){$ver=[string](Get-Item $f).VersionInfo.FileVersion;$src='program file'} } } };")
    if unins:
        parts.append("$u=Get-ItemProperty " + _UNINSTALL_KEYS + " -ErrorAction SilentlyContinue | "
                     "Where-Object { $_.DisplayName -match '" + unins + "' } | Select-Object -First 1;"
                     "if($u){$inst=$true;if(-not $ver){$dv=[string]$u.DisplayVersion;if(-not $dv){$m0=[regex]::Match([string]$u.DisplayName,'Ver\.?\s*([0-9][0-9.]*[0-9])');if($m0.Success){$dv=$m0.Groups[1].Value}};$ver=$dv;$src='installed programs'}};")
    if svc:
        parts.append("$sv=Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | "
                     "Where-Object { $_.Name -match '" + svc + "' -or $_.DisplayName -match '" + svc + "' } | Select-Object -First 1;"
                     "if($sv){$inst=$true;$svcrun=([string]$sv.State -eq 'Running');$svcstate=[string]$sv.State;"
                     "$m=[regex]::Match([string]$sv.PathName,'^\\s*\"?([^\"]+?\\.exe)');"
                     "if($m.Success -and -not $ver){$fv=[string](Get-Item $m.Groups[1].Value -ErrorAction SilentlyContinue).VersionInfo.FileVersion;"
                     "if($fv){$ver=$fv;$src='service program'}}};")
    if search_dir and search_glob:                  # the program installed somewhere under the maker's folder
        parts.append("if(-not $inst){foreach($base in ${env:ProgramFiles(x86)},$env:ProgramFiles,($env:SystemDrive+'\')){ if($base){ "
                     "$dir=Join-Path $base '" + search_dir + "'; if(Test-Path $dir){ $x=Get-ChildItem -Path $dir -Recurse -Depth 3 "
                     "-Filter '" + search_glob + "' -ErrorAction SilentlyContinue | Select-Object -First 1; "
                     "if($x){$inst=$true;$ver=[string]$x.VersionInfo.FileVersion;$src='program file'}}}}};")
    if inf:                                         # a driver package Windows has installed, even with the device unplugged
        parts.append("if(-not $inst){$i=Get-ChildItem (Join-Path $env:SystemRoot 'INF\oem*.inf') -ErrorAction SilentlyContinue | "
                     "Select-String -Pattern '" + inf + "' -List -ErrorAction SilentlyContinue | Select-Object -First 1; "
                     "if($i){$inst=$true;$src='driver package';$dv=Select-String -Path $i.Path "
                     "-Pattern 'DriverVer\s*=\s*[^,]*,\s*([0-9.]+)' -ErrorAction SilentlyContinue | Select-Object -First 1; "
                     "if($dv -and -not $ver){$ver=$dv.Matches[0].Groups[1].Value}}};")
    if maker:
        parts.append("if(-not $inst){$d=Get-CimInstance Win32_PnPSignedDriver -ErrorAction SilentlyContinue | "
                     "Where-Object { $_.Manufacturer -match '" + maker + "' -and $_.DriverVersion } | "
                     "Sort-Object DriverVersion -Descending | Select-Object -First 1; "
                     "if($d){$inst=$true;$ver=[string]$d.DriverVersion;$src='Windows driver'}};")
    if procs:
        parts.append("$p=@(Get-Process -Name " + ",".join("'" + p + "'" for p in procs) + " -ErrorAction SilentlyContinue | "
                     "ForEach-Object { try { $_.StartTime.ToString('o') } catch { '' } });")
    else:
        parts.append("$p=@();")
    if image:
        parts.append("$s=(Get-Date).AddDays(-" + str(SOFTWARE_LOOKBACK_DAYS) + ");"
                     "$e=@(Get-WinEvent -FilterHashtable @{LogName='Application';StartTime=$s;Id=1000,1002} -MaxEvents 500 -ErrorAction SilentlyContinue | "
                     "Where-Object { $_.Message -like '*" + image + "*' } | ForEach-Object { [pscustomobject]@{I=$_.Id;T=$_.TimeCreated.ToString('o')} });")
    else:
        parts.append("$e=@();")
    parts.append("[pscustomobject]@{running=(($p.Count -gt 0) -or ($svcrun -eq $true));started=@($p);installed=$inst;version=$ver;source=$src;events=@($e);svc=$svcstate} "
                 "| ConvertTo-Json -Compress -Depth 4")
    return "".join(parts)


def _clean_version(v):
    """Windows writes some file versions as '2, 0, 24, 5'. Report them as '2.0.24.5'."""
    v = str(v or "").strip()
    return re.sub(r"\s*,\s*", ".", v) if re.fullmatch(r"\d+(\s*,\s*\d+)+", v) else v


def collect_software():
    """[{key, name, process, installed, version, source, running, started, crashes:[{id, t}]}] for the watched software.
    None if Windows could not be asked at all (different from "asked, nothing found")."""
    out = []
    for sw in WATCHED_SOFTWARE:
        script = _software_script(sw)
        if script is None:
            continue                                    # names are constants; this only guards a future edit
        data = _ps(script, 60)
        if not isinstance(data, dict):
            return None
        out.append({"key": sw["key"], "name": sw["name"], "process": sw["process"], "installed": bool(data.get("installed")),
                    "version": _clean_version(data.get("version"))[:40], "source": str(data.get("source") or "")[:40],
                    "running": bool(data.get("running")),
                    "service_state": str(data.get("svc") or "")[:20],
                    "started": [_parse_time(t) for t in dh._as_list(data.get("started")) if t],
                    "crashes": [{"id": e.get("I"), "t": _parse_time(e.get("T"))}
                                for e in dh._as_list(data.get("events")) if isinstance(e, dict)]})
    return out


_last_evidence = {"t": 0.0, "data": None}
EVIDENCE_NAMES = ("services", "drivers", "events", "printers", "jobs", "software", "print_errors", "passbook_log")


def latest_evidence(max_age=900):
    """The evidence the background check collected most recently, or None when there is none or it is older than `max_age`
    seconds. The agent's local page uses this so that opening or refreshing it does not re-run every heavy Windows query."""
    with _cache_lock:
        d, t = _last_evidence["data"], _last_evidence["t"]
    return d if d is not None and time.time() - t <= max_age else None


def empty_evidence():
    """Nothing collected yet: every source reads as 'could not be read', which the rules treat as 'not checked', never as healthy."""
    return {name: None for name in EVIDENCE_NAMES}


def collect():
    """All evidence, gathered in parallel. A source that failed is None, which
    is different from "checked and found nothing" ([]) - the rules rely on it."""
    jobs = {"services": lambda: _cached("services", 60, collect_services),
            "drivers": lambda: _cached("drivers", 6 * 3600, collect_drivers),
            "events": lambda: _cached("events", 600, collect_events),
            "printers": lambda: _cached("printers", 30, collect_printers),
            "jobs": lambda: _cached("jobs", 30, collect_jobs),
            "software": lambda: _cached("software", 120, collect_software),
            "print_errors": lambda: _cached("print_errors", 600, collect_print_errors),
            "passbook_log": lambda: _cached("passbook_log", 60, passbook_log.collect)}
    out = {}
    threads = []

    def run(name, fn):
        try:
            out[name] = fn()
        except Exception:
            out[name] = None

    for name, fn in jobs.items():
        t = threading.Thread(target=run, args=(name, fn), daemon=True)
        t.start()
        threads.append(t)
    deadline = time.time() + 90
    for t in threads:
        t.join(max(0.1, deadline - time.time()))
    for name in jobs:
        out.setdefault(name, None)
    if any(v is not None for v in out.values()):
        with _cache_lock:
            _last_evidence["data"], _last_evidence["t"] = dict(out), time.time()
    return out


# ---------------------------------------------------------------------------
# finding construction + severity
# ---------------------------------------------------------------------------
def finding(code, dev, state, title, symptom, cause, confidence, evidence, actions,
            blocks=False, operator=True, auto_fix=None, category=""):
    return {"code": code, "device": dev, "state": state, "title": _clip(title, 140),
            "symptom": _clip(symptom, 260), "root_cause": _clip(cause, 360), "confidence": confidence,
            "evidence": [_clip(e, 220) for e in evidence if e][:12],
            "actions": [_clip(a, 280) for a in actions if a][:9],
            "blocks": bool(blocks), "operator_action": bool(operator), "auto_fix": auto_fix,
            "category": category or state.lower()}


def _has_workaround(entry_text):
    t = (entry_text or "").strip().lower()
    return bool(t) and not t.startswith(("none", "not established"))


def severity_for(f, impact):
    """confidence x does-the-workflow-need-it x workaround, never device type alone."""
    required = impact.get("required")
    known = bool(impact.get("workflows")) and any(w["needs"] in ("required", "optional") for w in impact["workflows"])
    if f["state"] == "NOT_CONNECTED":
        return "medium" if f.get("was_recently_present") else "low"
    if f["confidence"] == "possible":
        return "low"
    if not f["blocks"]:
        return "low" if f["confidence"] == "confirmed" else "low"
    if not known:                                   # impact not established (e.g. GPS)
        return "medium" if f["confidence"] == "confirmed" else "low"
    sev = "high" if f["confidence"] == "confirmed" else "medium"
    if sev == "high" and (not required or _has_workaround(impact.get("workaround"))):
        sev = "medium"                              # a workaround exists: not "no practical workaround"
    elif sev == "high" and impact.get("confirmed") and f["confidence"] == "confirmed":
        sev = "critical"                            # operations has CONFIRMED this workflow depends on it
    return sev


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------
def _services_for(dev, services):
    if not services:
        return []
    kws = SERVICE_KEYWORDS.get(dev, ())
    out = []
    for s in services:
        hay = (s["name"] + " " + s["display"]).lower()
        if not any(k in hay for k in kws):
            continue
        if _SYSTEM_PATH.search(s.get("path") or "") or s["display"].lower().startswith("windows "):
            continue                                  # Windows' own service, not the vendor's
        out.append(s)
    return out


def _events_for_service(svc, events):
    if not events:
        return []
    names = {svc["name"].lower(), svc["display"].lower()}
    return [e for e in events if e["provider"] == "Service Control Manager" and e["id"] in SERVICE_ERROR_EVENTS
            and any(n and n in e["msg"].lower() for n in names)]


def _driver_for(row, drivers):
    if not row or not drivers:
        return None
    inst = (row.get("instance") or "").lower()
    for d in drivers:
        if inst and d["device_id"].lower() == inst:
            return d
    return None


def _service_findings(dev, svc_list, events, history, now, extra_evidence, brand):
    out = []
    for s in svc_list:
        label = s["display"] or s["name"]
        evid = list(extra_evidence) + [f"Windows service '{label}': state {s['state']}, start mode {s['start']}"]
        if s.get("exit") not in (None, 0):
            evid.append(f"The service's last exit code was {s['exit']}")
        errs = _events_for_service(s, events)
        crashes = [e for e in errs if e["id"] in CRASH_EVENTS]
        if errs:
            evid.append(f"{len(errs)} Windows service error event(s) for it in the last 24 h "
                        f"(latest: {_ago(max((e['t'] for e in errs if e['t']), default=None), now)})")
        if s["state"].lower() != "running" and s["start"].lower() == "auto":
            tried = history.recent_failed_action(dev, "start_service", s["name"], now)
            actions = [f"Do NOT reconnect the {LABEL[dev]}: Windows detects it; the software that drives it is stopped.",
                       f"Start the service '{label}': press Win+R, type services.msc, find '{label}', right-click -> Start "
                       "(Administrator rights may be needed)."]
            if tried:
                actions = [f"The agent already tried to start '{label}' ({_ago(_parse_time(tried['t']), now)}) and it did not start: "
                           f"{tried.get('result')}.",
                           "Open Windows Event Viewer -> Windows Logs -> System and read the error logged for this service.",
                           f"If it keeps failing, repair or reinstall the vendor-approved {brand or LABEL[dev]} software, "
                           "then restart the PC.",
                           "Do not keep restarting it repeatedly - the cause needs to be found first."]
            else:
                actions.append("Or click 'Start it now' on the agent page (http://127.0.0.1:5057) - it asks for your approval first, "
                               "tries once, and re-checks.")
            actions.append("This issue closes by itself once the service is running and the next check passes.")
            out.append(finding(
                f"SERVICE_STOPPED:{s['name']}", dev, "SERVICE_UNAVAILABLE",
                f"'{label}' is stopped",
                f"The {LABEL[dev]} is detected by Windows but its software service '{label}' is not running.",
                "The service is set to start automatically but is stopped (it crashed, was stopped, or failed to start).",
                "confirmed", evid, actions, blocks=True, operator=True,
                auto_fix=None if tried else {"type": "start_service", "service": s["name"], "label": label},
                category="software"))
        if len(crashes) >= CRASH_THRESHOLD:
            out.append(finding(
                f"SERVICE_CRASHING:{s['name']}", dev, "SOFTWARE_ISSUE",
                f"'{label}' keeps crashing",
                f"The service '{label}' terminated unexpectedly {len(crashes)} times in 24 hours.",
                "The vendor software is unstable (a bad install, a conflict, or a driver/device problem underneath it).",
                "confirmed", evid, [
                    f"Repair or update the vendor-approved {brand or LABEL[dev]} software (do not use copies from unknown sources).",
                    "Check Event Viewer -> Windows Logs -> System for the exact error.",
                    "If it still crashes after a clean reinstall, contact the vendor with the event details; "
                    "check the device on another PC before blaming the hardware."],
                blocks=True, operator=True, category="software"))
    return out


def _cm_finding(dev, row, driver, history, now):
    code = row.get("cm_code") or 0
    if not code:
        return None
    state, conf, blocks, cause = CM_CODES.get(code, (
        "DIAGNOSIS_REQUIRED", "possible", True, "Windows reports a device problem the agent has no specific rule for."))
    name = row.get("name", "the device")
    brand = row.get("manufacturer") or row.get("vendor") or ""
    evid = [f"Windows Device Manager reports error code {code} for '{name}'"
            + (f": {row['problem']}" if row.get("problem") else "")]
    if driver:
        evid.append(f"Driver: {driver['name']} version {driver['version']}"
                    + (f" dated {driver['date'].date().isoformat()}" if driver.get("date") else "")
                    + (" (digitally signed)" if driver.get("signed") else " (NOT signed)" if driver.get("signed") is False else ""))
    if state == "NOT_CONNECTED":
        return finding(f"CM_{code}", dev, state, f"Windows lists '{name}' but it is not connected",
                       "The device is registered but not currently connected.", cause, conf, evid,
                       ["Check the cable and the USB port; reconnect the device.",
                        "Try a different USB port directly on the PC (not a hub)."], blocks=blocks, category="connection")
    base = [f"Open Device Manager (right-click Start -> Device Manager) and find '{name}'."]
    if state == "DRIVER_ISSUE":
        actions = base + [
            f"Install the vendor-approved driver for the {brand or LABEL[dev]} - use the package supplied by the vendor or Eko support; "
            "do not download drivers from unknown sites.",
            "Right-click the device -> Update driver -> Browse my computer, and choose that package (or run the vendor's installer).",
            "Restart the PC if the installer asks.",
            "The agent re-checks every 5 minutes; this issue closes itself once Windows reports no error."]
    elif state == "SUSPECTED_HARDWARE":
        actions = [
            "Unplug the device, wait 10 seconds, and plug it directly into a different USB port on the PC (not a hub).",
            "If the device has a detachable cable, try another cable.",
            "Restart the PC and check again.",
            "If Windows still reports this error after the steps above, test the device on another PC. "
            "If it fails there too, contact the vendor for inspection, repair or replacement - "
            "replacement is justified only after these steps fail."]
    elif code == 22:
        actions = base + ["Right-click the device -> Enable device.",
                          "If 'Enable device' is not offered, restart the PC."]
    elif code == 14:
        actions = ["Restart the PC (Windows needs a restart to finish setting this device up)."]
    else:
        actions = base + ["Right-click the device -> Properties and read the status message; try Update driver.",
                          "Restart the PC. If the error returns, contact support with the error code above."]
    return finding(f"CM_{code}", dev, state, f"Windows reports error code {code} for '{name}'",
                   f"Windows has the {LABEL[dev]} listed with a problem: {row.get('problem') or 'error code ' + str(code)}",
                   cause, conf, evid, actions, blocks=blocks,
                   category={"DRIVER_ISSUE": "driver", "SUSPECTED_HARDWARE": "hardware"}.get(state, "software"))


def _flap_finding(dev, flaps, hours):
    return finding(
        "REPEATED_DISCONNECTS", dev, "SUSPECTED_HARDWARE",
        f"The {LABEL[dev]} keeps disconnecting",
        f"The device disappeared and reappeared {flaps} times in the last {hours} hours.",
        "An unstable connection - a loose or damaged cable, a faulty USB port or hub, insufficient USB power, "
        "or a failing device. The software side is less likely (the device itself keeps dropping off).",
        "likely",
        [f"The agent saw the device disconnect {flaps} times in {hours} hours (its own observations every 5 minutes)"],
        ["Plug the device directly into a USB port on the PC itself (not a hub or front-panel extension).",
         "Try a different USB port, then a different cable if it has one.",
         "Check the cable is not bent or loose; avoid moving the device while it is in use.",
         "If it keeps disconnecting after the cable and port were changed, contact the vendor for repair; "
         "replacement is justified only once those steps have been tried."],
        blocks=True, category="hardware")


RAPID_DROPS = 5                 # this many disconnects ...
RAPID_WINDOW_SECONDS = 60       # ... within this many seconds is a fault (a person unplugging a device a few times an hour is normal)


def max_drops_in_window(drop_times, window=None):
    """The most disconnects that happened inside any one `window`-second stretch (epoch seconds in)."""
    window = RAPID_WINDOW_SECONDS if window is None else window
    ts = sorted(drop_times or [])
    best, lo = 0, 0
    for hi, t in enumerate(ts):
        while t - ts[lo] > window:
            lo += 1
        best = max(best, hi - lo + 1)
    return best


def _is_rapid(u):
    if not u:
        return False
    if u.get("drop_times"):
        return max_drops_in_window(u["drop_times"]) >= RAPID_DROPS
    gap = u.get("shortest_gap_s")                         # no times: 5 drops in a minute needs two drops <= 15 s apart
    return (u.get("drops_1h") or 0) >= RAPID_DROPS and gap is not None and gap <= RAPID_WINDOW_SECONDS / (RAPID_DROPS - 1)


CORRELATE_SECONDS = 10         # a Windows error this close to a disconnect counts as "at the same time"
EVENT_LOG_REFRESH_SECONDS = 600  # how stale the collected Windows event records can be (see collect())
_DEVICE_SOFTWARE_WORDS = {
    "printer": ("epson", "puras", "pinpad", "periservice", "peri service", "spooler", "print"),
    "microatm": ("ingenico", "pinpad", "periservice", "peri service", "llt", "telium"),
    "biometric": ("morpho", "idemia", "rd service", "rdservice", "mantra", "l1rd"),
    "gps": ("ch341", "ch340", "wch", "gps"),
}


def _software_error_times(dev, status, ctx):
    """[(time, what)] of Windows' records of the device's driver / software failing, from evidence already collected
    (no extra Windows query). None when the Windows logs could not be read at all."""
    ev = ctx["evidence"]
    if ev.get("events") is None and ev.get("software") is None:
        return None
    row = status.get("_row") or {}
    words = _DEVICE_SOFTWARE_WORDS.get(dev, ())
    ids = [x.lower() for x in (("vid_" + row["vid"]) if row.get("vid") else "", (row.get("instance") or "")) if x]
    out = []
    for e in ev.get("events") or []:
        msg, prov = (e.get("msg") or "").lower(), (e.get("provider") or "")
        if not e.get("t"):
            continue
        if prov == "Service Control Manager" and e.get("id") in SERVICE_ERROR_EVENTS and any(w in msg for w in words):
            out.append((e["t"], f"service error (event {e.get('id')})"))
        elif prov != "Service Control Manager" and any(i in msg for i in ids):
            out.append((e["t"], f"driver / USB error ({prov.replace('Microsoft-Windows-', '')} {e.get('id')})"))
    for p in ev.get("software") or []:
        sw = SOFTWARE_BY_KEY.get(p.get("key"))
        if sw and dev in sw_devices(sw):
            out += [(c["t"], f"{sw['name']} crashed") for c in p.get("crashes") or [] if c.get("t")]
    if dev == "printer":
        name = (status.get("resolved_name") or row.get("name") or "").lower()
        out += [(e["t"], "print failure") for e in ev.get("print_errors") or [] if e.get("t") and name and name in e["msg"].lower()]
    return out


def _correlate_disconnects(dev, u, status, ctx):
    """Were the disconnects at the same moments as the device's driver / software failing?
    -> {"matched", "total", "verdict": software / hardware / mixed / unknown, "examples": [...]} or None."""
    if not u or not u.get("drop_times"):
        return None
    errors = _software_error_times(dev, status, ctx)
    # Windows' logs are re-read every 10 minutes: only compare disconnects old enough for their records to be in
    # (otherwise a missing record would wrongly look like "no software error").
    cutoff = ctx["now"] - timedelta(seconds=EVENT_LOG_REFRESH_SECONDS)
    drops = [d for d in (datetime.fromtimestamp(t, tz=timezone.utc) for t in u["drop_times"]) if d <= cutoff]
    if len(drops) < 3:
        return {"matched": 0, "total": len(drops), "verdict": "unknown", "examples": []}
    if errors is None:
        return {"matched": 0, "total": len(drops), "verdict": "unknown", "examples": []}
    matched, examples = 0, []
    for d in drops:
        near = [(abs((t - d).total_seconds()), what) for t, what in errors if abs((t - d).total_seconds()) <= CORRELATE_SECONDS]
        if near:
            matched += 1
            if len(examples) < 3:
                examples.append(f"{_iso(d)}: {min(near)[1]}")
    share = matched / len(drops)
    verdict = "software" if matched >= 3 and share >= 0.5 else "hardware" if matched == 0 else "mixed"
    return {"matched": matched, "total": len(drops), "verdict": verdict, "examples": examples}


def _rapid_disconnect_finding(dev, u, suspend=None, correlation=None):
    """The device dropped off and came back many times within the last hour (seen by usb_watch, not by the snapshots).
    `correlation` (from _correlate_disconnects) says whether the device's driver / software failed at the same moments."""
    if not _is_rapid(u):
        return None
    if suspend is None:
        try:
            suspend = usb_watch.selective_suspend()
        except Exception:
            suspend = None
    n, n10 = u["drops_1h"], u.get("drops_10m") or 0
    gap = u.get("shortest_gap_s")
    evidence = [f"Disconnected and reconnected {n} times in the last hour ({n10} in the last 10 minutes)",
                f"Shortest time between two disconnects: {gap} seconds" if gap is not None else "",
                "Watched twice a second by the agent; a normal device never disconnects by itself"]
    if suspend and (suspend.get("ac") or suspend.get("dc")):
        evidence.append("Windows 'USB selective suspend' is ON on this PC (Windows may switch USB devices off to save power)")
    elif suspend is not None:
        evidence.append("Windows 'USB selective suspend' is off on this PC")
    c = correlation or {}
    if c.get("verdict") in ("software", "hardware", "mixed"):
        evidence.append(f"{c['matched']} of {c['total']} disconnects happened within {CORRELATE_SECONDS} seconds of the "
                        f"{LABEL[dev]}'s driver or software failing (Windows event records compared)")
        evidence += [f"At the same moment: {x}" for x in c.get("examples") or []]
    if c.get("verdict") == "software":
        return finding(
            "RAPID_DISCONNECTS", dev, "SOFTWARE_ISSUE",
            f"The {LABEL[dev]} keeps disconnecting because its driver / software keeps failing ({n} times in the last hour)",
            f"The {LABEL[dev]} keeps dropping off and coming back every few seconds, so it cannot be used reliably "
            "(prints or transactions fail half-way).",
            "The disconnects happen at the same moments as the device's driver or software (for example the Epson "
            "service or PeriService) crashing or reporting an error on this PC. The cause is software on this PC, not "
            "the device, the cable or the USB port: the device works on other PCs.",
            "likely", [e for e in evidence if e],
            ["Check Programs and Features for TWO drivers / packages for the same device (for example an old and a new "
             "Epson PLQ driver) - keep only the approved one.",
             "Repair or reinstall the device's approved driver and software package, then restart the PC.",
             "If it continues, send the support team the times listed above (Windows Event Viewer has the details)."],
            blocks=True, category="software")
    return finding(
        "RAPID_DISCONNECTS", dev, "SUSPECTED_HARDWARE",
        f"The {LABEL[dev]} keeps disconnecting and reconnecting ({n} times in the last hour)",
        f"The {LABEL[dev]} keeps dropping off and coming back every few seconds, so it cannot be used reliably "
        "(prints or transactions fail half-way).",
        ("No driver or software error was recorded at the moments it disconnected, so the software is not the cause: "
         "it points to power or connection - USB power saving, the device's power supply / earthing (a printer on a "
         "different or unearthed socket), the cable, or the device itself."
         if c.get("verdict") == "hardware" else
         "An unstable USB connection on this PC. If the same device works on another PC and changing the port did not "
         "help, the cause is this PC: USB power saving, the device's power supply / earthing, the PC's USB "
         "controller, or a driver that keeps resetting the device. Otherwise the cable or the device itself."),
        "confirmed", evidence,
        ["Plug the device's power cable into the same (earthed) socket or extension board as the PC." if c.get("verdict") == "hardware" else "",
         "Connect the device to a USB port at the BACK of the PC (directly on the motherboard), not the front panel or a hub.",
         "Try a different USB cable.",
         "If 'USB selective suspend' is ON: Control Panel -> Power Options -> Change plan settings -> Change advanced "
         "power settings -> USB settings -> USB selective suspend -> Disabled.",
         "Device Manager -> Universal Serial Bus controllers -> each 'USB Root Hub' -> Properties -> Power Management -> "
         "untick 'Allow the computer to turn off this device to save power'.",
         "If it still drops off, the PC's USB hardware or power supply needs checking (the device works on other PCs)."],
        blocks=True, category="connection")


def _device_rules(dev, status, ctx):
    """Findings + notes for one CONNECTED device."""
    row = status.get("_row") or {}
    ev, hist, now = ctx["evidence"], ctx["history"], ctx["now"]
    findings, notes = [], []
    brand = row.get("manufacturer") or row.get("vendor") or ""
    driver = _driver_for(row, ev.get("drivers"))
    cm = _cm_finding(dev, row, driver, hist, now) if dev != "printer" or row.get("instance") else None
    if cm:
        findings.append(cm)
    if driver and driver.get("signed") is False and not cm:
        notes.append(f"The driver for '{row.get('name')}' is not digitally signed.")

    # --- Windows services belonging to the vendor ---------------------------------------------------
    svcs = _services_for(dev, ev.get("services"))
    base_evidence = []
    if status.get("ok") and not cm:
        base_evidence.append(f"Windows lists the {LABEL[dev]} as connected (status {row.get('status', 'OK')}, no error code)")
    if dev == "printer":
        # Epson services belong to the passbook printer only when it IS an Epson (not an Epson scanner or office inkjet
        # next to a TVS passbook printer). Scanner services are never the printer's.
        epson = "epson" in " ".join(str(x) for x in (row.get("name"), row.get("vendor"), status.get("resolved_name"))).lower()

        def printer_service(s):
            hay = (s["name"] + " " + s["display"]).lower()
            if any(k in hay for k in ("periservice", "peri service", "peri_service", "pinpadservice", "pinpad service")):
                return True                       # PeriService: passbook printing goes through it, whatever the make
            # Epson: never scanner services, never the "Epson Puras Log Service" (only logging, not the printer's service)
            return epson and "scan" not in hay and "log service" not in hay
        svcs = [s for s in svcs if printer_service(s)]
    if dev in ("biometric", "microatm", "printer"):
        findings += _service_findings(dev, svcs, ev.get("events"), hist, now, base_evidence, brand)

    # --- device-specific ---------------------------------------------------------------------------
    if dev == "biometric":
        rd_probed = "rd" in status
        rd = status.get("rd") or []
        running_svc = [s for s in svcs if s["state"].lower() == "running"]
        ready = [r for r in rd if r.get("status") == "READY"]
        notready = [r for r in rd if r.get("status") != "READY"]
        stopped_auto = [s for s in svcs if s["state"].lower() != "running" and s["start"].lower() == "auto"]
        if ready:
            notes.append("The scanner's RD service answered READY.")
        elif notready:
            notes.append("The scanner's RD service answered NOT READY. Some scanners report this until their first use; "
                         "it is not treated as a fault.")
        elif rd_probed and not stopped_auto:
            if running_svc:
                findings.append(finding(
                    "RD_NOT_RESPONDING", dev, "SERVICE_UNAVAILABLE", "The scanner's RD service is running but not answering",
                    "A scanner software service is running, but nothing answers on the RD service ports (11100-11120).",
                    "The RD service is hung or blocked (by a firewall/antivirus, or a port conflict), or it needs the scanner to be re-detected.",
                    "likely", base_evidence + [f"Windows service '{running_svc[0]['display'] or running_svc[0]['name']}' is running",
                                               "No RD service answered on ports 11100-11120"],
                    ["Restart the RD service: services.msc -> find it -> right-click -> Restart (Administrator rights may be needed).",
                     "Make sure antivirus/firewall is not blocking local connections to ports 11100-11120.",
                     "If it keeps happening, repair or reinstall the vendor-approved RD service.",
                     "The agent re-checks every 5 minutes and closes this by itself when the service answers."],
                    blocks=True, category="software"))
            elif not svcs and status.get("recognised"):
                findings.append(finding(
                    "RD_NOT_FOUND", dev, "DIAGNOSIS_REQUIRED", "No RD service was found for this scanner",
                    f"The {brand or 'scanner'} is connected, but no RD service answers and no matching Windows service exists.",
                    "The vendor's RD service may not be installed or is not running (some run as an application in the system tray, not as a Windows service).",
                    "possible", base_evidence + ["No RD service answered on ports 11100-11120",
                                                 "No vendor service found in Windows services"],
                    ["If this CSP does Aadhaar-based (AePS/eKYC) work on this PC: open the vendor's RD service application (check the system tray) and make sure it is running.",
                     "If it is not installed, install the vendor-approved RD service for this scanner model, then restart the PC.",
                     "If this PC does not use this scanner for Aadhaar services, no action is needed."],
                    blocks=False, category="software"))

    if dev == "microatm" and status.get("old_model"):
        findings.append(finding(
            "MICROATM_OLD_MODEL", dev, "SUSPECTED_HARDWARE", "Old micro-ATM model - not supported for transactions",
            "The micro-ATM is connected, but it is an old model that can no longer do transactions.",
            "Old Ingenico Telium 2 terminals (such as the iCT220) are no longer supported. They show 'Alert irruption' "
            "or 'Unauthorized' on their own screen, which Windows cannot see.",
            "confirmed", [f"Connected model: {status['old_model']} (USB {row.get('vid', '')}:{row.get('pid', '')})"],
            ["Replace this micro-ATM with a current supported model (for example Ingenico Move 2500).",
             "Restarting, reinstalling drivers or LLT, or changing the cable will not fix this."],
            blocks=True, category="hardware"))

    if dev == "microatm":
        proc = ctx["cfg"].get("software_process", "")
        sw = ctx["software"]
        if proc and sw.get("configured") and not sw.get("running"):
            findings.append(finding(
                "APP_NOT_RUNNING", dev, "SOFTWARE_ISSUE", f"The micro-ATM application '{proc}' is not running",
                "The device is connected, but the CSP software that operates it is not running.",
                "The application was closed or crashed.", "confirmed",
                base_evidence + [f"Process '{proc}' is not running (checked just now)"],
                [f"Start the micro-ATM application ('{proc}') from its icon.",
                 "If it closes again by itself, restart the PC; if it still crashes, contact the application's support with the time it happened."],
                blocks=True, category="software"))

    if dev == "gps":
        kind = status.get("gps_check")
        if kind == "DATA":
            notes.append("The dongle is sending valid GPS data."
                         + (" It has a satellite fix." if status.get("gps_fix") else " It has no satellite fix yet (normal indoors)."))
        elif kind == "SILENT":
            notes.append("No GPS data was heard on the port. This check only understands common NMEA speeds, "
                         "so it is not treated as a fault.")
        elif kind == "BUSY":
            notes.append("The GPS port is in use by another program, so the data check was skipped.")

    if dev == "printer":
        findings += _printer_findings(status, ctx, row, notes)
        findings += _epson_software_findings(status, ctx, findings)

    # --- repeated disconnects -----------------------------------------------------------------------
    flaps = hist.flaps(dev, now)
    if flaps >= FLAP_THRESHOLD:
        findings.append(_flap_finding(dev, flaps, FLAP_HOURS))
    return findings, notes


def _printer_findings(status, ctx, row, notes):
    ev, hist, now = ctx["evidence"], ctx["history"], ctx["now"]
    name = status.get("resolved_name") or row.get("name") or ""
    out = []
    if status.get("driver_missing"):
        out.append(finding(
            "PRINTER_DRIVER_NOT_INSTALLED", "printer", "DRIVER_ISSUE",
            "Passbook printer connected but not installed in Windows (printer driver missing)",
            "The passbook printer is plugged in, but Windows has no printer installed for it, so the banking "
            "application reports that the passbook printer is not installed and nothing can be printed.",
            "The printer's Windows driver is not installed, or the printer was removed from Windows. The hardware "
            "and the USB cable are working: Windows sees the device.",
            "confirmed",
            [f"Windows sees the USB device '{name}' (USB {row.get('vid', '')}:{row.get('pid', '')}, status {row.get('status', 'OK')})",
             "No installed Windows printer matches it (Windows printer list checked)"],
            ["Install the passbook printer's driver (the package supplied by SBI / the vendor, PR2 if offered) with "
             "administrator rights, with the printer switched on and connected.",
             "After installing, choose the Windows printer (the entry without '| USB') on the agent page.",
             "This closes by itself once Windows has the printer installed."],
            blocks=True, category="driver"))
        return out
    svc = next((s for s in (ev.get("services") or []) if s["name"].lower() == "spooler"), None)
    if svc and svc["state"].lower() != "running":
        tried = hist.recent_failed_action("printer", "start_service", svc["name"], now)
        out.append(finding(
            "SPOOLER_STOPPED", "printer", "SERVICE_UNAVAILABLE", "The Windows Print Spooler service is stopped",
            "Nothing can print on this PC while the Print Spooler is stopped.",
            "The Print Spooler service crashed or was stopped.", "confirmed",
            [f"Windows service 'Print Spooler': state {svc['state']}, start mode {svc['start']}"],
            ["Press Win+R, type services.msc, find 'Print Spooler', right-click -> Start (Administrator rights may be needed).",
             "Or click 'Start it now' on the agent page - it asks for your approval first and tries once." if not tried
             else "The agent already tried to start it and it failed - check Event Viewer -> System for the Print Spooler error.",
             "If the spooler stops again by itself, a corrupted print job or printer driver is the usual cause: clear the print queue and update the driver."],
            blocks=True, auto_fix=None if tried else {"type": "start_service", "service": svc["name"], "label": "Print Spooler"},
            category="software"))
    prn = next((p for p in (ev.get("printers") or []) if str(p.get("Name")) == name), None)
    passbook = dh.is_passbook_printer(name, (prn or {}).get("DriverName"), row.get("name"))
    jobs_now = [j for j in (ev.get("jobs") or []) if str(j.get("Name", "")).split(",")[0].strip() == name]
    paper_jobs = [j for j in jobs_now if _job_paper_out(j)]
    if passbook and (paper_jobs or (prn and (prn.get("DetectedErrorState") or 0) == 4 and jobs_now)):
        out.append(finding(
            "PASSBOOK_PAPER_NOT_PRESENT", "printer", "DEGRADED", "Passbook Printer Error - PRT paper not present",
            "A passbook print is waiting, and the printer reports that no passbook / paper is inserted.",
            "The passbook was not inserted, or not far enough for the printer's paper sensor to see it. If a passbook "
            "is inserted correctly and this stays, the paper sensor may need an Epson service engineer.",
            "confirmed",
            [f"{len(jobs_now)} print job(s) waiting on '{name}'"]
            + [f"Windows job status: {j.get('JobStatus') or j.get('Status') or ''} (status bits {j.get('StatusMask')})"
               for j in (paper_jobs or jobs_now)[:3]],
            ["Insert the passbook fully into the printer's slot (open page face up, as the banking application asks).",
             "If a passbook is already inserted, take it out and insert it again straight.",
             "If the printer still says paper not present with a passbook inside, call the Epson service engineer "
             "(paper sensor) - do not open the printer.",
             "This closes by itself once the print goes through."],
            blocks=True, category="consumable"))
    elif passbook and prn and (prn.get("DetectedErrorState") or 0) == 4:
        notes.append("No passbook is inserted in the printer right now (normal while no passbook is being printed).")
    if prn:
        es = prn.get("DetectedErrorState") or 0
        if passbook and es == 4:
            pass                                                   # handled above: "paper" on a passbook printer
        elif es in PRINTER_ERRORS:
            state, blocks, what, steps = PRINTER_ERRORS[es]
            out.append(finding(
                f"PRINTER_{es}", "printer", state, f"The printer {what}",
                f"Windows reads the printer's own error state: {what}.",
                "A physical/consumable condition reported by the printer itself - not a driver or software fault.",
                "confirmed", [f"Printer '{name}' reports DetectedErrorState {es} ({what})"], steps + [
                    "The agent re-checks every 5 minutes and closes this by itself once the printer reports no error."],
                blocks=blocks, category="consumable"))
        if prn.get("PrinterStatus") in (6, 7) and not prn.get("WorkOffline") and es != 9:
            word = "stopped" if prn.get("PrinterStatus") == 6 else "offline"
            out.append(finding(
                "PRINTER_STATUS_OFFLINE", "printer", "DEGRADED", f"Windows shows the printer as {word}",
                f"Windows lists the printer, but its status is '{word}', so print jobs are not sent to it.",
                "The printer is switched off, its cable or USB port is loose, or Windows lost contact with it.",
                "confirmed", [f"Printer '{name}' has Windows PrinterStatus {prn.get('PrinterStatus')} ({word})"],
                ["Check the printer is switched on and its cable is firmly connected at both ends.",
                 "Switch the printer off and on, then wait a minute.",
                 "If it still shows offline, try another USB port directly on the PC.",
                 "The agent re-checks every 5 minutes and closes this by itself once the printer is back."],
                blocks=True, category="connection"))
        if prn.get("WorkOffline"):
            out.append(finding(
                "PRINTER_WORK_OFFLINE", "printer", "SOFTWARE_ISSUE", "The printer is set to 'Use Printer Offline'",
                "Windows will hold all print jobs while this setting is on, even though the printer is connected.",
                "The 'Use Printer Offline' option is ticked in Windows (set by a person, or by Windows after losing contact once).",
                "confirmed", [f"Printer '{name}' has WorkOffline = true"],
                ["Open Settings -> Bluetooth & devices -> Printers & scanners -> the printer -> Open print queue.",
                 "In the queue window choose Printer menu and untick 'Use Printer Offline'.",
                 "If it switches itself offline again, check the cable and replace it if damaged."],
                blocks=True, category="software"))
    jobs = ev.get("jobs") or []
    mine = [j for j in jobs if str(j.get("Name", "")).split(",")[0].strip() == name]
    stuck = [j for j in mine if (_parse_time(j.get("TimeSubmitted")) or now) < now - timedelta(minutes=30)]
    if stuck:
        out.append(finding(
            "PRINT_QUEUE_STUCK", "printer", "SOFTWARE_ISSUE", f"{len(stuck)} print job(s) are stuck in the queue",
            "Documents have been waiting in the printer's queue for more than 30 minutes.",
            "A job is stuck (a bad document, an offline printer, or a spooler problem) and blocks the ones behind it.",
            "likely", [f"{len(stuck)} job(s) for '{name}' were submitted more than 30 minutes ago and are still queued"],
            ["Open the printer's print queue (Settings -> Printers & scanners -> the printer -> Open print queue).",
             "Cancel the stuck job(s) (Printer menu -> Cancel All Documents).",
             "If it jams again, restart the Print Spooler service."],
            blocks=True, category="software"))
    out += _print_failure_findings(name, passbook, ev.get("print_errors"), out, notes)
    out += _passbook_log_findings(ctx, notes)
    t = ctx.get("functional") or {}
    fails, days = hist.test_print_failures(now)
    if t.get("ran") and t.get("ok") is False:
        findings_so_far = [f for f in out]
        if fails >= TESTPRINT_FAILS_FOR_HARDWARE and days >= 2 and not findings_so_far:
            out.append(finding(
                "TESTPRINT_FAILING", "printer", "SUSPECTED_HARDWARE", "The daily test print keeps failing",
                f"The test page was rejected on {fails} checks over {days} days while the printer, driver and spooler all report normally.",
                "With the driver, spooler and printer status all normal, the repeated failure points to a printer hardware or mechanism fault.",
                "likely", [f"Test page failed {fails} times on {days} different days: {t.get('detail', '')}",
                           "Windows reports no driver error, the Print Spooler is running, and the printer reports no error state"],
                ["Check paper type and path, and that the printer's own self-test page prints (hold the feed button while switching on - see the manual).",
                 "Try another USB/serial cable and port.",
                 "If the self-test page also fails, contact the vendor for inspection or repair; replacement is justified once the self-test fails."],
                blocks=True, category="hardware"))
        elif not out:
            out.append(finding(
                "TESTPRINT_FAILED", "printer", "DIAGNOSIS_REQUIRED", "The daily test print did not succeed",
                f"The test page was not accepted: {t.get('detail', 'no detail')}",
                "Not yet known - Windows reports no other problem, so more evidence is needed. One failure is not enough to blame the hardware.",
                "possible", [f"Test page result: {t.get('detail', '')}"],
                ["Check paper is loaded and the printer is switched on, then wait for the next check.",
                 "If it fails again on later days, the agent will gather the evidence and tell you whether it looks like a printer fault."],
                blocks=False, category="unknown"))
    return out


def _job_paper_out(job):
    try:
        bits = int(job.get("StatusMask") or 0)
    except (TypeError, ValueError):
        bits = 0
    text = " ".join(str(job.get(k) or "") for k in ("JobStatus", "Status")).lower()
    return bool(bits & 0x40) or "paper out" in text or "paperout" in text


_PR2_TEXT = re.compile(r"\bPR\s?2\b|emulation", re.I)
_WIN32_CODE = re.compile(r"(?:error code|code)[^0-9]{0,40}(0x[0-9A-Fa-f]+|\d+)", re.I)


def _print_failure_findings(name, passbook, errors, so_far, notes):
    """Windows' own print-failure events for this printer (last 24 h), told apart from causes already found."""
    if not errors or not name:
        return []
    mine = [e for e in errors if name.lower() in e["msg"].lower()]
    if not mine:
        return []
    codes = sorted({m.group(1) for e in mine for m in [_WIN32_CODE.search(e["msg"])] if m})
    evidence = [f"Windows recorded {len(mine)} print failure/warning event(s) for '{name}' in the last 24 h"
                + (f" (error codes: {', '.join(codes[:4])})" if codes else "")] + [_clip(e["msg"], 200) for e in mine[:2]]
    pr2 = [e for e in mine if _PR2_TEXT.search(e["msg"])]
    if pr2 and passbook:
        return [finding(
            "PASSBOOK_PR2_ERROR", "printer", "SOFTWARE_ISSUE",
            "Passbook Printer Hardware/Configuration Issue - PR2 setting error detected. Epson support intervention may be required.",
            "Windows reports passbook print failures that mention the PR2 / emulation setting.",
            "The printer is not in the PR2 emulation the banking application expects, or the Windows queue uses a "
            "driver of another emulation. The printer's own setting can only be changed with Epson's utility or front panel.",
            "likely", evidence,
            ["Call the Epson service engineer to set the printer's emulation to PR2 (do not change printer settings yourself).",
             "Make sure the banking application prints to the PR2 printer queue.",
             "This closes by itself once no new PR2 errors are recorded for 24 hours."],
            blocks=True, category="configuration")]
    if so_far:
        notes.append(f"{len(mine)} print failure(s) recorded by Windows in the last 24 h, consistent with: {so_far[0]['title']}.")
        return []
    if len(mine) < 2:
        notes.append(f"Windows recorded 1 print failure for '{name}' in the last 24 h (a single failure is not flagged).")
        return []
    return [finding(
        "PRINT_FAILURES_UNEXPLAINED", "printer", "DIAGNOSIS_REQUIRED",
        f"Passbook prints failed {len(mine)} times in 24 h - cause not identified",
        "Windows recorded print failures for the passbook printer, but the driver, spooler, printer status and Epson "
        "software all look normal.",
        "Not known yet. It is not a driver, spooler or printer error state (those were checked). It can be the banking "
        "application, a barcode / print configuration, or the printer mechanism.",
        "possible", evidence,
        ["Note what was being printed when it failed (for example a barcode passbook page).",
         "Print the printer's own self-test page: if that also fails, the printer needs Epson service.",
         "If only barcode prints fail, check the Epson software on the Software page and the banking application's settings."],
        blocks=False, category="unknown")]


LOG_WINDOW_HOURS = 3
BARCODE_WINDOW_HOURS = 12   # one barcode error in this time is shown on the dashboard (low severity, no pop-up)
LOG_REPEAT = 3         # this many of the same failure inside the window is a problem even if a later print worked
_LOG_TEXT = {
    "port": ("PASSBOOK_LOG_PORT", "Passbook printer: the printing program could not open the printer port", "medium", "likely",
             "The program that prints the passbook tried to open the printer's port and could not.",
             "The port is busy (another program or a second copy of the banking application holds it), the printer moved to "
             "another USB port, or the printer lost power or its cable for a moment.",
             ["Close any other program that may use the passbook printer, and make sure the banking application is open only once.",
              "Switch the printer off and on, and plug its cable into the same USB port directly on the PC (not a hub).",
              "If it keeps happening, restart the PC; if it still fails, call the printer service engineer."], "software"),
    "jam": ("PASSBOOK_LOG_JAM", "Passbook printer reported a paper jam while printing", "high", "confirmed",
            "The printer told the printing program that a passbook is jammed, so passbook printing is stopped.",
            "A passbook or page is stuck in the paper path, or the passbook was inserted crooked or bent.",
            ["Switch the printer off, open it as the manual shows and remove the stuck passbook gently. Do not use force.",
             "Insert the passbook straight, open at the right page, and try again.",
             "If it jams again with a straight, flat passbook, the paper path needs the service engineer."], "consumable"),
    "status": ("PASSBOOK_LOG_STATUS", "Passbook printer reported an error to the printing program", "medium", "likely",
               "The printing program asked the printer for its status and the printer answered with an error.",
               "The printer is in an error state (cover open, no passbook sensed, mechanism error, or not ready) that Windows does not show.",
               ["Look at the printer's lights and clear any error: close the cover, remove any passbook, switch it off and on.",
                "Try printing the passbook again after the printer shows ready.",
                "If the same error returns, call the printer service engineer with the time it happened."], "hardware"),
    "print_failed": ("PASSBOOK_LOG_PRINT_FAILED", "Passbook printing failed in the banking program", "medium", "likely",
                     "The printing program reported that the passbook print failed.",
                     "The passbook was not accepted by the printer (not inserted, crooked or wrong page) or the printer or its port had an error.",
                     ["Insert the passbook straight and fully, open at the right page, then print again.",
                      "Check the printer shows ready and has no error light.",
                      "If it fails again, restart the printer and the banking application, then call the service engineer."], "software"),
}


def _passbook_log_findings(ctx, notes):
    """Failures the passbook printing program itself logged (see passbook_log.py). Windows cannot see these."""
    pl = ctx["evidence"].get("passbook_log")
    if not pl or not pl.get("found"):
        return []
    now = ctx["now"]
    events = sorted((e for e in pl.get("events") or [] if e.get("t")), key=lambda e: e["t"])
    if not events:
        return []

    def local(t):
        try:
            return t.astimezone().strftime("%d %b %H:%M")
        except (ValueError, OverflowError):
            return str(t)

    def worked_after(t):
        return any(e["kind"] == "ok" and e["t"] > t for e in events)

    window = now - timedelta(hours=LOG_WINDOW_HOURS)
    out = []
    for kind in ("port", "jam", "status", "print_failed"):
        fails = [e for e in events if e["kind"] == kind and e["t"] >= window]
        if not fails:
            continue
        last = fails[-1]
        recovered = worked_after(last["t"])
        if recovered and len(fails) < LOG_REPEAT:
            notes.append(f"The passbook printing program logged {len(fails)} '{kind.replace('_', ' ')}' failure(s) in the last "
                         f"{LOG_WINDOW_HOURS} hours, then printed successfully (not flagged).")
            continue
        code, title, floor, conf, symptom, cause, actions, category = _LOG_TEXT[kind]
        evidence = [f"The passbook printing program's own log recorded {len(fails)} failure(s) of this kind in the last "
                    f"{LOG_WINDOW_HOURS} hours (latest {local(last['t'])})",
                    "Printing worked again after the latest failure" if recovered else "No successful printer check was logged after it"]
        codes = sorted({e["code"] for e in fails if e.get("code") is not None})
        if kind == "status" and codes:
            evidence.append("Printer status code(s) reported: " + ", ".join(str(c) for c in codes[:4]))
        f = finding(code, "printer", "DEGRADED", title, symptom, cause, conf, evidence,
                    actions + ["This closes by itself once printing works again and no new failure is logged."],
                    blocks=True, category=category)
        f["min_severity"] = floor
        out.append(f)
    papers = [e for e in events if e["kind"] == "paper" and e["t"] >= now - timedelta(hours=1)]
    if len(papers) >= 3 and not worked_after(papers[-1]["t"]):
        out.append(finding(
            "PASSBOOK_LOG_PAPER", "printer", "DEGRADED", "Passbook is not being detected when printing",
            "The printing program reported 'paper not present' several times in the last hour and no print succeeded.",
            "The passbook is not being inserted far enough or straight, or the printer's paper sensor is not seeing it.",
            "possible", [f"'Paper not present' was logged {len(papers)} times in the last hour (latest {local(papers[-1]['t'])})",
                         "No successful print or printer check was logged after that"],
            ["Insert the passbook fully into the slot, open page face up, as the banking application asks.",
             "Try a different passbook to see if the problem is with one passbook only.",
             "If no passbook is ever detected, call the printer service engineer (paper sensor)."],
            blocks=False, category="consumable"))
    bars = [e for e in events if e["kind"] == "barcode" and e["t"] >= now - timedelta(hours=BARCODE_WINDOW_HOURS)]
    if bars:                                    # a single logged barcode failure is already worth showing (low severity)
        out.append(finding(
            "PASSBOOK_LOG_BARCODE", "printer", "DEGRADED", "The passbook barcode is not being read",
            "The printing program could not read, or did not match, the passbook's barcode.",
            "The passbook's barcode is damaged, dirty or in the wrong place, or the printer's reading head needs cleaning.",
            "possible", [f"Barcode read errors logged {len(bars)} times in the last {LOG_WINDOW_HOURS} hours (latest {local(bars[-1]['t'])})"],
            ["Check whether it is the same passbook each time: if so, that passbook's barcode is damaged and needs replacing.",
             "If it happens with every passbook, clean the printer's reading area gently and try again.",
             "If it continues, call the printer service engineer."],
            blocks=False, category="hardware"))
    total = {k: sum(1 for e in events if e["kind"] == k) for k in ("ok", "paper", "barcode")}
    if not out:
        notes.append(f"The passbook printing program's log (last 24 h): {total['ok']} successful step(s), "
                     f"{total['paper']} 'paper not present', {total['barcode']} barcode error(s). No current problem.")
    return out


def _epson_software_findings(status, ctx, so_far):
    """The Epson component (status monitor / barcode) is installed as a Windows service but is not running.
    Only when the service rules have not already reported that service as stopped (no duplicate)."""
    if any(f["code"].startswith("SERVICE_STOPPED") for f in so_far):
        return []
    for p in ctx["evidence"].get("software") or []:
        if p.get("key") != "epson_software" or not p.get("installed"):
            continue
        state = (p.get("service_state") or "").lower()
        if state and state != "running":
            f = finding(
                "EPSON_SOFTWARE_NOT_RUNNING", "printer", "SOFTWARE_ISSUE",
                "Epson Software Issue - Required Epson component is not running. Barcode printing may be affected.",
                "Epson's printer software is installed, but its Windows service is not running.",
                "The Epson service was stopped, failed to start or crashed. This is a software problem, not the printer "
                "hardware or its driver.",
                "likely", [f"{p['name']}: Windows service state '{p.get('service_state')}'",
                           f"Installed version: {p.get('version') or 'unknown'}"],
                ["Start it: Win+R -> services.msc -> find the EPSON service -> right-click -> Start.",
                 "If it stops again, reinstall the Epson software from the approved package and restart the PC.",
                 "This closes by itself once the service is running."],
                blocks=False, category="software")
            f["min_severity"] = "medium"
            return [f]
    return []


def printer_facts(status, ctx):
    """Facts the SERVER judges (serial <-> terminal mapping, required PR2 driver). Read-only, no extra Windows query."""
    row = status.get("_row") or {}
    name = status.get("resolved_name") or row.get("name") or ""
    prn = next((p for p in (ctx["evidence"].get("printers") or []) if str(p.get("Name")) == name), None) or {}
    usb = status.get("usb") or {}
    port = str(prn.get("PortName") or "")
    if usb.get("serial"):
        state = "read"
    elif port.upper().startswith(("COM", "LPT")):
        state = "not_usb"
    else:
        state = usb.get("serial_state") or "unknown"
    return {"serial": usb.get("serial") or "", "serial_state": state, "driver": str(prn.get("DriverName") or "")[:120],
            "port": port[:60], "make": usb.get("make") or "",
            "passbook": dh.is_passbook_printer(name, prn.get("DriverName"), row.get("name"))}


_SW_KIND = {"microatm": ("micro-ATM software", "micro-ATM transactions may fail", "the official SBI / Ingenico package"),
            "printer": ("passbook printer software", "passbook printing may fail", "the approved Epson / TCS package")}


def _software_findings(ctx, dev="microatm"):
    """The device's vendor software (micro-ATM: Ingenico LLT, PeriService; passbook printer: Epson Puras, PeriService):
    report crashes/hangs the Windows event log recorded.
    Judged on the software's PRESENT condition: if it is running right now, earlier crashes (Windows restarts a service
    by itself) are only a note - except when it crashed again and again in the last hour (crashing right now).
    Report-only: "not running" is information, never a fault (the software may simply not be in use), and nothing is
    ever restarted automatically (it could interrupt a customer's transaction).
    -> (findings, notes, checked). Silent when the evidence is missing or the software is not on this PC."""
    programs = ctx["evidence"].get("software")
    now = ctx["now"]
    findings, notes, checked = [], [], []
    kind, impact, source = _SW_KIND[dev]
    for p in programs or []:
        sw = SOFTWARE_BY_KEY.get(p.get("key"))
        if sw is None:
            if dev != "microatm":
                continue                                          # a record without a key: the original micro-ATM watch
            sw = {}
        elif dev not in sw_devices(sw):
            continue
        if not (p.get("process") or sw.get("image")):
            continue                                              # e.g. a driver package: versions only, no crash watch
        if not (p.get("installed") or p.get("running") or p.get("crashes")):
            continue                                              # not a PC that uses it: say nothing
        label = p["name"]
        is_program = bool(p.get("process"))                       # a program people open (not a background service)
        checked.append((f"Whether {label} is open, and whether" if is_program else "Whether")
                       + f" Windows recorded {label} crashing or hanging in the last {SOFTWARE_LOOKBACK_DAYS} days (read-only)")
        crashes = [c for c in p.get("crashes", []) if c.get("t")]
        recent = [c for c in crashes if c["t"] >= now - timedelta(hours=24)]
        last = max((c["t"] for c in crashes), default=None)
        n_crash = sum(1 for c in crashes if c.get("id") == 1000)
        n_hang = sum(1 for c in crashes if c.get("id") == 1002)
        evidence = [f"Windows recorded {n_crash} crash(es) and {n_hang} hang(s) of {label} in the last {SOFTWARE_LOOKBACK_DAYS} days",
                    f"The most recent was {_ago(last, now)}" if last else "",
                    (f"{label} is open right now" if p.get("running") else f"{label} is not open right now")
                    if is_program else (f"{label} is running right now" if p.get("running") else f"{label} is not running right now")]
        last_hour = [c for c in crashes if c["t"] >= now - timedelta(minutes=SOFTWARE_FLAPPING_MINUTES)]
        if p.get("running") and len(last_hour) >= SOFTWARE_FLAPPING_CRASHES:
            f = finding(
                "SOFTWARE_UNSTABLE", dev, "SOFTWARE_ISSUE", f"The {kind} ({label}) keeps crashing right now",
                f"{label} stopped unexpectedly {len(last_hour)} times in the last hour, so {impact}.",
                "The program keeps crashing and being restarted (a damaged install, a conflict with other software, or a "
                "problem underneath it). The device is not the cause: Windows still sees it.",
                "confirmed", evidence,
                ["Restart the PC once, then check whether it stays stable.",
                 "Do not repeat a payment if one was in progress when it crashed: check its status first." if dev == "microatm"
                 else "Check the passbook entry that was being printed when it crashed before printing it again.",
                 f"If it still crashes, repair or reinstall {label} from {source} only (not copies from unknown sources).",
                 "Tell the support team the crash times listed above."],
                category="software")
            f["min_severity"] = "medium"
            findings.append(f)
        elif p.get("running"):
            if crashes:                                           # working now: past crashes are history, not a problem
                notes.append(f"{label} is running right now. Earlier, Windows recorded it crashing or hanging "
                             f"{len(crashes)} time(s) in the last {SOFTWARE_LOOKBACK_DAYS} days (last {_ago(last, now)}); "
                             f"it restarted and is working, so this is not a current problem.")
        elif len(crashes) >= SOFTWARE_UNSTABLE_CRASHES:
            f = finding(
                "SOFTWARE_UNSTABLE", dev, "SOFTWARE_ISSUE", f"The {kind} ({label}) keeps crashing",
                f"{label} stopped unexpectedly {len(crashes)} times in {SOFTWARE_LOOKBACK_DAYS} days, so {impact}.",
                "The program itself is unstable (a damaged install, a conflict with other software, or a problem underneath it). "
                "The device is not the cause: Windows still sees it.",
                "confirmed", evidence,
                ["Restart the PC once, then open the software again and check it stays open.",
                 "Do not repeat a payment if one was in progress when it crashed: check its status first." if dev == "microatm"
                 else "Check the passbook entry that was being printed when it crashed before printing it again.",
                 f"If it still crashes, repair or reinstall {label} from {source} only (not copies from unknown sources).",
                 "Tell the support team the crash times listed above."],
                category="software")
            f["min_severity"] = "medium"
            findings.append(f)
        elif recent:
            f = finding(
                "SOFTWARE_CRASHED", dev, "SOFTWARE_ISSUE", f"The {kind} ({label}) crashed recently",
                f"{label} stopped unexpectedly in the last 24 hours.",
                "Windows recorded the program crashing or freezing. A single crash is often a one-off.",
                "confirmed", evidence,
                ([f"Open {label} again from its desktop shortcut and wait for it to finish starting before the next transaction.",
                  "Do not repeat a payment if one was in progress when it crashed: check its status first."] if dev == "microatm" else
                 [f"Try a passbook print. If it fails, restart the PC (this restarts {label}).",
                  "Check the passbook entry that was being printed when it crashed before printing it again."])
                + ["If it crashes again, the agent will flag it as unstable."],
                category="software")
            f["min_severity"] = "low" if p.get("running") else "medium"
            findings.append(f)
        elif crashes:
            notes.append(f"{label} crashed or hung {len(crashes)} time(s) in the last {SOFTWARE_LOOKBACK_DAYS} days "
                         f"(last {_ago(last, now)}); none in the last 24 hours.")
        if is_program and not findings and not p.get("running"):
            notes.append(f"{label} is not open right now (normal if it is not being used).")
    return findings, notes, checked


def _device_text(dev, status, ctx):
    """Lower-case text identifying the attached device (name, maker, saved selection) and its USB vendor id."""
    row = status.get("_row") or {}
    cfg = ctx.get("cfg") or {}
    text = " ".join(str(x) for x in (row.get("name"), row.get("manufacturer"), row.get("vendor"), status.get("resolved_name"),
                                     cfg.get(dev + "_name"))).lower()
    return text, str(row.get("instance") or "").upper()


def _is_expected(sw, status, ctx):
    """True when the attached device is of the make this program belongs to (so its absence is a real problem)."""
    if sw.get("any_device"):
        return bool(status.get("present"))
    text, inst = _device_text(sw["device"], status, ctx)
    return any(t in text for t in sw["tokens"]) or any("VID_" + v in inst for v in sw["vids"])


def _rd_answered(status, sw):
    """A fingerprint-scanner RD service of this make answered on its local port: it is installed and running, whatever
    the installed-programs list says. (Safety net so a working scanner is never reported as 'not installed'.)"""
    if sw["key"] != "morpho_rd":
        return False
    return any(any(t in str(r.get("info") or "").lower() for t in sw["tokens"])
               for r in (status.get("rd") or []) if isinstance(r, dict))


def _software_inventory(dev, status, ctx):
    """What the server needs to judge this device's vendor software: facts only (installed / version / open / crashes).
    None when the Windows query did not answer or no software is watched for this device."""
    programs = ctx["evidence"].get("software")
    if programs is None:
        return None
    now = ctx["now"]
    out = []
    for p in programs:
        sw = SOFTWARE_BY_KEY.get(p.get("key"))
        if not sw or dev not in sw_devices(sw):
            continue
        crashes = [c for c in p.get("crashes", []) if c.get("t")]
        last = max((c["t"] for c in crashes), default=None)
        answered = _rd_answered(status, sw)
        installed = bool(p.get("installed")) or answered
        has_state = bool(p.get("process") or sw.get("service"))
        out.append({"key": sw["key"], "name": sw["name"], "installed": installed,
                    "version": p.get("version") or "",
                    "source": p.get("source") or ("RD service answered" if answered and not p.get("installed") else ""),
                    "running": (bool(p.get("running")) or answered) if has_state else None,
                    "expected": _is_expected(sw, status, ctx),
                    "crashes_7d": len(crashes), "crashes_24h": sum(1 for c in crashes if c["t"] >= now - timedelta(hours=24)),
                    "last_crash_at": _iso(last) if last else None})
    return out or None


def _not_connected(dev, ctx):
    hist, now = ctx["history"], ctx["now"]
    last = hist.last_present(dev)
    recently = bool(last and last >= now - timedelta(days=7))
    ev = [f"The {LABEL[dev]} is not detected right now"]
    ev.append(f"It was last detected {_ago(last, now)}" if last else "The agent has never detected it on this PC")
    f = finding(
        "NOT_CONNECTED", dev, "NOT_CONNECTED", f"The {LABEL[dev]} is not detected",
        f"Windows does not list the {LABEL[dev]} as connected.",
        "It is unplugged, switched off, or not getting power/connection (cable, port or - if it keeps happening - the device)."
        if recently else "It has not been connected to this PC while the agent has been watching.",
        "confirmed", ev,
        ["Check the device is switched on and its cable is firmly connected at both ends.",
         "Try a different USB port directly on the PC (not a hub).",
         "If it disappears again and again, the agent will flag a suspected cable/port/hardware fault with evidence."]
        if recently else
        ["If this CSP has a " + LABEL[dev] + ", connect it. If it does not use one, no action is needed (clear the selection on the agent page)."],
        blocks=True, category="connection")
    f["was_recently_present"] = recently
    if dev == "printer":
        f["min_severity"] = "medium"            # a configured passbook printer that Windows cannot see cannot print a passbook
    flaps = hist.flaps(dev, now)
    return [f] + ([_flap_finding(dev, flaps, FLAP_HOURS)] if flaps >= FLAP_THRESHOLD else [])


# ---------------------------------------------------------------------------
# per-device diagnosis + whole-CSP aggregation
# ---------------------------------------------------------------------------
def diagnose_device(dev, status, ctx):
    now, hist, ev = ctx["now"], ctx["history"], ctx["evidence"]
    impact = impact_map.describe(dev, ctx["impact"])
    checked = ["Whether Windows lists the device (present / not present)"]
    if not status.get("configured"):
        return {"health_state": "NOT_SET_UP", "severity": "none", "summary": "Not set up on this PC",
                "findings": [], "notes": [], "checked": [], "not_checked": [], "impact": impact,
                "last_healthy_at": _iso(hist.last_healthy(dev)) if hist.last_healthy(dev) else None,
                "verification": None}
    present = bool(status.get("present"))
    hist.observe(dev, present, now)
    findings, notes = ([], []) if present else (_not_connected(dev, ctx), [])
    if present:
        findings, notes = _device_rules(dev, status, ctx)
        checked.append("Windows device status and error code")
        if ev.get("drivers") is not None:
            checked.append("Driver version and digital signature")
        if dev in ("biometric", "microatm", "printer") and ev.get("services") is not None:
            checked.append("Vendor / system services (running state and start mode)")
        if ev.get("events") is not None and dev in ("biometric", "microatm"):
            checked.append("Windows service-crash events in the last 24 hours")
        if dev == "biometric":
            checked.append("The scanner's RD service (local status request - never a fingerprint capture)")
        if dev == "printer" and ev.get("printers") is not None:
            checked.append("The printer's own error state (paper, jam, door, offline) and its print queue")
        if dev == "printer" and ev.get("print_errors") is not None:
            checked.append("Windows print-failure events of the last 24 hours (PrintService log)")
        if dev == "printer" and (ev.get("passbook_log") or {}).get("found"):
            checked.append("The passbook printing program's own log (what it recorded in the last 24 hours: port, jam, paper, print failures)")
        if dev == "gps":
            checked.append("Whether the dongle is sending GPS data (read-only)")
        checked.append("Disconnect history (the agent's own observations)")
    not_checked = list(NOT_CHECKED.get(dev, []))
    for source, text in (("drivers", "Driver details (the Windows driver query did not answer)"),
                         ("services", "Service state (the Windows service query did not answer)"),
                         ("events", "Windows event log (could not be read)")):
        if present and ev.get(source) is None and dev in ("biometric", "microatm", "printer"):
            not_checked.append(text)

    rapid = _rapid_disconnect_finding(dev, (ctx.get("usb") or {}).get(dev),
                                      correlation=_correlate_disconnects(dev, (ctx.get("usb") or {}).get(dev), status, ctx))
    if rapid:
        # the fast watcher saw what a 5-minute snapshot cannot: replace the snapshot's guess with the real pattern
        findings = [f for f in findings if f["code"] not in ("REPEATED_DISCONNECTS", "NOT_CONNECTED")] + [rapid]
    if (ctx.get("usb") or {}).get(dev) is not None:
        checked.append("Disconnects between checks (device presence watched twice a second, read-only)")

    if dev in ("microatm", "printer"):
        sw_findings, sw_notes, sw_checked = _software_findings(ctx, dev)
        findings = list(findings) + sw_findings
        notes = list(notes) + sw_notes
        checked += sw_checked

    for f in findings:
        f["severity"] = severity_for(f, impact)
        floor = f.pop("min_severity", None)
        if floor in SEVERITY_ORDER and SEVERITY_ORDER[floor] < SEVERITY_ORDER[f["severity"]]:
            f["severity"] = floor                            # e.g. a crashed banking program is never just "low"
        f.pop("was_recently_present", None)
    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]],
                                 STATE_PRIORITY.index(f["state"]) if f["state"] in STATE_PRIORITY else 99))
    top = findings[0] if findings else None
    if top:
        health_state, severity, summary = top["state"], top["severity"], top["title"]
    elif status.get("verified") is False:
        health_state, severity = "UNVERIFIED", "low"
        summary = "No problem found, but the device identity is not confirmed (use Find my device)"
    else:
        health_state, severity = "HEALTHY", "none"
        summary = "No problem found by the checks listed below"
        hist.mark_healthy(dev, now)
    recovered = hist.reconcile(dev, [f["code"] for f in findings], now)
    verification = None
    if findings:
        verification = {"status": "pending", "note": "Re-checked automatically every 5 minutes; "
                                                     "this closes by itself when the cause is fixed."}
    elif recovered:
        verification = {"status": "recovery_verified", "at": recovered[-1]["t"],
                        "codes": sorted({r["code"] for r in recovered}),
                        "note": "The earlier problem is gone and the latest checks pass."}
    last_ok = hist.last_healthy(dev)
    software = _software_inventory(dev, status, ctx)
    if software is not None:
        checked.append(f"Which {LABEL[dev]} software is installed and its version (read-only)")
    result = {"health_state": health_state, "severity": severity, "summary": summary,
            "findings": findings[:8], "notes": [_clip(n, 220) for n in notes][:6],
            "checked": checked, "not_checked": not_checked, "impact": impact,
            "last_healthy_at": _iso(last_ok) if last_ok else None, "verification": verification,
            "actions_taken": hist.actions(dev)[-5:]}
    if software is not None:
        result["software"] = software
    if dev == "printer" and present:
        try:
            result["facts"] = printer_facts(status, ctx)
        except Exception:
            pass
    return result


def analyze(health, cfg, functional=None, history=None, evidence=None, impact=None, now=None, usb=None):
    """The whole diagnosis: {device: {...}}. Never raises. `usb` = the fast watcher's counts (tests pass their own)."""
    now = now or _now()
    if usb is None:
        try:
            usb_watch.watcher.update_from_health(health)
            usb = usb_watch.watcher.all_stats()
        except Exception:
            usb = {}
    history = history or History()
    try:
        evidence = evidence if evidence is not None else collect()
    except Exception:
        evidence = {"services": None, "drivers": None, "events": None, "printers": None, "jobs": None, "software": None,
                    "print_errors": None, "passbook_log": None}
    impact = impact or impact_map.load()
    functional = functional or {}
    if functional.get("ran") and cfg is not None:
        try:
            history.record_test_print(bool(functional.get("ok")), now)
        except Exception:
            pass
    ctx = {"evidence": evidence, "history": history, "now": now, "cfg": cfg or {}, "usb": usb or {},
           "software": health.get("software") or {}, "functional": functional, "impact": impact}
    result = {}
    for dev in DEVICES:
        try:
            result[dev] = diagnose_device(dev, health.get(dev) or {}, ctx)
        except Exception as e:                                # a rule bug must never break reporting
            result[dev] = {"health_state": "DIAGNOSIS_REQUIRED", "severity": "low",
                           "summary": "The diagnosis could not be completed", "findings": [], "notes": [str(e)[:160]],
                           "checked": [], "not_checked": [], "impact": impact_map.describe(dev, impact),
                           "last_healthy_at": None, "verification": None}
    # several confirmed, workflow-blocking failures at one CSP -> the whole operation is at risk
    blocked = [d for d, r in result.items() if r["severity"] == "high"
               and any(f["blocks"] and f["confidence"] == "confirmed" for f in r["findings"])]
    if len(blocked) >= 2:
        for d in blocked:
            result[d]["severity"] = "critical"
            for f in result[d]["findings"]:
                if f["severity"] == "high":
                    f["severity"] = "critical"
            result[d]["summary"] += " (several services are down at this CSP)"
    try:                                         # remember what happened to each problem (records only; changes nothing)
        outcomes.for_history(history).observe(result, now)
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# operator-approved remediation (never automatic, never looped)
# ---------------------------------------------------------------------------
_SERVICE_NAME = re.compile(r"^[A-Za-z0-9_.\- ]{1,80}$")


def start_service(service, diagnosis, history=None, now=None, runner=None):
    """Start ONE Windows service, only if the current diagnosis proposes exactly
    that fix, and only once per cooldown after a failure. The operator's click is
    the approval. Returns {"ok", "message", "needs_admin"}."""
    history = history or History()
    now = now or _now()
    runner = runner or _run_start
    if not _SERVICE_NAME.match(service or ""):
        return {"ok": False, "message": "That is not a valid service name."}
    target, dev = None, None
    for d, r in (diagnosis or {}).items():
        for f in r.get("findings", []):
            fix = f.get("auto_fix") or {}
            if fix.get("type") == "start_service" and fix.get("service") == service:
                target, dev = f, d
    if not target:
        for d in DEVICES:                      # a failed attempt withdraws the offer - say so, don't just refuse
            tried = history.recent_failed_action(d, "start_service", service, now)
            if tried:
                return {"ok": False, "message": f"A start was already tried {_ago(_parse_time(tried['t']), now)} and failed "
                                                f"({tried.get('result')}). It is not retried automatically - the cause needs to be "
                                                "found (see the steps shown)."}
        return {"ok": False, "message": "The current diagnosis does not propose starting that service, so nothing was changed."}
    tried = history.recent_failed_action(dev, "start_service", service, now)
    if tried:
        return {"ok": False, "message": f"A start was already tried {_ago(_parse_time(tried['t']), now)} and failed ({tried.get('result')}). "
                                        "It is not retried automatically - the cause needs to be found (see the steps shown)."}
    ok, detail = runner(service)
    history.record_action(dev, "start_service", service, "ok" if ok else _clip(detail, 160), now)
    try:
        outcomes.for_history(history).record_action(dev, target.get("code"), "start_service", service, "ok" if ok else "failed", now)
    except Exception:
        pass
    reset_cache()                    # the next check must see the NEW state, not a cached "stopped"
    deep_checks.clear_cache()
    if ok:
        return {"ok": True, "message": f"'{service}' is now running. The agent will re-check and confirm recovery."}
    needs_admin = bool(re.search(r"access.*denied|requires elevation|permission|privilege", detail or "", re.I))
    return {"ok": False, "needs_admin": needs_admin,
            "message": ("Windows refused: Administrator rights are needed. Start it yourself: Win+R -> services.msc -> right-click the service -> Start."
                        if needs_admin else f"The service did not start: {_clip(detail, 200)}")}


def _run_start(service):
    script = (f"try {{ Start-Service -Name '{service}' -ErrorAction Stop; Start-Sleep -Seconds 2; "
              f"$s=(Get-Service -Name '{service}').Status; Write-Output \"STATUS:$s\" }} "
              "catch { Write-Output ('ERROR:' + $_.Exception.Message) }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=45,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
        if out.startswith("STATUS:Running"):
            return True, ""
        return False, out.replace("ERROR:", "", 1) or (r.stderr or "no response")
    except Exception as e:
        return False, str(e)
