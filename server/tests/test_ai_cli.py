"""The Claude Code command as the model call for the LOCAL evaluation tool only. The command itself is always a fake here: nothing is run."""
import json
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from campaigns.ai import claude_cli, drafting, evals, knowledge, telemetry
from tests.test_ai import GOOD, AiCase


class FakeRun:
    """Stands in for subprocess.run: records how it was called and returns canned output."""
    def __init__(self, stdout=None, returncode=0, stderr="", error=None):
        self.calls, self.stdout, self.returncode, self.stderr, self.error = [], stdout, returncode, stderr, error

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.error:
            raise self.error
        out = self.stdout if self.stdout is not None else json.dumps({"type": "result", "is_error": False, "result": json.dumps(GOOD),
                                                                      "usage": {"input_tokens": 800, "output_tokens": 120}, "session_id": "s1"})
        return SimpleNamespace(stdout=out, stderr=self.stderr, returncode=self.returncode)


def client(**kw):
    return claude_cli.CliClient(exe="claude-test", run=FakeRun(**kw))


class ThroughTheDraftingCode(AiCase):
    def test_a_draft_is_produced_with_the_same_prompt_and_checks(self):
        c = client()
        out, _ = self.gen(client=c)
        self.assertIn("Happy", out["subject"])
        self.assertEqual(out["served_by"], claude_cli.MODEL_LABEL)
        cmd, kw = c._run.calls[0]
        self.assertEqual(cmd, ["claude-test", "-p", "--output-format", "json"])
        self.assertIn(knowledge.SYSTEM_PROMPT[:60], kw["input"])                  # the system prompt reaches the model, through stdin
        self.assertIn("ONLY one JSON object", kw["input"])
        self.assertNotIn(kw["input"][:80], " ".join(cmd))                          # never on the command line
        self.assertNotEqual(os.path.abspath(kw["cwd"]), os.path.abspath(os.getcwd()))    # an empty temporary folder, not the project
        self.assertEqual(out["input_tokens"], 800)

    def test_fenced_and_list_shaped_replies_are_understood(self):
        fenced = json.dumps({"is_error": False, "result": "```json\n" + json.dumps(GOOD) + "\n```"})
        self.assertIn("Happy", self.gen(client=client(stdout=fenced))[0]["subject"])
        events = json.dumps([{"type": "system"}, {"type": "result", "is_error": False, "result": json.dumps(GOOD)}])
        self.assertIn("Happy", self.gen(client=client(stdout=events))[0]["subject"])

    def test_not_signed_in_is_a_safe_message_and_is_recorded(self):
        bad = json.dumps({"type": "result", "is_error": True, "result": "Failed to authenticate: OAuth session expired"})
        with self.assertRaises(drafting.DraftError) as ctx:
            self.gen(client=client(stdout=bad, returncode=1))
        self.assertIn("rejected", str(ctx.exception))
        self.assertNotIn("OAuth", str(ctx.exception))                              # the raw message is not shown
        self.assertEqual(self.conn.execute("SELECT status FROM ai_generations ORDER BY id DESC LIMIT 1").fetchone()[0], "error")

    def test_a_timeout_and_a_missing_command_fail_cleanly(self):
        with self.assertRaises(drafting.DraftError) as ctx:
            self.gen(client=client(error=subprocess.TimeoutExpired("claude", 1)))
        self.assertIn("too long", str(ctx.exception))
        with self.assertRaises(drafting.DraftError) as ctx:
            self.gen(client=_no_exe())
        self.assertIn("could not reach", str(ctx.exception))

    def test_unusable_text_is_an_invalid_output_not_a_crash(self):
        with self.assertRaises(drafting.DraftError):
            self.gen(client=client(stdout=json.dumps({"is_error": False, "result": "Sorry, I can't do that."})))
        self.assertEqual(self.conn.execute("SELECT status FROM ai_generations ORDER BY id DESC LIMIT 1").fetchone()[0], "invalid_output")


def _no_exe():
    with mock.patch("campaigns.ai.claude_cli.shutil.which", return_value=None):
        return claude_cli.CliClient(run=FakeRun())


class Guards(unittest.TestCase):
    def test_a_chosen_model_is_passed_on(self):
        c = claude_cli.CliClient(exe="claude-test", model="some-model", run=FakeRun())
        c.create(system="s", messages=[{"role": "user", "content": "u"}])
        self.assertEqual(c._run.calls[0][0][-2:], ["--model", "some-model"])

    def test_the_web_app_cannot_select_it(self):
        with mock.patch.dict(os.environ, {"CAMPAIGN_AI_PROVIDER": "claude-cli"}):
            self.assertEqual(drafting.provider(), "anthropic")                        # unknown values fall back to the API-key provider
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("campaigns/ai/drafting.py", "routes_ai.py", "routes_campaigns.py", "app.py"):
            with open(os.path.join(here, name), encoding="utf-8") as fh:
                self.assertNotIn("claude_cli", fh.read(), name)

    def test_the_evaluation_run_can_be_limited_and_labelled(self):
        import db
        from tests.helpers import make_test_app
        app, path = make_test_app()
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        conn = db.get_connection()
        self.addCleanup(conn.close)
        summary = evals.run(conn, "live", evals.offline_draft, model_label=claude_cli.MODEL_LABEL, limit=2)
        self.assertEqual(summary["total"], 2)
        row = conn.execute("SELECT model, cases_total FROM ai_eval_runs ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((row["model"], row["cases_total"]), (claude_cli.MODEL_LABEL, 2))


if __name__ == "__main__":
    unittest.main()
