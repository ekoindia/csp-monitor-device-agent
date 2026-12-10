"""ADMIN TOOL - runs the AI drafting assistant's golden test set and records the result for the "AI quality" page.

    python tools/run_ai_eval.py                       free: deterministic stand-in, checks the graders and the harness
    python tools/run_ai_eval.py --live --yes-spend    calls the real model once per case (56 calls, costs real money; needs ANTHROPIC_API_KEY)
    python tools/run_ai_eval.py --live --claude-cli   uses the Claude Code command signed in on THIS PC instead of an API key (developer use only;
                                                      add --limit 2 to try two cases first). Never run it on the server.

Run it on the server (inside the container: docker compose exec csp-heartbeat-v2 python /app/tools/run_ai_eval.py ...) so the
result lands in the live database. Live drafts are generated against a throw-away database, so they never appear as real drafts.
"""
import argparse
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="call the real model")
    ap.add_argument("--yes-spend", action="store_true", help="confirm you accept the cost of a live run")
    ap.add_argument("--claude-cli", action="store_true", help="call the signed-in `claude` command instead of the API (this PC only)")
    ap.add_argument("--limit", type=int, default=None, help="run only the first N cases")
    args = ap.parse_args(argv)

    import db
    from campaigns.ai import drafting, evals

    if args.live:
        cli_client = None
        if args.claude_cli:
            if os.path.exists("/.dockerenv"):
                ap.error("--claude-cli is for a developer's own PC only; a signed-in personal login must never be used on the server")
            from campaigns.ai import claude_cli
            cli_client = claude_cli.CliClient()
            if not cli_client.exe:
                ap.error("the claude command was not found; install it and sign in first (claude auth login)")
        else:
            if not args.yes_spend:
                ap.error("a live run makes one paid model call per case; add --yes-spend to confirm")
            if not drafting.enabled():
                ap.error("AI drafting is not configured (ANTHROPIC_API_KEY is not set)")
        real_path = db.db_path()
        scratch = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        scratch.close()
        os.environ["CSP_MONITOR_DB_PATH"] = scratch.name
        db.setup()
        scratch_conn = db.get_connection()

        def draft(case):
            out = drafting.generate(scratch_conn, {"occasion": case["occasion"], "devices": case["devices"], "audience_match": "any",
                                                   "include_dormant": False}, "", [], "eval", client=cli_client)
            return out["subject"], out["body"]
        os.environ["CSP_MONITOR_DB_PATH"] = real_path
        conn = db.get_connection()
        try:
            summary = evals.run(conn, "live", draft, model_label=claude_cli.MODEL_LABEL if args.claude_cli else None, limit=args.limit)
        finally:
            scratch_conn.close()
            conn.close()
            try:
                os.remove(scratch.name)
            except OSError:
                pass
    else:
        conn = db.get_connection()
        summary = evals.run(conn, "offline", limit=args.limit)
        conn.close()
    print("%d of %d cases passed" % (summary["passed"], summary["total"]))
    for f in summary["failed"]:
        print("  FAILED", f["id"], f["failed"])
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())
