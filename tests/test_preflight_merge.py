"""preflight: a calibration-only staged folder merges into its existing library session."""

import os

from conftest import write_file
from preflight import calibration_folders, check_session, is_calibration_only, merge_calibration

NAME = "M_5 RASA8 ASI2600MCAir 2026-07-12"
VOCAB = dict(scopes={"RASA8"}, sensors={"ASI2600MCAir"}, combos={"RASA8_ASI2600MCAir"})


def _staged(tmp_path, with_light=False):
    spath = tmp_path / "staging" / NAME
    write_file(
        str(
            spath
            / "Flat RASA8 ASI2600MCAir 2026-07-11"
            / "Flat"
            / "Flat_0.2s_Bin1_2600MC_gain100_20260712-064000_-4.0C_0001.fit"
        )
    )
    write_file(
        str(
            spath
            / "Flat RASA8 ASI2600MCAir 2026-07-11"
            / "Dark Flat"
            / "Dark_0.2s_Bin1_2600MC_gain100_20260712-064500_-4.0C_0001.fit"
        )
    )
    if with_light:
        write_file(
            str(
                spath
                / "Light"
                / "Light_M 5_300.0s_Bin1_2600MC_gain100_20260712-220000_-4.0C_0001.fit"
            )
        )
    return spath


def _library(tmp_path, with_session=True):
    lib = tmp_path / "lib"
    (lib / "M 5 globular cluster").mkdir(parents=True)
    if with_session:
        write_file(
            str(
                lib
                / "M 5 globular cluster"
                / NAME
                / "Light"
                / "Light_M 5_300.0s_Bin1_2600MC_gain100_20260712-220000_-4.0C_0001.fit"
            )
        )
    return lib


def _check(spath, lib):
    return check_session(
        str(spath), NAME, {"M_5": "M 5 globular cluster"}, {}, library_root=str(lib), **VOCAB
    )


def test_is_calibration_only_true_for_flat_folders_only(tmp_path):
    assert is_calibration_only(str(_staged(tmp_path)))
    assert not is_calibration_only(str(_staged(tmp_path / "b", with_light=True)))
    assert calibration_folders(str(_staged(tmp_path / "c"))) == [
        "Flat RASA8 ASI2600MCAir 2026-07-11"
    ]


def test_check_session_merge_into_existing_session_is_ok_not_a_collision(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path)

    errors, warnings, infos, dest = _check(spath, lib)

    assert errors == [] and warnings == [] and dest == "M 5 globular cluster"
    assert any(i.startswith("merge: 1 Flat folder") for i in infos)


def test_check_session_merge_into_existing_flat_folder_ok_when_files_differ(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path)
    write_file(
        str(
            lib
            / "M 5 globular cluster"
            / NAME
            / "Flat RASA8 ASI2600MCAir 2026-07-11"
            / "Flat"
            / "other_0033.fit"
        )
    )

    errors, _w, infos, _d = _check(spath, lib)

    assert errors == [] and any(i.startswith("merge:") for i in infos)


def test_check_session_merge_refused_when_a_file_is_already_there(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path)
    write_file(
        str(
            lib
            / "M 5 globular cluster"
            / NAME
            / "Flat RASA8 ASI2600MCAir 2026-07-11"
            / "Flat"
            / "Flat_0.2s_Bin1_2600MC_gain100_20260712-064000_-4.0C_0001.fit"
        )
    )

    errors, _w, _i, _d = _check(spath, lib)

    assert errors and "merge collision: 1 file(s)" in errors[0]


def test_merge_calibration_into_existing_folder_moves_file_by_file(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path)
    target = lib / "M 5 globular cluster" / NAME
    write_file(str(target / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Flat" / "other_0033.fit"))

    lines = merge_calibration(str(spath), str(target))

    assert not spath.exists()
    assert sorted(os.listdir(target / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Flat")) == [
        "Flat_0.2s_Bin1_2600MC_gain100_20260712-064000_-4.0C_0001.fit",
        "other_0033.fit",
    ]
    assert len(os.listdir(target / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Dark Flat")) == 1
    assert lines[0].startswith("merge 2 file(s)")


def test_check_session_calibration_only_without_library_session_is_an_error(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path, with_session=False)

    errors, _w, _i, _d = _check(spath, lib)

    assert errors and "not in the library" in errors[0]


def test_check_session_light_session_still_collides(tmp_path):
    spath, lib = _staged(tmp_path, with_light=True), _library(tmp_path)

    errors, _w, _i, _d = _check(spath, lib)

    assert errors and errors[0].startswith("collision:")


def test_merge_calibration_moves_flat_folders_and_removes_staged_folder(tmp_path):
    spath, lib = _staged(tmp_path), _library(tmp_path)
    target = lib / "M 5 globular cluster" / NAME

    lines = merge_calibration(str(spath), str(target))

    assert not spath.exists()
    assert sorted(os.listdir(target)) == ["Flat RASA8 ASI2600MCAir 2026-07-11", "Light"]
    assert len(os.listdir(target / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Flat")) == 1
    assert len(lines) == 2 and lines[-1].startswith("rmdir")
