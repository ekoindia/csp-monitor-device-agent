"""ADMIN TOOL - thin wrapper; the real tool is server/growth_intel/cli.py (that is what exists inside the container).

    python tools/import_sheet_snapshot.py "Calling Sheet.xlsx" [--dry-run]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))

from growth_intel.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
