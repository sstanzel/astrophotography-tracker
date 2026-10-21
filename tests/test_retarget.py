"""retarget.py — target-token renames: pure helpers and synthetic end-to-end applies."""

import argparse
import os
import sqlite3

import pytest

from conftest import write_file
import astro_config
import intake_ledger
import retarget
from retarget import (
    classify_location,
    decide,
    apply_one,
    registry_check,
    retargeted_name,
    retargeted_session_name,
    validate_target,
    wants_rename,
)

BLANK_V2 = (
    "LIGHT__300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-06-04_{hms}_260.66deg_-10.00C"
    "__HFR3.38_RMS1.00__{idx:04d}.fits"
)
ADJ_V2 = (
    "LIGHT_M_12 adjacent_120.00s_Bin1x1_QHYminiCam8M_gain78_2026-07-08_{hms}_40.54deg_-10.00C"
    "__HFR3.06_RMS0.00_L_{idx:04d}.fits"
)
LEGACY = "LIGHT_M 106_300.00s_1x1_Poseidon-C PRO_125_2026-05-12_22-56-19_288.99_-20.00__0000.fits"
ASIAIR = "Light_M 5_300.0s_Bin1_2600MC_gain100_20260710-220000_-4.0C_0001.fit"
FLAT = (
    "FLAT_FlatWizard_2.94s_Bin1x1_QHYminiCam8M_gain200_2026-06-08_08-54-23_B_deg_-10.00C"
    "__HFR_RMS0.00_B_0018.fits"
)
SNAPSHOT = (
    "SNAPSHOT_Snapshot_2.00s_Bin1x1_ZWO ASI220MM Mini_gain0_2026-06-05_18-46-55_deg_37.00C"
    "__HFR_RMS0.00_L_0000.fits"
)
VOCAB = {
    "targets": {"M_12": "M 12 globular cluster", "M_13": "M 13 Hercules", "NGC_4406": "NGC 4406"},
    "scopes": set(),
    "sensors": set(),
    "combos": set(),
}


# --- pure helpers -----------------------------------------------------------


def test_retargeted_name_fills_a_blank_nina_v2_target():
    old = BLANK_V2.format(hms="22-58-53", idx=0)
    assert retargeted_name(old, "NGC 4406") == old.replace("LIGHT__", "LIGHT_NGC 4406_", 1)


def test_retargeted_name_replaces_an_existing_token_in_every_grammar():
    assert retargeted_name(ADJ_V2.format(hms="22-32-49", idx=7), "M 12").startswith(
        "LIGHT_M 12_120.00s_"
    )
    assert retargeted_name(LEGACY, "M 106 adjacent").startswith("LIGHT_M 106 adjacent_300.00s_")
    assert retargeted_name(ASIAIR, "M 13") == ASIAIR.replace("M 5", "M 13")


def test_retargeted_name_refuses_calibration_and_snapshots():
    with pytest.raises(ValueError, match="not a light"):
        retargeted_name(FLAT, "M 12")
    with pytest.raises(ValueError, match="not a light"):
        retargeted_name(SNAPSHOT, "M 12")


def test_validate_target_rejects_empty_and_path_like_tokens():
    assert validate_target("") is not None
    assert validate_target(" M 12") is not None
    assert validate_target("a/b") is not None
    assert validate_target("$$TARGETNAME$$") is not None
    assert validate_target("M 12 adjacent") is None


def test_wants_rename_default_is_blank_only_from_normalizes_all_takes_everything():
    assert wants_rename("", None, False)
    assert not wants_rename("M 12", None, False)
    assert wants_rename("M_12 adjacent", "M 12 ADJACENT", False)
    assert not wants_rename("M 12", "M 13", False)
    assert wants_rename("anything", None, True)


def test_retargeted_session_name_keeps_the_rig_suffix_and_ignores_non_sessions():
    assert (
        retargeted_session_name("M_12_adjacent Redcat51 minicam8 2026-07-08", "M 13")
        == "M_13_adjacent Redcat51 minicam8 2026-07-08"
    )
    assert (
        retargeted_session_name("M_12 HAC125DX ASI585MCPro 2026-07-08", "NGC 4406")
        == "NGC_4406 HAC125DX ASI585MCPro 2026-07-08"
    )
    assert retargeted_session_name("$$TARGETNAME$$", "M 12") is None


def test_registry_check_suggests_the_close_match_and_names_the_folder_to_create():
    assert registry_check("M 12 adjacent", VOCAB) == ("M 12 globular cluster", None)
    _dest, line = registry_check("NGC 44O6", VOCAB)
    assert "did you mean 'NGC_4406'" in line and "create the folder" in line


