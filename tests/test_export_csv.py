#!/usr/bin/env python3
"""
Tests for internal/export_csv.py

These create a tiny in-memory tracker.db on disk with the minimal tables the
exporter expects, run the exporter, and assert the CSVs are created and contain
expected headers / rows.
"""

import os
import sqlite3
import csv
from pathlib import Path

import pytest

from internal import export_csv


def test_export_csv_writes_sessions_and_targets(tmp_path):
    db_path = tmp_path / "tracker.db"
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    # Minimal targets table
    cur.execute(
        """
        CREATE TABLE targets (
            target_id TEXT PRIMARY KEY,
            catalog TEXT,
            common_name TEXT,
            folder_name TEXT,
            is_other_capture INTEGER
        )
        """
    )
    cur.execute(
        "INSERT INTO targets(target_id, catalog, common_name, folder_name, is_other_capture) VALUES(?,?,?,?,?)",
        ("M31", "M", "Andromeda", "M_31", 0),
    )

    # Minimal sessions table (columns used by exporter)
    cur.execute(
        """
        CREATE TABLE sessions (
            session_id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_id TEXT,
            scope TEXT,
            sensor TEXT,
            session_date TEXT,
            lights_kept INTEGER,
            lights_rejected INTEGER,
            flats_count INTEGER,
            flats_source TEXT,
            flats_ref TEXT,
            dark_flats_count INTEGER,
            darks_count INTEGER,
            bias_count INTEGER,
            bias_source TEXT,
            bias_ref TEXT,
            integration_s REAL,
            library_id TEXT,
            folder_path TEXT
        )
        """
    )
    cur.execute(
        "INSERT INTO sessions(target_id, scope, sensor, session_date, lights_kept, lights_rejected, flats_count, flats_source, flats_ref, dark_flats_count, darks_count, bias_count, bias_source, bias_ref, integration_s, library_id, folder_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("M31", "RASA8", "ASI2600MCAir", "2026-07-08", 10, 1, 2, "here", "", 0, 0, 0, "", "", 3600.0, "lib_a", "M_31/M 31 RASA8 ASI2600MCAir 2026-07-08"),
    )
    con.commit()
    con.close()

    # Run exporter
    rc = export_csv.main(["--db", str(db_path), "--out", str(out_dir)])
    assert rc == 0

    # sessions.csv exists and has our row
    sess_csv = out_dir / "sessions.csv"
    assert sess_csv.exists()
    with open(sess_csv, newline="", encoding="utf-8") as fh:
        r = csv.reader(fh)
        rows = list(r)
    # header + 1 data row
    assert rows[0][0] == "target_id"
    assert any("M31" in cell for cell in rows[1])

    # targets.csv exists
    targ_csv = out_dir / "targets.csv"
    assert targ_csv.exists()
    with open(targ_csv, newline="", encoding="utf-8") as fh:
        r = csv.reader(fh)
        trows = list(r)
    assert trows[0][0] == "target_id"
    assert any("M31" in cell for cell in trows[1])


def test_export_integrations_skips_when_absent(tmp_path):
    db_path = tmp_path / "tracker2.db"
    out_dir = tmp_path / "out2"
    out_dir.mkdir()

    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    # create only targets table
    cur.execute(
        "CREATE TABLE targets (target_id TEXT PRIMARY KEY, catalog TEXT, common_name TEXT, folder_name TEXT, is_other_capture INTEGER)"
    )
    cur.execute(
        "INSERT INTO targets(target_id, catalog, common_name, folder_name, is_other_capture) VALUES(?,?,?,?,?)",
        ("M42", "M", "Orion", "M_42", 0),
    )
    con.commit()
    con.close()

    rc = export_csv.main(["--db", str(db_path), "--out", str(out_dir)])
    assert rc == 0
    # integrations.csv should not exist (no integrations table)
    assert not (out_dir / "integrations.csv").exists()
