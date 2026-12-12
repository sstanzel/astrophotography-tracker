"""tools/where.py: the pure parts (name description, plan lookup, grouping)."""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools"))

from where import describe_name, outcome_key, plan_outcomes  # noqa: E402

LIGHT = "Light_M 35_300.0s_Bin1_2600MC_gain100_20260428-214157_-19.9C_LPI_0001.fit"


def test_describe_name_reads_type_target_and_civil_night_from_a_light():
    text = describe_name(LIGHT)

    assert text.startswith('light · asiair science · target "M 35" · 300.0s')
    assert "angle none" in text and "civil night 2026-04-28" in text


def test_describe_name_says_when_no_grammar_matches():
    assert "NO GRAMMAR MATCHES" in describe_name("2026-10-20_22-40-37__-20.00_180.00s_0000.fits")
    assert "not a FITS file" in describe_name("notes.toml")
    assert "EMPTY" in describe_name(
        "LIGHT__300.00s_Bin1x1_QHYminiCam8M_gain78_2026-07-12_10-31-00_deg_-20.00C__HFR_RMS_L_0000.fits"
    )


def _session(**extra):
    rec = {"relpath": "Autorun/Light/M 35/" + LIGHT}
    base = {
        "source": "air",
        "name": "M_35 RASA8 ASI2600MCAir 2026-04-28",
        "night": dt.date(2026, 4, 28),
        "lights": [rec],
        "flats": [],
        "darkflats": [],
        "logs": [],
    }
    return {**base, **extra}, rec


def test_plan_outcomes_reports_a_session_already_in_the_library():
    sess, rec = _session(status="already", status_note="already in library — timestamps match")
    plan = {"sessions": [sess], "quarantine": [], "unmapped": [], "unattached": []}

    out = plan_outcomes({"air": {}}, {"plan": plan})

    assert out[("air", rec["relpath"])] == (
        "M_35 RASA8 ASI2600MCAir 2026-04-28: nothing to copy — "
        "already in library — timestamps match"
    )


def test_plan_outcomes_reports_copy_decision_and_scan_set_asides():
    sess, rec = _session(status="new")
    sess["files"] = [{"rec": rec, "decision": "copy", "note": "", "dest_rel": "S/Light/x.fit"}]
    plan = {
        "sessions": [sess],
        "quarantine": [],
        "unmapped": [{"source": "air", "cam": "X", "records": [{"relpath": "a.fit"}]}],
        "unattached": [{"source": "air", "relpath": "f.fit", "reason": "no host"}],
    }
    scans = {"air": {"non_science": [{"relpath": "snap.fit"}], "ignored": [{"relpath": "x.txt"}]}}

    out = plan_outcomes(scans, {"plan": plan})

    assert out[("air", rec["relpath"])].endswith(": copy → S/Light/x.fit")
    assert out[("air", "snap.fit")].startswith("left at source")
    assert out[("air", "a.fit")].startswith("unmapped") and "'X'" in out[("air", "a.fit")]
    assert out[("air", "f.fit")] == "unattached — no host"


def test_outcome_key_groups_by_decision_without_the_per_file_destination():
    assert outcome_key({"plan": "S: copy → S/Light/a.fit", "name": ""}) == "S: copy"
    assert outcome_key({"name": "x", "session": "S", "origin": ["run 1, copied …"]}) == (
        "S: imported by intake"
    )
