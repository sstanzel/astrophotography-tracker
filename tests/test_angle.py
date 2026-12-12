"""angle.py: writing a rotator angle into flat names that carry none."""

import pytest

import fits_parser
from angle import angled_name, one_orientation, session_folder, survey

NINA_FLAT = "FLAT_FlatWizard_0.16s_Bin1x1_QHYminiCam8M_gain78_2026-10-29_07-36-14_deg_-20.00C__HFR_RMS0.00_L_0000.fits"
NINA_FLAT_FILTER_MID = "FLAT_FlatWizard_2.94s_Bin1x1_QHYminiCam8M_gain200_2026-06-08_08-54-23_B_deg_-10.00C__HFR_RMS0.00_B_0018.fits"
NINA_DARK = NINA_FLAT.replace("FLAT_", "DARK_", 1)
AIR_FLAT = "Flat_433.3ms_Bin1_2600MC_gain100_20260712-063525_21.0C_LPI_0001.fit"


def test_angled_name_fills_empty_nina_token_with_two_decimals():
    new = angled_name(NINA_FLAT, 40.54)

    assert new == NINA_FLAT.replace("_deg_", "_40.54deg_")
    assert fits_parser.parse(new).group("rot") == "40.54"


def test_angled_name_keeps_filter_written_before_the_angle():
    new = angled_name(NINA_FLAT_FILTER_MID, 40.5)

    assert "_B_40.50deg_-10.00C__" in new


def test_angled_name_inserts_token_before_temperature_on_asiair_name():
    assert angled_name(AIR_FLAT, 272.0) == AIR_FLAT.replace("_21.0C_", "_272deg_21.0C_")


@pytest.mark.parametrize(
    "name",
    [NINA_FLAT.replace("_deg_", "_40.54deg_"), NINA_DARK, NINA_FLAT.replace("FLAT_", "LIGHT_", 1)],
)
def test_angled_name_leaves_angled_flats_darks_and_lights_alone(name):
    assert angled_name(name, 12.0) is None


def test_one_orientation_accepts_a_meridian_flip_and_refuses_two_targets():
    assert one_orientation([273.9, 273.9, 92.7]) == 273.9
    assert one_orientation([251.3, 325.0]) is None
    assert one_orientation([]) is None


def test_session_folder_finds_the_enclosing_session(tmp_path):
    sess = tmp_path / "M 101 Pinwheel Galaxy" / "M_101 Pleiades111 PoseidonCPro 2026-06-05"
    flat = sess / "Flat Pleiades111 PoseidonCPro 2026-06-06" / "Flat"
    flat.mkdir(parents=True)

    assert session_folder(str(flat)) == str(sess)
    assert session_folder(str(tmp_path)) is None


def test_survey_selects_only_flats_without_an_angle(tmp_path):
    for name in (NINA_FLAT, NINA_DARK, NINA_FLAT.replace("_deg_", "_40.54deg_"), "notes.txt"):
        (tmp_path / name).write_text("")

    result = survey(str(tmp_path), None)

    assert [n for _d, n in result["flats"]] == [NINA_FLAT]
    assert sum(result["left"].values()) == 2
