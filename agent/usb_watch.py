"""Fast, lightweight watch for devices that keep disconnecting and reconnecting.

Why: the full check runs every few minutes, so a device that drops off for a second every few seconds (a field case: a
passbook printer reconnecting every ~5 s) is "connected" at almost every check and looks healthy.

How: a background thread asks Windows twice a second whether each CONFIRMED device (its device instance ID, taken from
the normal check) is present, using one direct call to the Windows device manager API (cfgmgr32 CM_Locate_DevNodeW) -
no PowerShell, no new process, microseconds per call. Only CHANGES are kept, for 24 hours, in memory.

Read-only: nothing on the PC is changed. Also reads, once an hour, whether Windows' "USB selective suspend" power
setting is on (a common cause of USB devices dropping off), with powercfg's read-only query.
"""
import collections
import ctypes
import logging
import re
import subprocess
import sys
import threading
import time

log = logging.getLogger("csp_agent.usb_watch")

POLL_SECONDS = 0.5
KEEP_SECONDS = 24 * 3600
MAX_EVENTS = 5000
CR_SUCCESS, CR_NO_SUCH_DEVNODE = 0x00, 0x0D
_WATCHED = ("printer", "microatm", "biometric", "gps")
_INSTANCE_OK = re.compile(r"^[A-Za-z0-9_\\&.#{}\- ]{4,200}$")


def _locate(instance):
    """True = present, False = not present, None = could not tell (not Windows / API error)."""
    if sys.platform != "win32":
        return None
    try:
        devinst = ctypes.c_ulong(0)
        r = ctypes.windll.cfgmgr32.CM_Locate_DevNodeW(ctypes.byref(devinst), ctypes.c_wchar_p(instance), 0)
    except Exception:
        return None
    if r == CR_SUCCESS:
        return True
    if r == CR_NO_SUCH_DEVNODE:
        return False
    return None


class Watcher:
    def __init__(self, locate=_locate, clock=time.time):
        self._locate, self._clock = locate, clock
        self._lock = threading.Lock()
        self._targets, self._state, self._since = {}, {}, {}
        self._events = {}                      # dev -> deque[(t, present)]
        self._thread, self._stop = None, threading.Event()

    # ------------------------------------------------------------------ targets
    def set_target(self, dev, instance):
        instance = str(instance or "").strip()
        if dev not in _WATCHED or not _INSTANCE_OK.match(instance):
            return
        with self._lock:
            if self._targets.get(dev) == instance:
                return
            self._targets[dev] = instance             # a different device: start counting afresh
            self._state.pop(dev, None)
            self._events[dev] = collections.deque(maxlen=MAX_EVENTS)
            self._since[dev] = self._clock()

    def update_from_health(self, health):
        """Take each device's instance ID from the normal check. A device that is absent at that moment keeps its
        previous target (that is exactly when the watcher matters)."""
        for dev in _WATCHED:
            d = (health or {}).get(dev) or {}
            if not (d.get("configured") and d.get("present")):
                continue
            inst = (d.get("_row") or {}).get("instance") or (d.get("usb") or {}).get("instance")
            if inst:
                self.set_target(dev, inst)

    # ------------------------------------------------------------------ polling
    def poll_once(self):
        with self._lock:
            targets = dict(self._targets)
        now = self._clock()
        for dev, inst in targets.items():
            present = self._locate(inst)
            if present is None:
                continue
            with self._lock:
                if self._targets.get(dev) != inst:
                    continue
                prev = self._state.get(dev)
                if prev is not None and prev != present:
                    ev = self._events.setdefault(dev, collections.deque(maxlen=MAX_EVENTS))
                    ev.append((now, present))
                    while ev and ev[0][0] < now - KEEP_SECONDS:
                        ev.popleft()
                self._state[dev] = present

    def _run(self):
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.poll_once()
            except Exception:                  # never let the watcher die or spam
                log.debug("usb watch poll failed", exc_info=True)

    def start(self):
        if sys.platform != "win32" or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="csp-agent-usb-watch")
        self._thread.start()

    def stop(self):
        self._stop.set()

    # ------------------------------------------------------------------ results
    def stats(self, dev, now=None):
        """{drops_10m, drops_1h, drops_24h, shortest_gap_s, last_drop_at, watching_for_s, present_now} or None."""
        now = now or self._clock()
        with self._lock:
            if dev not in self._targets:
                return None
            drops = [t for t, present in self._events.get(dev, ()) if not present]
            since = self._since.get(dev, now)
            present_now = self._state.get(dev)
        recent = [t for t in drops if t >= now - 3600]
        gaps = [b - a for a, b in zip(recent, recent[1:])]
        return {"drops_10m": sum(1 for t in drops if t >= now - 600), "drops_1h": len(recent),
                "drops_24h": len(drops), "shortest_gap_s": round(min(gaps), 1) if gaps else None,
                "last_drop_at": max(drops) if drops else None, "watching_for_s": int(now - since),
                "drop_times": recent[-300:],             # epoch seconds, for comparing with Windows' error records
                "present_now": present_now}

    def all_stats(self, now=None):
        return {dev: s for dev in _WATCHED for s in [self.stats(dev, now)] if s}


watcher = Watcher()


def start():
    watcher.start()


# ------------------------------------------------------------------ USB selective suspend (read-only)
_SUSPEND_CACHE = {"t": 0.0, "value": None}
_USB_SUBGROUP = "2a737441-1930-4402-8d77-b2bebba308a3"
_SELECTIVE_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"


def parse_powercfg(text):
    """'Current AC Power Setting Index: 0x00000001' -> {'ac': True, 'dc': ...}; None if not found."""
    out = {}
    for which, key in (("AC", "ac"), ("DC", "dc")):
        m = re.search(r"Current %s Power Setting Index:\s*0x([0-9a-fA-F]+)" % which, text or "")
        if m:
            out[key] = int(m.group(1), 16) == 1
    return out or None


def selective_suspend(runner=None, now=None):
    """Whether Windows may power down idle USB devices ({'ac': bool, 'dc': bool}), cached for an hour; None = unknown."""
    now = now or time.time()
    if runner is None and now - _SUSPEND_CACHE["t"] < 3600:
        return _SUSPEND_CACHE["value"]
    try:
        if runner is not None:
            text = runner()
        elif sys.platform == "win32":
            text = subprocess.run(["powercfg", "/q", "SCHEME_CURRENT", _USB_SUBGROUP, _SELECTIVE_SUSPEND],
                                  capture_output=True, text=True, timeout=10,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        else:
            text = ""
        value = parse_powercfg(text)
    except Exception:
        value = None
    if runner is None:
        _SUSPEND_CACHE.update(t=now, value=value)
    return value
