"""NINA's BAD_ reject marker and the case of the Rejected folder.

The names are the nine real November 2026 frames NINA's Image History marked
with its thumbs-down control (found 2026-12-12 in the import area; see
astro_tools/2026-12-12 culling tools survey.md).
"""

import os

import pytest

import fits_parser
import intake
from conftest import write_file
from intake_scan import scan_source
from preflight import check_session
from retarget import retargeted_name
from scan import walk_fits
from test_intake_copy import LIGHT, make_args, make_env, scan_all

REAL_MARKED_LIGHTS = [
    "BAD_LIGHT_M 31_300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-09_21-29-31_163.81deg_-20.00C__HFR4.45_RMS0.00_None_0000.fits",
    "BAD_LIGHT_M 71_300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-16_20-10-06_230.10deg_-20.00C__HFR17.62_RMS28.88_None_0038.fits",
    "BAD_LIGHT_M 71_300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-16_19-59-22_230.10deg_-20.00C__HFR18.74_RMS31.90_None_0036.fits",
    "BAD_LIGHT_M 71_300.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-16_19-53-33_230.10deg_-20.00C__HFR17.17_RMS26.04_None_0035.fits",
    "BAD_LIGHT_M 31_360.00s_Bin1x1_QHYminiCam8M_gain78_2026-11-09_21-47-52_40.54deg_-19.90C__HFR0.00_RMS0.00_L_0001.fits",
    "BAD_LIGHT_M 31_360.00s_Bin1x1_QHYminiCam8M_gain78_2026-11-09_21-28-02_40.54deg_-20.00C__HFR2.65_RMS189.78_L_0000.fits",
    "BAD_LIGHT_M 71_90.00s_Bin1x1_ZWO ASI585MC Pro_gain200_2026-11-10_18-20-03_deg_-19.10C__HFR2.39_RMS1.03_SA100_0003.fits",
    "BAD_LIGHT_M 71_90.00s_Bin1x1_ZWO ASI585MC Pro_gain200_2026-11-10_18-12-52_deg_-19.60C__HFR6.53_RMS41.17_SA100_0002.fits",
]
REAL_MARKED_SNAPSHOT = (
    "BAD_SNAPSHOT_Snapshot_5.00s_Bin1x1_Poseidon-C PRO_gain125_2026-11-10_17-51-42_"
    "163.81deg_-20.10C__HFR7.27_RMS0.00_None_0000.fits"
)


# --------------------------------------------------------------------------
# fits_parser
# --------------------------------------------------------------------------
@pytest.mark.parametrize("name", REAL_MARKED_LIGHTS)
def test_marked_name_parses_like_its_unmarked_form(name):
    marked = fits_parser.parse(name)
    bare = fits_parser.parse(fits_parser.strip_reject_marker(name))

    assert marked is not None and bare is not None
    assert marked.re is bare.re is fits_parser.NINA_V2
    assert fits_parser.frame_kind(marked) == "light"
    assert marked.group("marked") == "BAD_" and bare.group("marked") is None
    strip = lambda d: {k: v for k, v in d.items() if k != "marked"}  # noqa: E731
    assert strip(marked.groupdict()) == strip(bare.groupdict())
    assert fits_parser.is_marked_bad(name)
    assert not fits_parser.is_marked_bad(fits_parser.strip_reject_marker(name))


def test_marker_on_an_asiair_name_parses_too():
    name = "BAD_" + LIGHT.format(i=1)
    m = fits_parser.parse(name)
    assert m is not None and m.re is fits_parser.ASIAIR_SCI and m.group("target") == "M 5"


def test_marked_snapshot_stays_non_science():
    assert fits_parser.is_non_science(REAL_MARKED_SNAPSHOT)
    assert fits_parser.parse(REAL_MARKED_SNAPSHOT) is None


def test_badly_named_frame_without_underscore_is_not_marked():
    # Only the exact NINA prefix counts; a target that starts "BAD" does not.
    assert not fits_parser.is_marked_bad("BADLIGHT_x.fits")
    assert fits_parser.is_marked_bad("bad_LIGHT_x.fits")  # any case


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("Rejected", True),
        ("rejected", True),  # PixInsight Blink / ImageAnalysis default
        ("REJECTED", True),
        ("Light/rejected", True),
        ("Rejected/sub", True),
        (".", False),
        ("Light", False),
        ("Rejected old", False),  # whole components only
        ("PI Process/registered", False),
    ],
)
def test_in_rejected_dir(rel, expected):
    assert fits_parser.in_rejected_dir(rel) is expected


