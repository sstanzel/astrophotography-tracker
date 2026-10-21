"""Library darks/bias: intake stages them under _Calibration Library/, preflight files them."""

import os
import sqlite3

import intake
import intake_scan
from conftest import write_file
from preflight import check_calibration_set, file_calibration_set, staged_calibration_sets
from test_intake_copy import make_args, make_env, scan_all

DARK = "Dark_300.0s_Bin1_2600MC_gain100_20261017-23{mm:02d}00_{temp}C_{i:04d}.fit"
SET = "_Calibration Library/Dark/ASI2600MCAir/-10C/Gain100/300s/Dark 2026-10-17"


def _darks(src_root, n=3, temp="-10.0"):
    names = [DARK.format(mm=i, temp=temp, i=i) for i in range(n)]
    for name in names:
        write_file(str(src_root / "Autorun" / "Dark" / name))
    return names


def _with_library(monkeypatch, lib):
    monkeypatch.setattr(
        intake,
        "build_library_index",
        lambda: {"names": {}, "by_folder_night": {}, "libraries": [("lib", str(lib), True)]},
    )


# --- pure helpers -----------------------------------------------------------


def test_temperature_margin_measures_distance_to_the_bin_edge():
    assert intake_scan.temperature_margin([-10.0, -10.0]) == 2.5
    assert intake_scan.temperature_margin([-7.6, -7.6]) == 0.1
    assert intake_scan.temperature_margin([-20.0, -5.0]) is None  # ambient
    assert intake_scan.temperature_margin([]) is None


def test_calibration_reason_explains_millisecond_darks():
    rigs = [
        {
            "source": "air",
            "camera": "2600MC",
            "scope": "RASA8",
            "sensor": "ASI2600MCAir",
            "adjacent": False,
            "from": None,
            "to": None,
        }
    ]
    entry = {
        "source": "air",
        "cam": "2600MC",
        "kind": "dark",
        "exp": "25.0",
        "unit": "ms",
        "gain": "100",
        "night": intake_scan.dt.date(2026, 4, 21),
    }
    assert "millisecond" in intake_scan.calibration_reason(entry, [30.0], rigs)
    assert intake_scan.calibration_reason({**entry, "unit": "s"}, [30.0], rigs) == ""
    assert "no [[rig]]" in intake_scan.calibration_reason({**entry, "cam": "X"}, [30.0], rigs)


# --- intake: plan + apply ----------------------------------------------------


def test_decide_stages_a_dark_set_under_its_library_path(tmp_path, monkeypatch, capsys):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    names = _darks(tmp_path / "device")
    scans = scan_all(cfg)

    ctx = intake.decide(cfg, make_args(apply=False), scans)

    (entry,) = ctx["plan"]["cal_sets"]
    assert entry["name"] == SET and entry["status"] == "new"
    assert sorted(f["dest_rel"] for f in entry["files"]) == [f"{SET}/{n}" for n in names]
    assert {f["decision"] for f in entry["files"]} == {"copy"}
    assert ctx["plan"]["cal_reported"] == []
    assert intake.render_plan(cfg, make_args(apply=False), scans, ctx) == 0
    out = capsys.readouterr().out
    assert "calibration sets — library darks/bias" in out
    assert "1 calibration set(s) to stage" in out and "remainder 0" in out


def test_apply_copies_the_set_into_staging_and_the_ledger_then_skips_it(tmp_path, monkeypatch):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    names = _darks(tmp_path / "device")
    scans = scan_all(cfg)
    ctx = intake.decide(cfg, make_args(), scans)

    assert intake.run_apply(cfg, make_args(), scans, ctx) == 0

    staged = tmp_path / "staging" / SET
    assert sorted(os.listdir(staged)) == names
    con = sqlite3.connect(str(tmp_path / "ledger.db"))
    rows = con.execute("SELECT session, dest_relpath FROM files ORDER BY file_id").fetchall()
    assert rows == [(SET, f"{SET}/{n}") for n in names]
    assert con.execute("SELECT session FROM dirs").fetchall() == [(SET,)]

    again = intake.decide(cfg, make_args(apply=False), scan_all(cfg))
    assert {f["decision"] for f in again["plan"]["cal_sets"][0]["files"]} == {"skip"}


