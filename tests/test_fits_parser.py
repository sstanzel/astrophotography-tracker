"""Filename-grammar tests for fits_parser (the NINA v2 optional HFR/RMS block)."""

import pytest

import fits_parser

STEM = "FLAT_FlatWizard_0.16s_Bin1x1_QHYminiCam8M_gain78_2026-10-29_07-36-14_"


@pytest.mark.parametrize(
    ("tail", "rot", "filt", "hfr"),
    [
        ("40.54deg_-20.00C__HFR_RMS0.00_L_0007.fits", "40.54", "L", ""),  # long form
        ("40.54deg_-20.00C__HFR2.83_RMS0.42__0007.fits", "40.54", "", "2.83"),
        ("40.54deg_-20.00C_L_0007.fits", "40.54", "L", None),  # short, filter
        ("40.54deg_-20.00C__0007.fits", "40.54", "", None),  # short, empty filter
        ("40.54deg_-20.00C__L_0007.fits", "40.54", "L", None),  # short, double underscore kept
        ("deg_-20.00C_L_0007.fits", "", "L", None),  # short, no rotator
        ("B_40.54deg_-10.00C_B_0007.fits", "40.54", "B", None),  # filter before the angle
    ],
)
def test_parse_nina_v2_accepts_long_and_short_tails(tail, rot, filt, hfr):
    m = fits_parser.parse(STEM + tail)

    assert m is not None and m.re is fits_parser.NINA_V2
    assert (m.group("rot"), m.group("filter"), m.group("hfr")) == (rot, filt, hfr)
    assert (m.group("temp"), m.group("idx"), m.group("gain")) == (
        tail.split("deg_")[1].split("C_")[0],
        "0007",
        "78",
    )


def test_parse_nina_v2_short_light_keeps_target_and_exposure():
    name = "LIGHT_M 31_180.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-10_21-00-00_163.81deg_-20.00C__0003.fits"

    m = fits_parser.parse(name)

    assert (m.group("target"), m.group("exp"), m.group("cam")) == (
        "M 31",
        "180.00",
        "Poseidon-C PRO",
    )


def test_parse_nina_stock_pattern_still_matches_no_grammar():
    assert fits_parser.parse("2026-10-20_22-40-37__-20.00_180.00s_0000.fits") is None