def test_classify_location_recognizes_source_staging_library(tmp_path):
    cfg = {"sources": [{"id": "mele2", "path": str(tmp_path / "imports" / "NINA")}]}
    staging = str(tmp_path / "lib" / "_sessions to organize")
    libs = [{"label": "Stream", "path": str(tmp_path / "lib")}]
    assert (
        classify_location(str(tmp_path / "imports" / "NINA" / "x"), cfg, staging, libs)["kind"]
        == "source"
    )
    assert classify_location(os.path.join(staging, "S"), cfg, staging, libs)["kind"] == "staging"
    assert (
        classify_location(str(tmp_path / "lib" / "M 12" / "S"), cfg, staging, libs)["kind"]
        == "library"
    )
    assert classify_location(str(tmp_path / "elsewhere"), cfg, staging, libs)["kind"] == "elsewhere"


# --- end to end -------------------------------------------------------------


def _args(**overrides):
    base = dict(target="M 12", from_token=None, all=False, apply=True, verbose=False, config="x")
    base.update(overrides)
    return argparse.Namespace(**base)


def _env(tmp_path, monkeypatch):
    """Synthetic import area + staging + library + ledger, pipeline deps neutralized."""
    src = tmp_path / "imports" / "Mele2_data" / "NINA"
    lib = tmp_path / "lib"
    staging = lib / "_sessions to organize"
    ledger = tmp_path / "ledger.db"
    cfg = {
        "settings": {"staging": str(staging), "ledger": str(ledger)},
        "sources": [{"id": "mele2", "label": "t", "path": str(src), "layout": "nina"}],
        "rigs": [
            {
                "source": "mele2",
                "camera": "QHYminiCam8M",
                "scope": "Redcat51",
                "sensor": "minicam8",
                "adjacent": True,
                "from": None,
                "to": None,
            },
            {
                "source": "mele2",
                "camera": "Poseidon-C PRO",
                "scope": "Pleiades111",
                "sensor": "PoseidonCPro",
                "adjacent": False,
                "from": None,
                "to": None,
            },
        ],
        "ignores": [],
    }
    monkeypatch.setattr(retarget, "load_intake_config", lambda path: cfg)
    monkeypatch.setattr(retarget, "resolve_staging", lambda settings: str(staging))
    monkeypatch.setattr(retarget, "resolve_ledger", lambda settings: str(ledger))
    monkeypatch.setattr(retarget, "load_registry_vocab", lambda: VOCAB)
    monkeypatch.setattr(
        astro_config,
        "load_libraries",
        lambda config_path=None: [{"label": "Stream", "path": str(lib), "role": "working"}],
    )
    monkeypatch.setattr(astro_config, "log_actions", lambda script, lines: None)
    return src, staging, lib, ledger


def _seed_ledger(ledger, source_id, relpath, session, dest_relpath):
    con = intake_ledger.open_ledger(str(ledger))
    run = intake_ledger.begin_run(con, "test")
    rec = {"relpath": relpath, "size": 1, "mtime_ns": 1}
    intake_ledger.record_copy(con, run, source_id, rec, session, dest_relpath, "sha")
    con.close()


def test_apply_renames_blank_lights_in_a_dump_and_repaths_their_ledger_rows(tmp_path, monkeypatch):
    src, _staging, _lib, ledger = _env(tmp_path, monkeypatch)
    folder = src / "$$TARGETNAME$$"
    blanks = [BLANK_V2.format(hms=f"22-5{i}-00", idx=i) for i in range(2)]
    named = "LIGHT_M 106_300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-06-04_23-30-00_260.66deg_-10.00C__HFR3.38_RMS1.00__0009.fits"
    for name in blanks + [named, FLAT, SNAPSHOT, ".DS_Store"]:
        write_file(str(folder / name))
    _seed_ledger(ledger, "mele2", f"$$TARGETNAME$$/{blanks[0]}", "S", f"S/Light/{blanks[0]}")

    info = decide(str(folder), _args(target="NGC 4406"))
    assert info["refusals"] == []
    assert [n for _d, _o, n in info["renames"]] == [
        b.replace("LIGHT__", "LIGHT_NGC 4406_", 1) for b in blanks
    ]
    assert info["left"] == {"flat frames": 1, "snapshots/previews": 1, "lights named 'M 106'": 1}
    assert len(info["ledger_rows"]) == 1
    assert info["notes"] == []  # the Poseidon rig is not an adjacent rig

    log = apply_one(info)

    assert sorted(os.listdir(folder)) == sorted(
        [b.replace("LIGHT__", "LIGHT_NGC 4406_", 1) for b in blanks]
        + [named, FLAT, SNAPSHOT, ".DS_Store"]
    )
    assert len(log) == 3  # two renames + the ledger line
    con = sqlite3.connect(str(ledger))
    (relpath,) = con.execute("SELECT relpath FROM files").fetchone()
    assert relpath == "$$TARGETNAME$$/" + blanks[0].replace("LIGHT__", "LIGHT_NGC 4406_", 1)