def test_decide_marks_a_set_already_in_the_library_and_merges_a_partial_one(tmp_path, monkeypatch):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    names = _darks(tmp_path / "device")
    lib = tmp_path / "lib"
    for name in names:
        write_file(str(lib / SET / name))
    _with_library(monkeypatch, lib)

    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))
    (entry,) = ctx["plan"]["cal_sets"]
    assert entry["status"] == "already" and "3 file(s) present" in entry["status_note"]

    os.remove(lib / SET / names[2])
    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))
    (entry,) = ctx["plan"]["cal_sets"]
    assert entry["status"] == "new"
    assert sorted(f["decision"] for f in entry["files"]) == ["already", "already", "copy"]
    assert any("2 file(s) of this set are already in the library" in a for a in ctx["attention"])


def test_decide_flags_a_set_near_a_temperature_bin_edge(tmp_path, monkeypatch):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    _darks(tmp_path / "device", temp="-7.6")

    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))

    (entry,) = ctx["plan"]["cal_sets"]
    assert entry["name"].endswith("/-10C/Gain100/300s/Dark 2026-10-17")
    assert any("from the edge of its temperature bin" in a for a in ctx["attention"])


def test_filed_path_finds_a_calibration_set_in_a_mounted_library(tmp_path):
    lib = tmp_path / "lib"
    write_file(str(lib / SET / "a.fit"))
    lib_index = {"names": {}, "by_folder_night": {}, "libraries": [("lib", str(lib), True)]}
    assert intake._filed_path(lib_index, SET, f"{SET}/a.fit") == str(lib / SET / "a.fit")
    assert intake._filed_path(lib_index, SET, f"{SET}/b.fit") is None


# --- preflight ---------------------------------------------------------------


def _staged_set(tmp_path, relpath=None, names=None):
    relpath = relpath or SET.split("/", 1)[1]
    cal_root = tmp_path / "staging" / "_Calibration Library"
    for name in names or [DARK.format(mm=i, temp="-10.0", i=i) for i in range(2)]:
        write_file(str(cal_root / relpath / name))
    return cal_root, relpath


def test_check_calibration_set_ok_and_destination(tmp_path):
    cal_root, rel = _staged_set(tmp_path)
    errors, warnings, infos = check_calibration_set(
        str(cal_root / rel), rel, {"ASI2600MCAir"}, str(tmp_path / "lib")
    )
    assert errors == [] and warnings == []
    assert infos == [f"destination: {SET}/"]
    assert staged_calibration_sets(str(cal_root)) == [rel]


def test_check_calibration_set_refuses_wrong_frames_bad_paths_and_clashes(tmp_path):
    bad = DARK.format(mm=9, temp="-10.0", i=9).replace("gain100", "gain200")
    cal_root, rel = _staged_set(tmp_path / "a", names=[DARK.format(mm=0, temp="-10.0", i=0), bad])
    errors, _w, _i = check_calibration_set(
        str(cal_root / rel), rel, {"ASI2600MCAir"}, str(tmp_path)
    )
    assert errors == ["1 file(s): gain 200 in a gain-100 set"]

    cal_root, rel = _staged_set(tmp_path / "b", relpath="Dark/ASI2600MCAir/Gain100/Dark 2026-10-17")
    errors, _w, _i = check_calibration_set(
        str(cal_root / rel), rel, {"ASI2600MCAir"}, str(tmp_path)
    )
    assert errors and errors[0].startswith("not a library set path")

    cal_root, rel = _staged_set(tmp_path / "c")
    lib = tmp_path / "lib"
    write_file(str(lib / SET / DARK.format(mm=0, temp="-10.0", i=0)))
    errors, _w, _i = check_calibration_set(str(cal_root / rel), rel, {"ASI2600MCAir"}, str(lib))
    assert errors == ["merge collision: 1 file(s) already in the library set"]

    _e, warnings, _i = check_calibration_set(str(cal_root / rel), rel, set(), str(tmp_path))
    assert warnings == ["camera 'ASI2600MCAir' not in registry sensor_values/"]


