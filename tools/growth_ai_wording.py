"""ADMIN TOOL (your own PC only) - asks your signed-in Claude Code to write a suggested action and an explanation for each CSP in a facts file.

    python tools/growth_ai_wording.py facts.json --out notes.json [--limit 2] [--model claude-fable-5-2]

The facts file comes from the server (`python -m growth_intel.notes_cli export`) and holds numbers only: no CSP codes, names or contacts.
Every answer is checked (numbers must come from the facts; no promises, forecasts, claimed causes, offers or personal data) and refused if it
fails. Copy notes.json back and import it on the server, which checks it again. Run it only on your own PC: a personal login must never be
used on the server.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("facts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=None, help="only the first N CSPs (try 2 first)")
    ap.add_argument("--model", default=None, help="model name for the claude command, for example claude-fable-5-2 (default: the CLI's own)")
    args = ap.parse_args(argv)
    if os.path.exists("/.dockerenv"):
        ap.error("run this on your own PC, never on the server")

    from campaigns.ai import claude_cli
    from growth_intel import aiwording
    client = claude_cli.CliClient(model=args.model)
    if not client.exe:
        ap.error("the claude command was not found; install it and sign in first (claude auth login)")
    with open(args.facts, encoding="utf-8") as fh:
        doc = json.load(fh)

    def complete(prompt):
        return client.complete(prompt)[0]

    def progress(ok, bad):
        print(f"\r{ok} written, {bad} refused", end="", flush=True)

    try:
        result = aiwording.write_notes(doc, complete, limit=args.limit, progress=progress,
                                       generator=("claude-cli " + args.model) if args.model else "claude-cli")
    except (ValueError, RuntimeError) as err:
        print("\nSTOPPED:", err)
        return 2
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
    print(f"\nDone: {len(result['notes'])} explanation(s) in {args.out}, {len(result['rejected'])} refused.")
    for r in result["rejected"][:10]:
        print("  refused", r["ref"], "-", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