def test_decide_notes_the_rig_driven_adjacent_suffix(tmp_path, monkeypatch):
    src, _s, _l, _ledger = _env(tmp_path, monkeypatch)
    folder = src / "Redcat51_minicam8" / "2026-07-08"
    write_file(str(folder / "LIGHT" / ADJ_V2.format(hms="22-32-49", idx=7)))

    info = decide(str(folder), _args(from_token="M_12 adjacent", target="M 12"))

    assert info["refusals"] == []
    assert len(info["renames"]) == 1
    assert any("adjacent = true" in n and "'M_12_adjacent'" in n for n in info["notes"])


def test_apply_renames_a_staged_session_folder_and_its_ledger_rows(tmp_path, monkeypatch):
    _src, staging, _lib, ledger = _env(tmp_path, monkeypatch)
    old_name = "M_12_adjacent Redcat51 minicam8 2026-07-08"
    frame = ADJ_V2.format(hms="22-32-49", idx=7)
    write_file(str(staging / old_name / "Light" / frame))
    write_file(str(staging / old_name / f"{old_name} notes.toml"), "culled = false\n")
    _seed_ledger(ledger, "mele2", f"x/{frame}", old_name, f"{old_name}/Light/{frame}")

    info = decide(str(staging / old_name), _args(from_token="M_12 adjacent", target="M 13"))
    assert info["refusals"] == []
    new_name = "M_13_adjacent Redcat51 minicam8 2026-07-08"
    assert info["session_rename"] == (str(staging / old_name), str(staging / new_name))

    apply_one(info)

    new_frame = frame.replace("M_12 adjacent", "M 13")
    assert os.path.exists(staging / new_name / "Light" / new_frame)
    assert not os.path.exists(staging / old_name)
    con = sqlite3.connect(str(ledger))
    session, dest = con.execute("SELECT session, dest_relpath FROM files").fetchone()
    assert session == new_name and dest == f"{new_name}/Light/{new_frame}"


def test_decide_refuses_a_filed_library_session(tmp_path, monkeypatch):
    _src, _staging, lib, _ledger = _env(tmp_path, monkeypatch)
    folder = lib / "M 12 globular cluster" / "M_12_adjacent Redcat51 minicam8 2026-07-08"
    write_file(str(folder / "Light" / ADJ_V2.format(hms="22-32-49", idx=7)))

    info = decide(str(folder), _args(all=True))

    assert any("already filed in a library" in r for r in info["refusals"])
    assert "renames" not in info  # refused before the survey — nothing is touched


def test_decide_refuses_unknown_target_nothing_to_do_and_existing_destination(
    tmp_path, monkeypatch
):
    src, _s, _l, _ledger = _env(tmp_path, monkeypatch)
    folder = src / "$$TARGETNAME$$"
    blank = BLANK_V2.format(hms="22-58-53", idx=0)
    write_file(str(folder / blank))

    unknown = decide(str(folder), _args(target="NGC 44O6"))
    assert any("did you mean 'NGC_4406'" in r for r in unknown["refusals"])

    nothing = decide(str(folder), _args(from_token="M 99", target="M 12"))
    assert "nothing to do: no lights named 'M 99' under this folder" in nothing["refusals"]

    write_file(str(folder / blank.replace("LIGHT__", "LIGHT_M 12_", 1)))
    clash = decide(str(folder), _args(target="M 12"))
    assert any("destination already exists" in r for r in clash["refusals"])


def test_decide_accepts_a_single_frame_file(tmp_path, monkeypatch):
    src, _s, _l, _ledger = _env(tmp_path, monkeypatch)
    folder = src / "2026-06-07" / "LIGHT"
    blanks = [BLANK_V2.format(hms=f"22-5{i}-00", idx=i) for i in range(2)]
    for name in blanks:
        write_file(str(folder / name))

    info = decide(str(folder / blanks[0]), _args(target="M 12"))

    assert info["refusals"] == []
    assert info["folder"] == str(folder) and info["only"] == blanks[0]
    assert [o for _d, o, _n in info["renames"]] == [blanks[0]]


def test_single_file_form_renames_the_named_frame_whatever_it_says(tmp_path, monkeypatch):
    src, _s, _l, _ledger = _env(tmp_path, monkeypatch)
    folder = src / "2026-06-07" / "LIGHT"
    named = ADJ_V2.format(hms="22-32-49", idx=7)  # carries 'M_12 adjacent'
    write_file(str(folder / named))

    info = decide(str(folder / named), _args(target="M 13"))
    assert info["refusals"] == []
    assert [n for _d, _o, n in info["renames"]] == [named.replace("M_12 adjacent", "M 13")]

    same = decide(str(folder / named), _args(target="M_12 adjacent"))
    assert same["refusals"] == ["nothing to do: this frame is already named 'M_12 adjacent'"]

    write_file(str(folder / FLAT))
    flat = decide(str(folder / FLAT), _args(target="M 13"))
    assert flat["refusals"] == ["nothing to do: this file is not a light frame"]