def test_file_calibration_set_moves_then_merges_and_prunes_staging(tmp_path):
    cal_root, rel = _staged_set(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()

    lines, verb = file_calibration_set(str(cal_root / rel), rel, str(lib))
    assert verb == "FILED" and len(os.listdir(lib / SET)) == 2
    assert os.listdir(cal_root) == []  # emptied parents pruned up to the root

    cal_root, rel = _staged_set(tmp_path, names=[DARK.format(mm=5, temp="-10.0", i=5)])
    lines, verb = file_calibration_set(str(cal_root / rel), rel, str(lib))
    assert verb == "MERGED" and len(os.listdir(lib / SET)) == 3
    assert "set already existed" in lines[0]


def test_load_dark_bins_reads_the_section_and_fills_defaults(tmp_path):
    toml = tmp_path / "calibration_thresholds.toml"
    toml.write_text("[dark_bins]\nstep_c = 5\ntolerance_c = 2\n", encoding="utf-8")
    assert intake_scan.load_dark_bins(str(toml)) == {
        "step_c": 5.0,
        "tolerance_c": 2.0,
        "edge_warn_c": 1.0,
    }
    assert intake_scan.load_dark_bins(str(tmp_path / "missing.toml")) == (
        intake_scan.DEFAULT_DARK_BINS
    )
    toml.write_text("[dark_bins]\ntolerance_c = 0\n", encoding="utf-8")
    try:
        intake_scan.load_dark_bins(str(toml))
    except SystemExit as exc:
        assert "tolerance_c" in str(exc)
    else:
        raise AssertionError("a non-positive tolerance must be refused")


def test_decide_reports_a_drifting_set_instead_of_filing_it(tmp_path, monkeypatch):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    src = tmp_path / "device"
    for i, temp in enumerate(("-14.4", "-9.9", "-10.0")):
        write_file(str(src / "Autorun" / "Dark" / DARK.format(mm=i, temp=temp, i=i)))

    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))

    assert ctx["plan"]["cal_sets"] == []
    (entry,) = ctx["plan"]["cal_reported"]
    assert "drift more than ±3 °C from the -10C bin" in entry["reason"]


def test_decide_offers_recovered_lights_of_a_filed_session_for_merge(tmp_path, monkeypatch):
    from test_intake_hosting import HOST, _env_with_library_host

    cfg, host = _env_with_library_host(tmp_path, monkeypatch)
    src = tmp_path / "device"
    filed = "Light_M 5_300.0s_Bin1_2600MC_gain100_20260710-220000_-4.0C_0001.fit"  # in the host
    recovered = "Light_M 5_300.0s_Bin1_2600MC_gain100_20260710-221000_-4.0C_0002.fit"
    for name in (filed, recovered):
        write_file(str(src / "Autorun" / "Light" / "M 5" / name))

    ctx = intake.decide(cfg, make_args(), scan_all(cfg))

    by_name = {s["name"]: s for s in ctx["plan"]["sessions"]}
    already = by_name[HOST] if by_name[HOST]["status"] == "already" else None
    merge = next(s for s in ctx["plan"]["sessions"] if s.get("calibration_only"))
    assert already is not None or any(
        "1 light(s) not filed → offered below" in s["status_note"] for s in ctx["plan"]["sessions"]
    )
    light_files = [f for f in merge["files"] if f["label"] == "lights"]
    assert [f["dest_rel"] for f in light_files] == [f"{HOST}/Light/{recovered}"]
    assert light_files[0]["decision"] == "copy"
    assert merge["status_note"].startswith("1 light(s) + 4 flats/dark-flats")

    assert intake.run_apply(cfg, make_args(), scan_all(cfg), ctx) == 0
    assert os.path.exists(tmp_path / "staging" / HOST / "Light" / recovered)
    assert len(os.listdir(host / "Light")) == 1  # intake never wrote into the library
