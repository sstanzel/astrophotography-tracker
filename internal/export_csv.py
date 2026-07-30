#!/usr/bin/env python3
"""
internal/export_csv.py — generate CSV exports from tracker.db.

Writes a small set of CSV files (Sessions, Targets, Integrations when present)
so users who prefer simple text tables can consume the tracker output.

Usage:
    python3 internal/export_csv.py [--db PATH] [--out DIR]

Defaults match export_xlsx.py / refresh.py: tracker.db in the repo root and
writes files into the tracker root (sessions.csv, targets.csv, integrations.csv).
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from typing import Iterable, List, Tuple


def has_table(cur: sqlite3.Cursor, name: str) -> bool:
    return cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def write_csv(path: str, headers: Iterable[str], rows: Iterable[Tuple]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(list(headers))
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


def export_sessions(cur: sqlite3.Cursor) -> List[Tuple]:
    # Best-effort query: join sessions -> targets. If columns are missing this
    # will raise; tests create minimal columns the exporter expects.
    q = cur.execute(
        """
        SELECT s.target_id, t.catalog, t.common_name, s.scope, s.sensor,
               s.session_date, s.lights_kept, s.lights_rejected,
               s.flats_count, s.flats_source, s.flats_ref,
               s.dark_flats_count, s.darks_count, s.bias_count,
               s.bias_source, s.bias_ref,
               ROUND(COALESCE(s.integration_s,0)/3600.0, 2) AS hours,
               s.library_id, s.folder_path
        FROM sessions s
        LEFT JOIN targets t USING (target_id)
        ORDER BY s.session_date, s.target_id
        """
    )
    return [tuple(row) for row in q.fetchall()]


def export_targets(cur: sqlite3.Cursor) -> List[Tuple]:
    q = cur.execute(
        "SELECT target_id, catalog, common_name, folder_name, is_other_capture FROM targets ORDER BY catalog, folder_name"
    )
    return [tuple(row) for row in q.fetchall()]


def export_integrations(cur: sqlite3.Cursor) -> List[Tuple]:
    if not has_table(cur, "integrations"):
        return []
    q = cur.execute(
        "SELECT integration_id, target_id, kind, folder_name, scope, sensor, span, session_count, results_file_count FROM integrations ORDER BY target_id, folder_name"
    )
    return [tuple(row) for row in q.fetchall()]


def main(argv: List[str] | None = None) -> int:
    tracker_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Generate simple CSV exports from tracker.db")
    ap.add_argument("--db", default=os.path.join(tracker_root, "tracker.db"))
    ap.add_argument("--out", default=tracker_root, help="Output directory for CSV files")
    args = ap.parse_args(argv)

    if not os.path.exists(args.db):
        print(f"Database not found: {args.db}\nRun refresh.py first.")
        return 2

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # Sessions
    session_csv = os.path.join(args.out, "sessions.csv")
    try:
        if has_table(cur, "sessions"):
            rows = export_sessions(cur)
            headers = [
                "target_id",
                "catalog",
                "common_name",
                "scope",
                "sensor",
                "session_date",
                "lights_kept",
                "lights_rejected",
                "flats_count",
                "flats_source",
                "flats_ref",
                "dark_flats_count",
                "darks_count",
                "bias_count",
                "bias_source",
                "bias_ref",
                "integration_hours",
                "library_id",
                "folder_path",
            ]
            write_csv(session_csv, headers, rows)
            print(f"Wrote {session_csv}")
        else:
            print("No sessions table — skipping sessions.csv")
    except Exception as e:
        print(f"Error exporting sessions.csv: {e}")
        con.close()
        return 3

    # Targets
    target_csv = os.path.join(args.out, "targets.csv")
    try:
        if has_table(cur, "targets"):
            rows = export_targets(cur)
            headers = ["target_id", "catalog", "common_name", "folder_name", "is_other_capture"]
            write_csv(target_csv, headers, rows)
            print(f"Wrote {target_csv}")
        else:
            print("No targets table — skipping targets.csv")
    except Exception as e:
        print(f"Error exporting targets.csv: {e}")
        con.close()
        return 4

    # Integrations (optional)
    integ_csv = os.path.join(args.out, "integrations.csv")
    try:
        rows = export_integrations(cur)
        if rows:
            headers = [
                "integration_id",
                "target_id",
                "kind",
                "folder_name",
                "scope",
                "sensor",
                "span",
                "session_count",
                "results_file_count",
            ]
            write_csv(integ_csv, headers, rows)
            print(f"Wrote {integ_csv}")
        else:
            print("No integrations table / no rows — skipping integrations.csv")
    except Exception as e:
        print(f"Error exporting integrations.csv: {e}")
        con.close()
        return 5

    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
