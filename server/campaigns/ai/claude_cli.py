"""The Claude Code command line as a model call, for the LOCAL evaluation tool only (tools/run_ai_eval.py --claude-cli).

Why it is not a provider: a signed-in `claude` belongs to one person's subscription. Anthropic's terms allow that for your own
interactive or developer use, not for a service answering other people's requests. So nothing in the web app can select this: the
dashboard never imports it, `drafting.provider()` does not know it, and it is handed to `drafting.generate()` only as the `client`
argument by the evaluation script on a developer's own PC. The evaluation set is 56 fixed synthetic cases, with no operator data.

The object imitates just enough of the Anthropic client (`client.beta.messages.create(...)`) for drafting.generate() to run unchanged, so
the same prompts, privacy checks, validation and graders apply. The prompt goes in through stdin (not the command line), and the command
runs in an empty temporary folder so no project instruction file is picked up.
"""
import json
import os
import shutil
import subprocess
import tempfile
from types import SimpleNamespace

from . import nvidia

DEFAULT_TIMEOUT = 240
MODEL_LABEL = "claude-cli (the CLI's default model)"


# Class names matter: drafting._friendly() turns them into safe messages for the page.
class AuthenticationError(Exception):
    pass


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class APIStatusError(Exception):
    pass


def _result_object(stdout):
    """`claude -p --output-format json` prints one JSON object (older/newer versions may print a list of events). -> dict or None."""
    try:
        data = json.loads(stdout)
    except ValueError:
        return None
    if isinstance(data, list):
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), None)
    return data if isinstance(data, dict) else None


class CliClient:
    def __init__(self, exe=None, timeout=DEFAULT_TIMEOUT, model=None, run=None):
        self.exe = exe or shutil.which("claude")
        self.timeout = timeout
        self.model = model or os.environ.get("CAMPAIGN_AI_CLI_MODEL") or None
        self._run = run or subprocess.run
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def complete(self, prompt):
        """Send one prompt through the CLI. -> (text, usage dict). Raises the error classes above."""
        if not self.exe:
            raise APIConnectionError("the claude command was not found")
        cmd = [self.exe, "-p", "--output-format", "json"] + (["--model", self.model] if self.model else [])
        with tempfile.TemporaryDirectory() as cwd:
            try:
                proc = self._run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=self.timeout, cwd=cwd)
            except subprocess.TimeoutExpired:
                raise APITimeoutError("timeout")
            except OSError:
                raise APIConnectionError("could not start the claude command")
        data = _result_object(proc.stdout or "")
        result = (data or {}).get("result") if data else (proc.stdout or "").strip()
        failed = bool(data and data.get("is_error")) or (proc.returncode != 0 and not result)
        if failed:
            detail = " ".join(str(result or proc.stderr or "").split())[:200]
            if any(w in detail.lower() for w in ("authenticate", "login", "oauth", "expired")):
                raise AuthenticationError("not signed in: " + detail)
            raise APIStatusError("the claude command reported an error: " + (detail or "no message") + f" (exit code {proc.returncode})")
        return str(result or ""), ((data or {}).get("usage") or {}), (data or {}).get("session_id")

    def create(self, *, model=None, max_tokens=None, system="", messages=(), **_ignored):
        """Same call shape as anthropic's messages.create(); extra arguments (effort, schema, betas) are ignored: the JSON-only instruction is
        added to the prompt instead. Returns an Anthropic-shaped response."""
        user = "\n\n".join(m["content"] for m in messages if m.get("role") == "user")
        text, usage, session = self.complete(f"{system}{nvidia.JSON_INSTRUCTION}\n\n{user}")
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=nvidia.extract_json_text(text))],
            usage=SimpleNamespace(input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                                  cache_read_input_tokens=usage.get("cache_read_input_tokens"), iterations=None),
            stop_reason="end_turn", model=MODEL_LABEL, _request_id=session)