def test_retarget_keeps_the_marker():
    # Span-based renames must keep BAD_ and cut at the right place.
    new = retargeted_name(REAL_MARKED_LIGHTS[1], "M 72")
    assert new.startswith("BAD_LIGHT_M 72_300.00s_")
    assert fits_parser.parse(new).group("target") == "M 72"


# --------------------------------------------------------------------------
# scan (the library count)
# --------------------------------------------------------------------------
def test_walk_fits_counts_lowercase_rejected_and_marked_frames(tmp_path):
    sess = tmp_path / "M_5 RASA8 ASI2600MCAir 2026-07-08"
    write_file(str(sess / "Light" / LIGHT.format(i=0)))  # kept
    write_file(str(sess / "rejected" / LIGHT.format(i=1)))  # PixInsight's folder
    write_file(str(sess / "Rejected" / LIGHT.format(i=2)))  # the convention
    write_file(str(sess / "Light" / ("BAD_" + LIGHT.format(i=3))))  # marked, misplaced

    seen = {os.path.basename(p): rej for p, rej, m in walk_fits(str(sess)) if m is not None}

    assert seen == {
        LIGHT.format(i=0): False,
        LIGHT.format(i=1): True,
        LIGHT.format(i=2): True,
        "BAD_" + LIGHT.format(i=3): True,
    }


# --------------------------------------------------------------------------
# intake
# --------------------------------------------------------------------------
def test_intake_classifies_marked_light_as_rejected_science(tmp_path):
    root = tmp_path / "nina"
    for name in REAL_MARKED_LIGHTS[1:4]:
        write_file(str(root / "2026-11-16" / "LIGHT" / name))
    write_file(str(root / "2026-11-10" / "SNAPSHOT" / REAL_MARKED_SNAPSHOT))
    write_file(
        str(
            root
            / "2026-11-16"
            / "FLAT"
            / "BAD_FLAT__1.20s_Bin1x1_Poseidon-C PRO_gain125_2026-11-17_08-00-00_"
            "230.10deg_-20.00C__HFR_RMS_None_0001.fits"
        )
    )
    source = {"id": "mele", "label": "test", "path": str(root), "layout": "nina"}

    scan = scan_source(source, {"copy_chn_logs": False})

    lights = [r for r in scan["science"] if r["kind"] == "light"]
    assert len(lights) == 3 and all(r["rejected"] for r in lights)
    assert all(r["target"] == "M 71" for r in lights)
    assert len(scan["non_science"]) == 1  # the snapshot
    assert [r["reason"] for r in scan["quarantine"]] == [
        "marked BAD_ in NINA but not a light — delete it, or remove the BAD_ prefix to keep it"
    ]


def test_apply_stages_marked_lights_into_rejected(tmp_path, monkeypatch):
    cfg = make_env(tmp_path, monkeypatch, n_lights=3)
    src = tmp_path / "device" / "Autorun" / "Light" / "M 5"
    os.rename(src / LIGHT.format(i=1), src / ("BAD_" + LIGHT.format(i=1)))
    scans = scan_all(cfg)

    ctx = intake.decide(cfg, make_args(), scans)
    code = intake.run_apply(cfg, make_args(), scans, ctx)

    assert code == 0
    sdir = tmp_path / "staging" / "M_5 RASA8 ASI2600MCAir 2026-07-08"
    assert sorted(os.listdir(sdir / "Light")) == [LIGHT.format(i=0), LIGHT.format(i=2)]
    assert os.listdir(sdir / "Rejected") == ["BAD_" + LIGHT.format(i=1)]


# --------------------------------------------------------------------------
# preflight
# --------------------------------------------------------------------------
def test_preflight_warns_about_marked_frame_outside_rejected(tmp_path):
    name = "M_5 RASA8 ASI2600MCAir 2026-07-08"
    spath = tmp_path / "staging" / name
    write_file(str(spath / "Light" / LIGHT.format(i=0)))
    write_file(str(spath / "Light" / ("BAD_" + LIGHT.format(i=1))))
    write_file(str(spath / "Rejected" / ("BAD_" + LIGHT.format(i=2))))
    write_file(str(spath / f"{name} notes.toml"), "culled = false\n")

    _e, warnings, infos, _d = check_session(
        str(spath),
        name,
        {"M_5": "M 5 globular cluster"},
        {},
        scopes={"RASA8"},
        sensors={"ASI2600MCAir"},
        combos={"RASA8_ASI2600MCAir"},
        library_root=str(tmp_path / "lib"),
    )

    marked = [w for w in warnings if "BAD_" in w]
    assert len(marked) == 1 and marked[0].startswith("1 frame(s) marked BAD_")
    assert any("rejected: 2" in i for i in infos)
