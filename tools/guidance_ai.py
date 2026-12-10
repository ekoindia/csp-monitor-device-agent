"""ADMIN TOOL (your own PC only) - asks your signed-in Claude Code for (1) how to resolve each diagnosed problem and (2) more ways to detect
problems, for the passbook printer, Micro-ATM, biometric scanner and GPS dongle.

    python tools/guidance_ai.py facts.json --out result.json [--limit 2] [--model claude-fable-5-2]

The facts file comes from the server (`python -m guidance export`) and holds problem codes, rule-written descriptions and counts: no CSP codes,
names or contacts. The tool also reads the agent's own list of checks from agent/diagnostics.py so the AI does not suggest what already exists.
Every answer is checked (no unsafe or invasive instructions, no offers or promises, no personal data; a hardware fault must say "contact the
company's vendor") and refused if it fails. Copy result.json back and import it on the server, which checks it again.
Run it only on your own PC: a personal login must never be used on the server.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "server"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("facts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=None, help="only the first N problems (try 2 first)")
    ap.add_argument("--model", default=None, help="model name for the claude command, for example claude-fable-5-2 (default: the CLI's own)")
    args = ap.parse_args(argv)
    if os.path.exists("/.dockerenv"):
        ap.error("run this on your own PC, never on the server")

    from campaigns.ai import claude_cli
    import guidance
    client = claude_cli.CliClient(model=args.model)
    if not client.exe:
        ap.error("the claude command was not found; install it and sign in first (claude auth login)")
    with open(args.facts, encoding="utf-8") as fh:
        doc = json.load(fh)
    checks = []
    source = os.path.join(ROOT, "agent", "diagnostics.py")
    if os.path.exists(source):
        with open(source, encoding="utf-8") as fh:
            checks = guidance.extract_agent_checks(fh.read())
    print(f"{len(doc.get('resolve', []))} problems and {len(doc.get('detect', []))} devices; the agent already has {len(checks)} named checks.")

    def complete(prompt):
        return client.complete(prompt)[0]

    def progress(done, bad):
        print(f"\r{done} done, {bad} refused", end="", flush=True)

    try:
        result = guidance.write_guidance(doc, complete, limit=args.limit, progress=progress, agent_checks=checks,
                                         generator=("claude-cli " + args.model) if args.model else "claude-cli")
    except (ValueError, RuntimeError) as err:
        print("\nSTOPPED:", err)
        return 2
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
    print(f"\nDone: {len(result['resolve'])} resolution guide(s) and {sum(len(d['ideas']) for d in result['detect'])} detection idea(s) in {args.out}; "
          f"{len(result['rejected'])} refused.")
    for r in result["rejected"][:10]:
        print("  refused", r["ref"], "-", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
