"""redate.py — night-of renames: pure helpers and one synthetic end-to-end apply."""

import datetime as dt
import os
import sqlite3

import pytest

from conftest import write_file
from redate import (
    apply_one,
    load_notes_index,
    rewrite_references,
    blank_date_derived,
    civil_night,
    decide,
    frame_time_from_name,
    modal_night,
    plan_renames,
    redated_name,
)

OLD = "M_63 HAC125DX ASI585MCPro 2026-06-06"
NEW = "M_63 HAC125DX ASI585MCPro 2026-06-05"
NINA = "LIGHT_M 63_300.00s_Bin1x1_ZWO ASI585MC Pro_gain80_2026-06-06_{hms}_deg_-10.00C__HFR2.31_RMS1.27__{idx:04d}.fits"
ASIAIR = "Light_M 81_120.0s_Bin1_2600MC_gain100_20260420-{hms}_-10.0C_{idx:04d}.fit"


# --- pure helpers -----------------------------------------------------------


def test_civil_night_after_midnight_belongs_to_previous_evening():
    assert civil_night(dt.datetime(2026, 6, 6, 0, 43)) == dt.date(2026, 6, 5)


def test_civil_night_after_noon_is_same_day():
    assert civil_night(dt.datetime(2026, 6, 6, 12, 45)) == dt.date(2026, 6, 6)


def test_modal_night_picks_majority_and_handles_empty():
    times = [dt.datetime(2026, 6, 6, 1), dt.datetime(2026, 6, 6, 2), dt.datetime(2026, 6, 6, 22)]
    assert modal_night(times) == dt.date(2026, 6, 5)
    assert modal_night([]) is None


def test_redated_name_replaces_only_the_trailing_date():
    assert redated_name(OLD, dt.date(2026, 6, 5)) == NEW


def test_redated_name_rejects_non_session_names():
    with pytest.raises(ValueError):
        redated_name("Flat HAC125DX 2026-06-06", dt.date(2026, 6, 5))


def test_frame_time_from_name_parses_nina_and_asiair():
    assert frame_time_from_name(NINA.format(hms="00-56-49", idx=2)) == dt.datetime(
        2026, 6, 6, 0, 56, 49
    )
    assert frame_time_from_name(ASIAIR.format(hms="213000", idx=1)) == dt.datetime(
        2026, 4, 20, 21, 30
    )
    assert frame_time_from_name("IMG_1234.CR3") is None


def test_blank_date_derived_blanks_sky_and_weather_but_keeps_source_and_comments():
    text = (
        'location = "Home"\n'
        "[sky]\n"
        'moon_phase        = "waning gibbous"      # e.g. "waxing gibbous"\n'
        "moon_age_days     = 20.2\n"
        "[weather]\n"
        'source          = "api:open-meteo"\n'
        "temperature_c   = 12.3\n"
        'seeing          = ""\n'
        "[processing]\n"
        'integration_method = "PI Magic"\n'
    )
    new_text, blanked = blank_date_derived(text)
    assert blanked == ["sky.moon_phase", "sky.moon_age_days", "weather.temperature_c"]
    assert 'moon_phase        = ""      # e.g. "waxing gibbous"' in new_text
    assert 'source          = "api:open-meteo"' in new_text
    assert 'integration_method = "PI Magic"' in new_text


# --- synthetic session + db -------------------------------------------------


def _session_tree(tmp_path):
    """A hand-filed-looking session dated by the morning, with 3 lights after midnight."""
    lib = tmp_path / "lib"
    sess = lib / "M 63 spiral galaxy" / OLD
    for i, hms in enumerate(("00-43-55", "01-02-10", "04-11-35")):
        write_file(str(sess / "Light" / NINA.format(hms=hms, idx=i)))
    write_file(
        str(sess / f"{OLD} notes.toml"),
        '[sky]\nmoon_age_days = 20.2\n[weather]\nsource = "api"\ntemperature_c = 12.3\n',
    )
    write_file(str(sess / f"{OLD} Results" / f"{OLD} PiMagic defaults flat.tif"))
    write_file(str(sess / f"{OLD} Results" / "M_63_stacked_RGB.xisf"))
    write_file(str(sess / f"{OLD}.pxiproject" / "project.xosm"))
    write_file(str(sess / "Flat HAC125DX ASI585MCPro 2026-06-06" / "Flat" / "f.fits"))
    (sess / "PI Magic").mkdir()
    (sess / "PI Process").mkdir()
    return lib, sess


def _db(tmp_path, sid=59):
    con = sqlite3.connect(str(tmp_path / "tracker.db"))
    con.executescript("""
        CREATE TABLE sessions(session_id INTEGER PRIMARY KEY, target_id, scope, sensor, session_date,
                              library_id, folder_path, is_other_capture INTEGER DEFAULT 0);
        CREATE TABLE frames(frame_id INTEGER PRIMARY KEY, session_id, frame_type, captured_at_utc, file_path);
        """)
    rel = f"M 63 spiral galaxy/{OLD}"
    con.execute(
        "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,0)",
        (sid, "M_63", "HAC125DX", "ASI585MCPro", "2026-06-06", "stream", rel),
    )
    for hms in ("00:43:55", "01:02:10", "04:11:35"):
        con.execute(
            "INSERT INTO frames(session_id, frame_type, captured_at_utc, file_path) VALUES (?,?,?,?)",
            (sid, "light", f"2026-06-06 {hms}", f"{rel}/Light/x_{hms}.fits"),
        )
    con.commit()
    return con, rel


