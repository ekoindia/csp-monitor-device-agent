"""Client for Eko's internal WhatsApp Bulk Sender (https://indev.eko.in/whatsapp), Meta's Cloud API underneath.

Calls the platform's hosted MCP endpoint (JSON-RPC "tools/call" over HTTP). The platform's shared API key is held by that
hosted server, so it is never stored on this one. Only a handful of tools are used: smart_send_from_messages (send),
get_delivery_status and get_incoming_messages (read).

Nothing is sent unless GROWTH_WHATSAPP_MODE=live on the server - see live_enabled(). Read calls work in either mode.
"""
import json
import os
import urllib.error
import urllib.request

DEFAULT_URL = "https://indev.eko.in/whatsapp/mcp"
# A send to a few hundred numbers is one call that the platform answers only after it has sent them all: 159 took longer
# than 2 minutes once, the answer was lost, and the dashboard thought nothing was sent. So wait longer - and the caller
# still treats a lost answer as "check needed", never as "not sent".
TIMEOUT_SECONDS = 600


class PlatformError(RuntimeError):
    """The platform could not be reached or refused the call. The message is safe to show on the page."""


def url() -> str:
    return (os.environ.get("WABS_MCP_URL") or DEFAULT_URL).strip()


def live_enabled() -> bool:
    return (os.environ.get("GROWTH_WHATSAPP_MODE") or "dry").strip().lower() == "live"


def _parse(raw: bytes) -> dict:
    """The endpoint answers plain JSON or a server-sent-event stream ("data: {...}" lines). -> the JSON-RPC reply."""
    text = raw.decode("utf-8", "replace").strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:") and line[5:].strip().startswith("{"):
            return json.loads(line[5:].strip())
    raise PlatformError("The WhatsApp platform sent an answer that could not be read.")


def call_tool(name: str, arguments: dict) -> dict:
    """One tool call. -> the tool's result as a dict (its JSON text content, or structured content)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode("utf-8")
    req = urllib.request.Request(url(), data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            reply = _parse(resp.read())
    except urllib.error.HTTPError as err:
        raise PlatformError(f"The WhatsApp platform answered HTTP {err.code}.") from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise PlatformError(f"The WhatsApp platform could not be reached ({err.__class__.__name__}).") from err
    if "error" in reply:
        raise PlatformError("The WhatsApp platform refused the call: " + str(reply["error"].get("message") or reply["error"])[:300])
    result = reply.get("result") or {}
    if result.get("structuredContent"):
        out = result["structuredContent"]
        return out.get("result", out) if isinstance(out, dict) and set(out) == {"result"} else out
    texts = [c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text"]
    if result.get("isError"):
        raise PlatformError("The WhatsApp platform reported an error: " + "\n".join(texts)[:300])
    # A list result (send history, incoming messages, delivery rows) arrives as one JSON object PER content item.
    items = []
    for t in texts:
        try:
            items.append(json.loads(t))
        except ValueError:
            items.append({"text": t})
    if not items:
        return {}
    return items[0] if len(items) == 1 else {"items": items}


def send_messages(contacts: list, source_name: str, *, category: str = "MARKETING", language: str = "hi") -> dict:
    """Send each contact its own already-written `message` to its `phone`. Live only - the caller must check
    live_enabled() and have the person's confirmation first. The platform derives and gets approval for the template
    itself; an identical repeat call while Meta reviews it just reports "pending", and sends once approved."""
    if not live_enabled():
        raise PlatformError("WhatsApp sending is switched off on this server (GROWTH_WHATSAPP_MODE is not 'live').")
    return call_tool("smart_send_from_messages", {
        "contacts": contacts, "message_column": "message", "phone_column": "phone",
        "category": category, "language": language, "source_name": source_name})


def send_history() -> dict:
    """Every past send on the account (one item per send: sheet_name, job_id, sent/failed counts, timestamp)."""
    return call_tool("get_send_history", {})


def delivery_status(job_id: str) -> dict:
    return call_tool("get_delivery_status", {"job_id": job_id})


def incoming_messages(phone: str = None) -> dict:
    return call_tool("get_incoming_messages", {"phone": phone} if phone else {})
