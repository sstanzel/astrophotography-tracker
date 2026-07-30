#!/usr/bin/env python3
"""
refresh.py — updated to run the CSV exporter by default (new export_csv.py)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "internal"))
import astro_config  # noqa: E402

DASHBOARD = "tracker_dashboard.html"
XLSX = "Astrophotography tracker (generated).xlsx"


def run_step(script: str) -> None:
    """Run a tracker script from internal/, inheriting stdout; raise on failure.

    Args:
        script: filename of the script to run (in internal/, below this one).
    """
    print(f"\n=== {script} ===", flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, "internal", script)], check=True)


def mirror(mirror_dir: str) -> None:
    """Copy the generated dashboard + xlsx into the mirror directory.

    Args:
        mirror_dir: destination directory (e.g. a OneDrive folder).
    """
    for name in (DASHBOARD, XLSX):
        shutil.copy2(os.path.join(HERE, name), os.path.join(mirror_dir, name))
    print(f"Mirrored dashboard + xlsx → {mirror_dir}")


def main() -> None:
    """Chain ingest, the two exports, and the offline-mirror copy."""
    ap = argparse.ArgumentParser(
        description="Ingest, regenerate the dashboard + xlsx, and mirror them."
    )
    ap.add_argument(
        "--no-scan", action="store_true", help="skip the library scan; only re-render and mirror"
    )
    ap.add_argument(
        "--no-mirror", action="store_true", help="don't copy the outputs to the [mirror] path"
    )
    ap.add_argument(
        "--no-notes",
        action="store_true",
        help="skip the sky/weather backfill into session notes.toml",
    )
    ap.add_argument(
        "--notes",
        action="store_true",
        help="force the notes backfill even with --no-scan "
        "(bare runs already include it; kept for old habits)",
    )
    args = ap.parse_args()

    # Notes backfill is part of a normal refresh; --no-scan is the quick
    # offline re-render, so it skips notes too unless --notes forces them.
    if args.notes or not (args.no_notes or args.no_scan):
        run_step("populate_notes.py")
    if not args.no_scan:
        run_step("scan.py")
    run_step("export_html.py")
    run_step("export_xlsx.py")
    # CSV export: new default step that writes sessions.csv, targets.csv, integrations.csv
    run_step("export_csv.py")

    if args.no_mirror:
        print("\nMirror skipped (--no-mirror).")
        return
    mdir = astro_config.mirror_path()
    if not mdir:
        print("\nNo [mirror] path in config.toml — skipped mirror copy.")
    elif not os.path.isdir(mdir):
        print(f"\nMirror dir not mounted, skipped: {mdir}")
    else:
        print()
        mirror(mdir)


if __name__ == "__main__":
    main()
