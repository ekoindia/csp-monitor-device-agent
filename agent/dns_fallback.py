"""Reach the server even when the internet provider's DNS gives a wrong address.

Field case: on Jio connections the provider's DNS answers indev.eko.in with a Jio-owned
address (49.44.79.236) instead of the real server, so every request from the agent and
the setup wizard times out ("Could not reach the server"). Changing the PC's DNS by hand
fixes it, but needs administrator rights on every PC.

install() wraps socket.getaddrinfo for this process only - nothing on the PC is changed.
For a server host name it first asks public DNS-over-HTTPS resolvers (Cloudflare 1.1.1.1,
Google 8.8.8.8) and connects to the address they give; if they cannot be reached it falls
back to the normal Windows lookup. Security is unchanged: requests still checks the
server's TLS certificate against the host NAME, so a wrong address can never pass as the
server. Answers are cached for their TTL (at least 5 min, at most 1 h).
"""
import ipaddress
import logging
import socket
import threading
import time

log = logging.getLogger("csp_agent.dns")

# Queried by IP address, so they work even when the PC's own DNS is wrong.
RESOLVERS = (
    "https://1.1.1.1/dns-query?name={name}&type=A",
    "https://8.8.8.8/resolve?name={name}&type=A",
)
TIMEOUT = 4
MIN_TTL, MAX_TTL = 300, 3600
_LOCAL = {"localhost", "localhost.localdomain"}

_lock = threading.Lock()
_cache = {}                       # host -> (expires_at, [ip, ...])
_original_getaddrinfo = None


def _is_literal(host):
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _wants_fallback(host):
    if not host or not isinstance(host, str):
        return False
    h = host.lower().rstrip(".")
    return h not in _LOCAL and not _is_literal(h) and "." in h


def _fetch(url):
    import requests             # its own CA bundle (certifi): Python's Windows store can lack the resolvers' CA
    r = requests.get(url, headers={"accept": "application/dns-json"}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def lookup(host, fetch=None):
    """Public-DNS A records for host as [ip, ...] (cached), or [] when no resolver answered."""
    host = host.lower().rstrip(".")
    now = time.time()
    with _lock:
        hit = _cache.get(host)
        if hit and hit[0] > now:
            return list(hit[1])
    fetch = fetch or _fetch
    for template in RESOLVERS:
        try:
            data = fetch(template.format(name=host))
        except Exception as e:                       # resolver blocked/unreachable: try the next one
            log.debug("DNS-over-HTTPS %s failed: %s", template.split("/")[2], e)
            continue
        answers = [a for a in data.get("Answer") or [] if a.get("type") == 1]
        ips = [a["data"] for a in answers if _is_literal(str(a.get("data", "")))]
        if ips:
            ttl = min([int(a.get("TTL", MIN_TTL)) for a in answers] or [MIN_TTL])
            with _lock:
                _cache[host] = (now + max(MIN_TTL, min(MAX_TTL, ttl)), ips)
            return ips
    return []


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if _wants_fallback(host) and family in (0, socket.AF_INET, socket.AF_UNSPEC):
        ips = lookup(host)
        if ips:
            out = []
            for ip in ips:
                out += _original_getaddrinfo(ip, port, socket.AF_INET, type, proto, flags)
            if out:
                return out
    return _original_getaddrinfo(host, port, family, type, proto, flags)


def install():
    """Idempotent; affects only this Python process."""
    global _original_getaddrinfo
    with _lock:
        if _original_getaddrinfo is None:
            _original_getaddrinfo = socket.getaddrinfo
            socket.getaddrinfo = _getaddrinfo


def uninstall():
    global _original_getaddrinfo
    with _lock:
        if _original_getaddrinfo is not None:
            socket.getaddrinfo = _original_getaddrinfo
            _original_getaddrinfo = None
        _cache.clear()
