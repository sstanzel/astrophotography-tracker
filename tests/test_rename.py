"""rename.py — header-driven renames of NINA default-pattern names: helpers and applies."""

import argparse
import os

import pytest

import astro_config
import fits_parser
import intake_ledger
import rename
import retarget
from rename import decide, image_type, read_header, rebuilt_name, survey
from retarget import apply_one

DEFAULT = "2026-10-20_22-40-37__-20.00_180.00s_0000.fits"
EXPECTED = (
    "LIGHT_NGC 7380_180.00s_Bin1x1_Poseidon-C PRO_gain100_2026-10-20_22-40-37_246.47deg"
    "_-20.00C__HFR_RMS_None_0000.fits"
)
NAMED_V2 = (
    "LIGHT_IC 5146_180.00s_Bin1x1_Poseidon-C PRO_gain125_2026-10-17_21-56-05_246.47deg"
    "_-20.00C__HFR4.05_RMS2.44_None_0180.fits"
)
CARDS = {
    "IMAGETYP": "LIGHT",
    "EXPOSURE": 180.0,
    "DATE-LOC": "2026-10-20T22:40:37.5590815",
    "XBINNING": 1,
    "YBINNING": 1,
    "GAIN": 100,
    "INSTRUME": "Poseidon-C PRO",
    "CCD-TEMP": -20.0,
    "OBJECT": "NGC 7380",
    "ROTATOR": 246.470001220703,
}
VOCAB = {
    "targets": {"NGC_7380": "NGC 7380 Wizard Nebula"},
    "scopes": set(),
    "sensors": set(),
    "combos": set(),
}


def _card(key: str, value) -> str:
    if isinstance(value, str):
        body = f"'{value.replace(chr(39), chr(39) * 2)}'"
    else:
        body = f"{value}"
    return f"{key:<8}= {body:<20} / comment".ljust(80)[:80]


