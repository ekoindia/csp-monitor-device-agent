"""ADMIN TOOL - imports a Calling Sheet file (.xlsx or .ods) as a dated snapshot for the Growth Opportunities page.

    python -m growth_intel.cli "Calling Sheet.xlsx" --dry-run      read and check only, store nothing
    python -m growth_intel.cli "Calling Sheet.xlsx"                store a snapshot in the dashboard's database

On the server, run it inside the container so it writes to the live database:
    docker compose cp "Calling Sheet.xlsx" app:/tmp/CallingSheet.xlsx
    docker compose exec app python -m growth_intel.cli /tmp/CallingSheet.xlsx

The file is only read, never changed, and is not copied anywhere. Names, phone numbers and emails in it are not stored. An unreadable
layout is refused and recorded as a failed import; the previous good snapshot stays in use. The same content imported twice is stored once.
"""
import argparse
import os
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--sheet", default="Calling Sheet New", help="tab to read (default: Calling Sheet New)")
    ap.add_argument("--dry-run", action="store_true", help="check the file and print what would be stored, but store nothing")
    args = ap.parse_args(argv)

    from . import ingest, sources
    ext = os.path.splitext(args.file)[1].lower()
    if ext not in (".xlsx", ".ods"):
        ap.error("the file must be .xlsx or .ods")
    try:
        rows = sources.grid_from_xlsx(args.file, args.sheet) if ext == ".xlsx" else sources.grid_from_ods(args.file, args.sheet)
        parsed = ingest.parse_grid(rows)
    except (ValueError, KeyError, OSError, ingest.LayoutError) as err:
        print("REFUSED:", err)
        return 2
    print(f"{parsed.rows_ok} CSPs read, {parsed.rows_skipped} rows skipped, {len(parsed.metrics)} monthly figures.")
    print(f"Newest activity in the data: {parsed.data_as_of or 'unknown'}; incomplete month(s): {', '.join(parsed.partial_months) or 'none'}.")
    for w in parsed.warnings:
        print("  note:", w)
    if args.dry_run:
        print("Dry run: nothing was stored.")
        return 0
    import db
    db.setup()
    with db.get_connection() as conn:
        res = ingest.import_grid(conn, rows, "upload", os.path.basename(args.file), "cli")
        conn.commit()
    print("Result:", res["status"], "(snapshot %s)" % res["snapshot_id"])
    return 0 if res["status"] in ("ok", "unchanged") else 2


if __name__ == "__main__":
    sys.exit(main())
