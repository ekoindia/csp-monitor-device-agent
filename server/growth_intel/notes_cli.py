"""ADMIN TOOL (server side) - export the numbers for AI wording, and import the checked explanations.

Inside the container:
    python -m growth_intel.notes_cli export --out /tmp/facts.json              the Fleet CSPs that have a suggestion, as numbers under opaque references
    python -m growth_intel.notes_cli import /tmp/notes.json                    store the explanations that pass the checks again

The PC step in between is tools/growth_ai_wording.py (see GROWTH_INTELLIGENCE_AUDIT.md).
"""
import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("--out", required=True)
    ex.add_argument("--priority", default="All", choices=("All", "High", "Medium", "Low"))
    im = sub.add_parser("import")
    im.add_argument("file")
    args = ap.parse_args(argv)

    import db
    from . import aiwording
    db.setup()
    with db.get_connection() as conn:
        try:
            if args.cmd == "export":
                doc = aiwording.export_facts(conn, args.priority)
                with open(args.out, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh, ensure_ascii=False)
                print(f"{len(doc['items'])} Fleet CSPs ({args.priority} priority) written to {args.out}. The file has numbers only: no codes, names or contacts.")
                return 0
            with open(args.file, encoding="utf-8") as fh:
                doc = json.load(fh)
            res = aiwording.import_notes(conn, doc, "cli")
            conn.commit()
        except (ValueError, OSError) as err:
            print("REFUSED:", err)
            return 2
    print(f"{res['stored']} explanation(s) stored, {len(res['rejected'])} rejected.")
    for r in res["rejected"][:20]:
        print("  rejected", r["ref"], "-", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