def write_fits(path: str, cards: dict) -> None:
    """A header-only FITS file (NAXIS=0) with the given cards, padded to a block."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = _card("SIMPLE", "T") + _card("BITPIX", 16) + _card("NAXIS", 0)
    for key, value in cards.items():
        text += _card(key, value)
    text += "END".ljust(80)
    text += " " * (-len(text) % rename.FITS_BLOCK)
    with open(path, "wb") as fh:
        fh.write(text.encode("ascii"))


# --- pure helpers -----------------------------------------------------------


def test_read_header_types_values_and_stops_at_end(tmp_path):
    path = str(tmp_path / DEFAULT)
    write_fits(path, {**CARDS, "OBJECT": "O'Neill"})
    cards = read_header(path)
    assert cards["EXPOSURE"] == 180.0 and cards["GAIN"] == 100
    assert cards["INSTRUME"] == "Poseidon-C PRO" and cards["OBJECT"] == "O'Neill"
    assert "END" not in cards


def test_rebuilt_name_matches_the_rig_convention_and_round_trips():
    new = rebuilt_name(DEFAULT, CARDS)
    assert new == EXPECTED
    m = fits_parser.parse(new)
    assert m.re is fits_parser.NINA_V2 and fits_parser.frame_kind(m) == "light"


def test_rebuilt_name_without_rotator_or_filter_wheel_writes_nina_empties():
    cards = {k: v for k, v in CARDS.items() if k != "ROTATOR"}
    assert "_deg_-20.00C__HFR_RMS_None_0000" in rebuilt_name(DEFAULT, cards)
    cards["FILTER"] = "Ha"
    assert rebuilt_name("2026-10-20_22-40-37_Ha_-20.00_180.00s_0000.fits", cards).endswith(
        "_Ha_0000.fits"
    )


def test_rebuilt_name_refuses_header_that_disagrees_with_the_name():
    with pytest.raises(ValueError, match="DATE-LOC"):
        rebuilt_name(DEFAULT, {**CARDS, "DATE-LOC": "2026-10-20T22:40:38.0"})
    with pytest.raises(ValueError, match="exposure"):
        rebuilt_name(DEFAULT, {**CARDS, "EXPOSURE": 120.0})
    with pytest.raises(ValueError, match="CCD-TEMP"):
        rebuilt_name(DEFAULT, {**CARDS, "CCD-TEMP": -19.0})
    with pytest.raises(ValueError, match="header lacks"):
        rebuilt_name(DEFAULT, {k: v for k, v in CARDS.items() if k != "INSTRUME"})


def test_rebuilt_name_refuses_snapshots_and_non_default_names():
    with pytest.raises(ValueError, match="not a science frame"):
        rebuilt_name(DEFAULT, {**CARDS, "IMAGETYP": "SNAPSHOT"})
    with pytest.raises(ValueError, match="default pattern"):
        rebuilt_name(NAMED_V2, CARDS)
    assert image_type({"IMAGETYP": "Dark Flat"}) == "DARKFLAT"


def test_survey_leaves_named_snapshot_and_foreign_files_alone(tmp_path):
    d = str(tmp_path / "LIGHT")
    write_fits(os.path.join(d, DEFAULT), CARDS)
    write_fits(os.path.join(d, NAMED_V2), CARDS)
    write_fits(
        os.path.join(d, "2026-10-20_22-22-29__-20.00_5.00s_0000.fits"),
        {**CARDS, "IMAGETYP": "SNAPSHOT"},
    )
    write_fits(  # NINA's snapshot tool: IMAGETYP LIGHT, OBJECT "Snapshot"
        os.path.join(d, "2026-10-20_22-22-30__-20.00_5.00s_0001.fits"),
        {**CARDS, "OBJECT": "Snapshot", "DATE-LOC": "2026-10-20T22:22:30.0"},
    )
    write_fits(os.path.join(d, "something_else.fits"), CARDS)
    sv = survey(d)
    assert [(o, n) for _d, o, n in sv["renames"]] == [(DEFAULT, EXPECTED)]
    assert sv["left"] == {
        "already named (a grammar parses them)": 1,
        "snapshots/previews": 2,
        "not NINA's default pattern": 1,
    }
    assert sv["targets"] == {"NGC 7380": 1}


# --- decide / apply ---------------------------------------------------------


def _args(**overrides):
    base = dict(apply=True, verbose=False, config="x")
    base.update(overrides)
    return argparse.Namespace(**base)


def _env(tmp_path, monkeypatch, vocab=VOCAB):
    src = tmp_path / "imports" / "Mele1_data" / "NINA"
    lib = tmp_path / "lib"
    staging = lib / "_sessions to organize"
    ledger = tmp_path / "ledger.db"
    cfg = {
        "settings": {"staging": str(staging), "ledger": str(ledger)},
        "sources": [{"id": "mele1", "label": "t", "path": str(src), "layout": "nina"}],
        "rigs": [],
        "ignores": [],
    }
    monkeypatch.setattr(rename, "load_intake_config", lambda path: cfg)
    monkeypatch.setattr(rename, "resolve_staging", lambda settings: str(staging))
    monkeypatch.setattr(rename, "resolve_ledger", lambda settings: str(ledger))
    monkeypatch.setattr(rename, "load_registry_vocab", lambda: vocab)
    monkeypatch.setattr(
        astro_config,
        "load_libraries",
        lambda config_path=None: [{"label": "Stream", "path": str(lib), "role": "working"}],
    )
    monkeypatch.setattr(astro_config, "log_actions", lambda script, lines: None)
    return src, lib, ledger


def test_apply_renames_a_default_named_dump_and_repaths_its_ledger_row(tmp_path, monkeypatch):
    src, _lib, ledger = _env(tmp_path, monkeypatch)
    night = src / "2026-10-20" / "LIGHT"
    write_fits(str(night / DEFAULT), CARDS)
    second = "2026-10-20_22-44-01__-20.00_180.00s_0001.fits"
    write_fits(str(night / second), {**CARDS, "DATE-LOC": "2026-10-20T22:44:01.1"})
    con = intake_ledger.open_ledger(str(ledger))
    run = intake_ledger.begin_run(con, "test")
    rel = f"2026-10-20/LIGHT/{DEFAULT}"
    intake_ledger.record_copy(
        con, run, "mele1", {"relpath": rel, "size": 1, "mtime_ns": 1}, "S", "S/Light/x", "sha"
    )
    con.close()

    info = decide(str(night), _args())
    assert info["refusals"] == [] and len(info["renames"]) == 2
    assert info["location"]["kind"] == "source" and len(info["ledger_rows"]) == 1
    apply_one(info)

    assert sorted(os.listdir(night)) == sorted(
        [EXPECTED, EXPECTED.replace("22-40-37", "22-44-01").replace("0000", "0001")]
    )
    con = intake_ledger.open_ledger(str(ledger))
    assert con.execute("SELECT relpath FROM files").fetchone()[0] == f"2026-10-20/LIGHT/{EXPECTED}"
    con.close()
    # idempotent: a second decide finds nothing left to rename
    again = decide(str(night), _args())
    assert again["renames"] == [] and "nothing to rename" in again["refusals"][0]


def test_decide_notes_an_unregistered_target_but_does_not_refuse(tmp_path, monkeypatch):
    src, _lib, _ledger = _env(tmp_path, monkeypatch, vocab={**VOCAB, "targets": {}})
    night = src / "2026-10-20" / "LIGHT"
    write_fits(str(night / DEFAULT), CARDS)
    info = decide(str(night), _args(apply=False))
    assert info["refusals"] == []
    assert any("not in the registry" in n and "NGC 7380" in n for n in info["notes"])


def test_decide_refuses_a_filed_library_session_and_an_existing_destination(tmp_path, monkeypatch):
    src, lib, _ledger = _env(tmp_path, monkeypatch)
    filed = (
        lib / "NGC 7380 Wizard Nebula" / "NGC_7380 Pleiades111 PoseidonCPro 2026-10-20" / "Light"
    )
    write_fits(str(filed / DEFAULT), CARDS)
    assert "never renamed" in decide(str(filed), _args())["refusals"][0]

    night = src / "2026-10-20" / "LIGHT"
    write_fits(str(night / DEFAULT), CARDS)
    write_fits(str(night / EXPECTED), CARDS)
    info = decide(str(night), _args())
    assert any("destination already exists" in r for r in info["refusals"])


def test_decide_accepts_a_single_frame_file(tmp_path, monkeypatch):
    src, _lib, _ledger = _env(tmp_path, monkeypatch)
    night = src / "2026-10-20" / "LIGHT"
    write_fits(str(night / DEFAULT), CARDS)
    write_fits(
        str(night / "2026-10-20_22-44-01__-20.00_180.00s_0001.fits"),
        {**CARDS, "DATE-LOC": "2026-10-20T22:44:01.1"},
    )
    info = decide(str(night / DEFAULT), _args())
    assert info["only"] == DEFAULT and len(info["renames"]) == 1
    assert retarget.classify_location(str(night), {"sources": []}, None, [])["kind"] == "elsewhere"