def test_plan_renames_covers_dated_entries_and_results_but_not_flats(tmp_path):
    _lib, sess = _session_tree(tmp_path)
    pairs = plan_renames(str(sess), OLD, NEW)
    names = [os.path.basename(o) for o, _n in pairs]
    assert names[0] == f"{OLD} PiMagic defaults flat.tif"  # inside Results, first
    assert names[-1] == OLD  # the folder itself, last
    assert (
        f"{OLD} notes.toml" in names and f"{OLD} Results" in names and f"{OLD}.pxiproject" in names
    )
    assert "Flat HAC125DX ASI585MCPro 2026-06-06" not in names
    assert all(NEW in n for _o, n in pairs)


def test_decide_refuses_when_working_folder_has_files_and_no_sweep(tmp_path):
    lib, sess = _session_tree(tmp_path)
    write_file(str(sess / "PI Magic" / "run" / "pipeline_state.json"))
    con, rel = _db(tmp_path)
    info = decide(con.cursor(), rel, [{"path": str(lib)}], sweep=False)
    assert info["refuse"] and "--sweep" in info["refuse"]


def test_decide_refuses_when_disk_and_db_disagree(tmp_path):
    lib, _sess = _session_tree(tmp_path)
    con, rel = _db(tmp_path)
    con.execute("UPDATE frames SET captured_at_utc='2026-06-07 22:00:00'")
    con.commit()
    info = decide(con.cursor(), rel, [{"path": str(lib)}], sweep=False)
    assert info["refuse"] and "disk" in info["refuse"]


def test_decide_refuses_when_target_name_already_exists(tmp_path):
    lib, sess = _session_tree(tmp_path)
    (sess.parent / NEW).mkdir()
    con, rel = _db(tmp_path)
    info = decide(con.cursor(), rel, [{"path": str(lib)}], sweep=False)
    assert info["refuse"] and "already exists" in info["refuse"]


def test_apply_one_renames_sweeps_blanks_and_updates_db(tmp_path):
    lib, sess = _session_tree(tmp_path)
    write_file(str(sess / "PI Magic" / "run" / "pipeline_state.json"))
    con, rel = _db(tmp_path)
    info = decide(con.cursor(), rel, [{"path": str(lib)}], sweep=True)
    assert not info["refuse"], info["refuse"]

    lines = apply_one(con, info)

    new_sess = sess.parent / NEW
    assert not sess.exists() and new_sess.is_dir()
    assert (new_sess / f"{NEW} notes.toml").is_file()
    assert (new_sess / f"{NEW} Results" / f"{NEW} PiMagic defaults flat.tif").is_file()
    assert (new_sess / f"{NEW} Results" / "M_63_stacked_RGB.xisf").is_file()
    assert (new_sess / f"{NEW}.pxiproject" / "project.xosm").is_file()
    assert (new_sess / "Flat HAC125DX ASI585MCPro 2026-06-06").is_dir()
    assert os.listdir(new_sess / "PI Magic") == []
    notes = (new_sess / f"{NEW} notes.toml").read_text()
    assert (
        'moon_age_days = ""' in notes
        and 'temperature_c = ""' in notes
        and 'source = "api"' in notes
    )
    date, path = con.execute(
        "SELECT session_date, folder_path FROM sessions WHERE session_id=59"
    ).fetchone()
    assert date == "2026-06-05" and path == f"M 63 spiral galaxy/{NEW}"
    assert all(NEW in p for (p,) in con.execute("SELECT file_path FROM frames"))
    assert any("sweep 1 file" in ln for ln in lines) and any("db session 59" in ln for ln in lines)


def test_rewrite_references_fixes_hand_flats_pointer_in_other_session(tmp_path):
    lib, _sess = _session_tree(tmp_path)
    other = lib / "NGC 281 Pacman Nebula" / "NGC_281 HAC125DX ASI585MCPro 2026-06-05"
    other_notes = other / "NGC_281 HAC125DX ASI585MCPro 2026-06-05 notes.toml"
    write_file(
        str(other_notes), f'[calibration]\nflats = "{OLD}"\nflats_match = "with sibling: {OLD}"\n'
    )
    con, rel = _db(tmp_path)
    index = load_notes_index([{"path": str(lib)}])
    info = decide(con.cursor(), rel, [{"path": str(lib)}], sweep=False, notes_index=index)
    assert [os.path.basename(r) for r in info["references"]] == [other_notes.name]

    lines = rewrite_references([info])

    text = other_notes.read_text()
    assert f'flats = "{NEW}"' in text and OLD not in text
    assert len(lines) == 1
