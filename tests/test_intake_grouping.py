"""Grouping tests: sessions, hosts, dark-flat heuristic, filters, logs."""

import datetime as dt

import pytest

from intake_scan import group_sessions, log_night, session_folder_name

RIG = {
    "source": "air",
    "camera": "2600MC",
    "scope": "RASA8",
    "sensor": "ASI2600MCAir",
    "adjacent": False,
    "from": None,
    "to": None,
}
ADJ_RIG = {
    **RIG,
    "source": "mele",
    "camera": "QHYminiCam8M",
    "scope": "Redcat51",
    "sensor": "minicam8",
    "adjacent": True,
}
RIGS = [RIG, ADJ_RIG]


def rec(kind, target, ts, cam="2600MC", exp="300.0", unit="s", relpath=None, size=100):
    """A minimal science record as scan_source() would emit it."""
    from intake_scan import civil_night

    return {
        "relpath": relpath or f"Autorun/{kind}/{target or 'x'}/{ts:%H%M%S}.fit",
        "size": size,
        "mtime_ns": 0,
        "kind": kind,
        "grammar": "test",
        "cam": cam,
        "target": target,
        "ts": ts,
        "night": civil_night(ts),
        "exp": exp,
        "unit": unit,
        "gain": "100",
        "temp": "-20.0",
    }


def scan_of(science, logs=()):
    return {"science": list(science), "logs": list(logs)}


NIGHT = dt.datetime(2026, 7, 8, 22, 0)


def test_group_sessions_one_target_night_makes_one_session():
    scans = {
        "air": scan_of([rec("light", "M 5", NIGHT), rec("light", "M 5", NIGHT.replace(hour=23))])
    }

    plan = group_sessions(scans, RIGS)

    assert len(plan["sessions"]) == 1
    sess = plan["sessions"][0]
    assert sess["name"] == "M_5 RASA8 ASI2600MCAir 2026-07-08"
    assert len(sess["lights"]) == 2
    assert plan["selected"] == 2


def test_group_sessions_after_midnight_lights_join_the_same_night():
    scans = {
        "air": scan_of(
            [
                rec("light", "M 5", NIGHT),
                rec("light", "M 5", dt.datetime(2026, 7, 9, 1, 30)),
            ]
        )
    }

    plan = group_sessions(scans, RIGS)

    assert len(plan["sessions"]) == 1
    assert plan["sessions"][0]["night"] == dt.date(2026, 7, 8)


def test_group_sessions_flats_attach_to_last_ending_session():
    scans = {
        "air": scan_of(
            [
                rec("light", "M 5", NIGHT),  # ends first
                rec("light", "M 13", dt.datetime(2026, 7, 9, 3, 0)),  # last-ending
                rec("flat", "", dt.datetime(2026, 7, 9, 7, 0), exp="0.108", unit="s"),
            ]
        )
    }

    plan = group_sessions(scans, RIGS)

    by_name = {s["name"]: s for s in plan["sessions"]}
    assert len(by_name["M_13 RASA8 ASI2600MCAir 2026-07-08"]["flats"]) == 1
    assert len(by_name["M_5 RASA8 ASI2600MCAir 2026-07-08"]["flats"]) == 0


def test_group_sessions_dark_at_flat_exposure_becomes_darkflat():
    scans = {
        "air": scan_of(
            [
                rec("light", "M 5", NIGHT),
                rec("flat", "", NIGHT.replace(hour=19), exp="108.3", unit="ms"),
                rec("dark", "", NIGHT.replace(hour=20), exp="108.3", unit="ms"),
                rec("dark", "", NIGHT.replace(hour=21), exp="300.0", unit="s"),
            ]
        )
    }

    plan = group_sessions(scans, RIGS)

    sess = plan["sessions"][0]
    assert len(sess["flats"]) == 1 and len(sess["darkflats"]) == 1
    assert len(plan["calibration"]) == 1  # the 300 s dark is library material
    assert plan["calibration"][0]["source"] == "air"


def test_group_sessions_adjacent_rig_appends_suffix():
    scans = {"mele": scan_of([rec("light", "M 12", NIGHT, cam="QHYminiCam8M")])}

    plan = group_sessions(scans, RIGS)

    assert plan["sessions"][0]["name"] == "M_12_adjacent Redcat51 minicam8 2026-07-08"


def test_group_sessions_target_spelling_variants_merge():
    # "M 12" and "M_12" normalize to the same session — never two folders.
    scans = {
        "air": scan_of(
            [
                rec("light", "M 12", NIGHT),
                rec("light", "M_12", NIGHT.replace(hour=23)),
            ]
        )
    }

    plan = group_sessions(scans, RIGS)

    assert len(plan["sessions"]) == 1
    assert len(plan["sessions"][0]["lights"]) == 2


def test_group_sessions_adjacent_suffix_not_doubled():
    # NINA target names like "M 106 adjacent" already carry the suffix.
    scans = {"mele": scan_of([rec("light", "M 106 adjacent", NIGHT, cam="QHYminiCam8M")])}

    plan = group_sessions(scans, RIGS)

    assert plan["sessions"][0]["name"] == "M_106_adjacent Redcat51 minicam8 2026-07-08"


def test_group_sessions_unmapped_camera_reported_not_guessed():
    scans = {"air": scan_of([rec("light", "M 5", NIGHT, cam="MysteryCam")])}

    plan = group_sessions(scans, RIGS)

    assert not plan["sessions"]
    assert plan["unmapped"][0]["cam"] == "MysteryCam"
    assert len(plan["unmapped"][0]["records"]) == 1


def test_group_sessions_no_target_light_quarantined():
    scans = {"air": scan_of([rec("light", "", NIGHT)])}

    plan = group_sessions(scans, RIGS)

    assert not plan["sessions"]
    assert plan["quarantine"][0]["reason"] == "light frame with no target token"


def test_group_sessions_flats_without_lights_unattached():
    scans = {"air": scan_of([rec("flat", "", NIGHT, exp="0.1", unit="s")])}

    plan = group_sessions(scans, RIGS)

    assert not plan["sessions"]
    assert "no light session" in plan["unattached"][0]["reason"]


def test_group_sessions_night_filter_counts_filtered_out():
    scans = {
        "air": scan_of(
            [
                rec("light", "M 5", NIGHT),
                rec("light", "M 5", dt.datetime(2026, 6, 1, 22, 0)),
            ]
        )
    }

    plan = group_sessions(scans, RIGS, since=dt.date(2026, 7, 1))

    assert plan["selected"] == 1
    assert plan["filtered_out"] == 1
    assert len(plan["sessions"]) == 1


def test_group_sessions_logs_attach_to_nights_last_session():
    logs = [
        {"relpath": "log/Autorun_Log_2026-07-08_223348.txt", "size": 10, "mtime_ns": 0},
        {"relpath": "log/PHD2_GuideLog_2026-07-09_013000.txt", "size": 10, "mtime_ns": 0},
        {"relpath": "log/Autorun_Log_2026-01-01_010101.txt", "size": 10, "mtime_ns": 0},
    ]
    scans = {
        "air": scan_of(
            [rec("light", "M 5", NIGHT), rec("light", "M 13", dt.datetime(2026, 7, 9, 2, 0))],
            logs,
        )
    }

    plan = group_sessions(scans, RIGS)

    by_name = {s["name"]: s for s in plan["sessions"]}
    assert len(by_name["M_13 RASA8 ASI2600MCAir 2026-07-08"]["logs"]) == 2
    assert len(by_name["M_5 RASA8 ASI2600MCAir 2026-07-08"]["logs"]) == 0
    # The January log has no session that night → unattached.
    assert any("no light session" in r["reason"] for r in plan["unattached"])


def test_log_night_parses_asiair_stamp():
    assert log_night("Autorun_Log_2026-04-20_081910.txt") == dt.date(2026, 4, 19)
    assert log_night("PHD2_GuideLog_2026-04-20_214532.txt") == dt.date(2026, 4, 20)
    assert log_night("Autorun_Log_garbled.txt") is None


def test_session_folder_name_matches_grammar():
    from scan import SESSION_RE

    name = session_folder_name("M 5", RIG, dt.date(2026, 7, 8))

    assert name == "M_5 RASA8 ASI2600MCAir 2026-07-08"
    assert SESSION_RE.match(name)


# --- calibration sets: the hand-filing destination hint -------------------

from intake_scan import calibration_sets, temperature_folder  # noqa: E402

MELE_RIG = {
    **RIG,
    "source": "mele",
    "camera": "Poseidon-C PRO",
    "scope": "Pleiades111",
    "sensor": "PoseidonCPro",
}


def cal_rec(kind, ts, temp, cam="Poseidon-C PRO", exp="180.00", unit="s", gain="125"):
    """A calibration-bucket record as group_sessions() tags it (source added)."""
    r = rec(kind, "", ts, cam=cam, exp=exp, unit=unit)
    r.update(source="mele", gain=gain, temp=temp)
    return r


def test_temperature_folder_bins_mean_to_nearest_step_within_tolerance():
    assert temperature_folder([-19.9, -20.0, -20.0]) == "-20C"
    assert temperature_folder([-10.0, -8.9]) == "-10C"
    assert temperature_folder([-7.6, -7.4]) == "-10C"  # mean rounds to the nearest 5


def test_temperature_folder_drifting_set_has_no_bin_and_empty_is_none():
    # ±3 °C of the bin (the [dark_bins] default): these two real Mele1 sets
    # drift past it and are reported for a hand decision, never auto-filed.
    assert temperature_folder([-9.3, -2.4]) is None
    assert temperature_folder([-14.4, -9.9]) is None
    assert temperature_folder([23.8, 37.6]) is None
    assert temperature_folder([]) is None
    loose = {"step_c": 5.0, "tolerance_c": 6.0, "edge_warn_c": 1.0}
    assert temperature_folder([-9.3, -2.4], loose) == "-5C"


def test_calibration_sets_dark_destination_follows_library_tree():
    # 22:00 and 23:30 on the same evening → one civil night (2026-07-08)
    recs = [
        cal_rec("dark", NIGHT, "-19.9"),
        cal_rec("dark", NIGHT.replace(hour=23, minute=30), "-20.0"),
    ]

    sets = calibration_sets(recs, [MELE_RIG])

    assert len(sets) == 1
    assert sets[0]["destination"] == (
        "_Calibration Library/Dark/PoseidonCPro/-20C/Gain125/180s/Dark 2026-07-08/"
    )
    assert sets[0]["temp"] == "-20…-19.9"  # the range display is unchanged


def test_calibration_sets_bias_destination_has_no_temp_or_exposure_level():
    recs = [cal_rec("bias", NIGHT, "-20.0", exp="0.001", unit="s")]

    sets = calibration_sets(recs, [MELE_RIG])

    assert sets[0]["destination"] == "_Calibration Library/Bias/PoseidonCPro/Gain125/2026-07-08/"


def test_calibration_sets_unmapped_camera_has_no_destination():
    recs = [cal_rec("dark", NIGHT, "-20.0", cam="ZWO ASI220MM Mini")]

    sets = calibration_sets(recs, [MELE_RIG])

    assert sets[0]["destination"] is None


def test_calibration_sets_millisecond_dark_has_no_destination():
    # A ms dark that found no flat to pair with is not library material.
    recs = [cal_rec("dark", NIGHT, "25.0", exp="25.0", unit="ms")]

    sets = calibration_sets(recs, [MELE_RIG])

    assert sets[0]["destination"] is None


def test_calibration_sets_unreadable_gain_has_no_destination():
    recs = [cal_rec("dark", NIGHT, "-20.0", gain="?")]

    sets = calibration_sets(recs, [MELE_RIG])

    assert sets[0]["destination"] is None


def test_calibration_sets_without_rigs_omits_destination():
    sets = calibration_sets([cal_rec("dark", NIGHT, "-20.0")])

    assert sets[0]["destination"] is None
    assert "_temps" not in sets[0] and "_raw" not in sets[0]


def test_registry_folder_hint_names_the_folder_to_create():
    from intake import registry_folder_hint

    hint = registry_folder_hint("IC_5146")

    assert '"IC 5146 <common name>"' in hint and "target folders" in hint and "re-run" in hint


def test_projected_preflight_missing_target_tells_the_user_what_to_do():
    from intake import projected_preflight

    sess = {
        "name": "IC_5146 Pleiades111 PoseidonCPro 2026-10-11",
        "rig": {"scope": "Pleiades111", "sensor": "PoseidonCPro"},
    }
    vocab = {
        "targets": {"IC_5148": "IC 5148 x"},
        "scopes": {"Pleiades111"},
        "sensors": {"PoseidonCPro"},
        "combos": {"Pleiades111_PoseidonCPro"},
    }

    verdict, reasons = projected_preflight(sess, vocab, set())

    assert verdict == "fail"
    # IC 5148 is a different object, not a misspelling of IC 5146: no suggestion
    assert "IC_5148" not in reasons[0] and '"IC 5146 <common name>"' in reasons[0]
    assert not any("retarget.py" in r for r in reasons)


REGISTRY = {
    "IC_5146": "IC 5146 Cocoon Nebula",
    "IC_342": "IC 342 Caldwell 5",
    "M_31": "M 31 Andromeda Galaxy",
    "M_3": "M 3 globular cluster",
    "M_52": "M 52 open cluster",
    "C_49": "C 49 Rosette Nebula",
}


@pytest.mark.parametrize(
    "base, expected",
    [
        ("IC_5146_Cocoon_Nebula", ["IC_5146"]),  # registry id + common-name words
        ("M_31_Andromeda", ["M_31"]),  # longest id wins: not M_3
        ("m_52", ["M_52"]),  # case only
        ("Caldwell_5", ["IC_342"]),  # Caldwell number in a folder name
        ("Caldwell_49", ["C_49"]),  # Caldwell spelled out vs the C catalog id
        ("C_5", ["IC_342"]),
        ("NGC_7380", []),  # genuinely new target
        ("IC_5070", []),
        ("M_5", []),  # M 5 is not M 52 or M 3: different numbers are different objects
        ("C_9", []),  # nor C 49
    ],
)
def test_similar_registry_targets(base, expected):
    from intake import similar_registry_targets

    assert similar_registry_targets(base, REGISTRY) == expected


def test_projected_preflight_names_the_registry_target_and_the_retarget_command():
    from intake import projected_preflight

    sess = {
        "name": "IC_5146_Cocoon_Nebula Pleiades111 PoseidonCPro 2026-10-27",
        "rig": {"scope": "Pleiades111", "sensor": "PoseidonCPro"},
    }
    vocab = {
        "targets": REGISTRY,
        "scopes": {"Pleiades111"},
        "sensors": {"PoseidonCPro"},
        "combos": {"Pleiades111_PoseidonCPro"},
    }

    verdict, reasons = projected_preflight(
        sess, vocab, set(), "/import/Mele1_data/NINA/2026-10-27/LIGHT"
    )

    assert verdict == "fail"
    assert "not in the registry, but 'IC_5146' (folder \"IC 5146 Cocoon Nebula\") is" in reasons[0]
    assert (
        '"IC 5146 Cocoon Nebula <common name>"' in reasons[0]
    )  # the create-a-folder fallback stays
    assert reasons[1].startswith(
        'to retarget: python3 retarget.py "/import/Mele1_data/NINA/2026-10-27/LIGHT" '
        '--from "IC_5146_Cocoon_Nebula" --target "IC 5146"'
    )


def test_retarget_hint_keeps_the_adjacent_suffix():
    from intake import retarget_hint

    hint = retarget_hint("M_31_Andromeda_adjacent", "M_31", None)

    assert '--from "M_31_Andromeda_adjacent" --target "M 31 adjacent"' in hint
    assert "<the night's LIGHT folder>" in hint


def test_non_science_lines_groups_snapshots_by_source_and_folder():
    from intake import non_science_lines

    scans = {
        "mele2": {
            "non_science": [
                {"relpath": "$$TARGETNAME$$/SNAPSHOT_a.fits"},
                {"relpath": "$$TARGETNAME$$/SNAPSHOT_b.fits"},
                {"relpath": "2026-06-07/SNAPSHOT/SNAPSHOT_c.fits"},
            ]
        },
        "mele1": {"non_science": [{"relpath": "SNAPSHOT_top.fits"}]},
        "air": {"non_science": []},
    }

    assert non_science_lines(scans) == [
        ("mele1  ./", 1),
        ("mele2  $$TARGETNAME$$/", 2),
        ("mele2  2026-06-07/SNAPSHOT/", 1),
    ]
    assert non_science_lines({"air": {"non_science": []}}) == []


# ── dark-flats shot at the wrong exposure (2026-12-11) ───────────────────────


def _mismatch_plan(dark_exp, dark_unit, flat_exp="500.0", flat_unit="ms", extra=()):
    morning = NIGHT.replace(day=9, hour=7)  # still the 2026-07-08 civil night
    return group_sessions(
        {
            "air": scan_of(
                [
                    rec("light", "M 5", NIGHT),
                    rec("flat", "", morning, exp=flat_exp, unit=flat_unit),
                    rec("dark", "", morning.replace(minute=5), exp=dark_exp, unit=dark_unit),
                    *extra,
                ]
            )
        },
        RIGS,
    )


def test_group_sessions_short_dark_beside_unmatched_flats_is_flagged_mismatch():
    plan = _mismatch_plan("2.0", "s")

    assert plan["sessions"][0]["darkflats"] == []
    assert [r["darkflat_mismatch"] for r in plan["calibration"]] == ["500ms"]


def test_group_sessions_millisecond_dark_beside_unmatched_flats_is_flagged_mismatch():
    plan = _mismatch_plan("120.0", "ms")

    assert [r["darkflat_mismatch"] for r in plan["calibration"]] == ["500ms"]


def test_group_sessions_library_length_dark_beside_unmatched_flats_is_not_flagged():
    plan = _mismatch_plan("300.0", "s")

    assert "darkflat_mismatch" not in plan["calibration"][0]


def test_group_sessions_short_dark_is_not_flagged_when_every_flat_has_dark_flats():
    morning = NIGHT.replace(day=9, hour=7, minute=10)
    plan = _mismatch_plan("2.0", "s", extra=[rec("dark", "", morning, exp="500.0", unit="ms")])

    assert len(plan["sessions"][0]["darkflats"]) == 1
    assert "darkflat_mismatch" not in plan["calibration"][0]


def test_group_sessions_short_dark_without_flats_that_night_is_not_flagged():
    scans = {"air": scan_of([rec("light", "M 5", NIGHT), rec("dark", "", NIGHT, exp="2.0")])}

    plan = group_sessions(scans, RIGS)

    assert "darkflat_mismatch" not in plan["calibration"][0]


def test_calibration_sets_mismatched_dark_flats_get_no_library_destination():
    plan = _mismatch_plan("2.0", "s")

    (entry,) = calibration_sets(plan["calibration"], RIGS)

    assert entry["destination"] is None
    assert "wrong exposure" in entry["reason"] and "500ms" in entry["reason"]
    assert entry["darkflat_mismatch"] == "500ms"


# ── flat vs dark-flat counts (2026-12-11) ────────────────────────────────────


def _flat_set(n_flats, n_darkflats, night=NIGHT):
    flats = [rec("flat", "", night.replace(minute=i), exp="0.5") for i in range(n_flats)]
    darks = [
        rec("darkflat", "", night.replace(minute=30 + i), exp="0.5") for i in range(n_darkflats)
    ]
    return {"name": "M_5 RASA8 ASI2600MCAir 2026-07-08", "flats": flats, "darkflats": darks}


def test_flat_count_mismatches_equal_counts_report_nothing():
    from intake_scan import flat_count_mismatches

    assert flat_count_mismatches([_flat_set(3, 3), _flat_set(0, 0)]) == []


def test_flat_count_mismatches_fewer_dark_flats_is_reported_with_both_counts():
    from intake_scan import flat_count_mismatches

    (found,) = flat_count_mismatches([_flat_set(5, 2)])

    assert (found["flats"], found["darkflats"]) == (5, 2)
    assert found["night"] == dt.date(2026, 7, 8) and len(found["records"]) == 7


def test_flat_count_mismatches_counts_each_hosted_night_separately():
    from intake_scan import flat_count_mismatches

    sess = _flat_set(3, 3)
    later = _flat_set(4, 0, night=NIGHT.replace(day=10))
    sess["flats"] += later["flats"]

    (found,) = flat_count_mismatches([sess])

    assert found["night"] == dt.date(2026, 7, 10) and found["darkflats"] == 0


# ── flat rotator angles (2026-12-11) ─────────────────────────────────────────


def _angle_session(light_rots, flat_rots, name="M_5 RASA8 ASI2600MCAir 2026-07-08"):
    lights = [
        {**rec("light", "M 5", NIGHT.replace(minute=i)), "rot": r} for i, r in enumerate(light_rots)
    ]
    flats = [
        {**rec("flat", "", NIGHT.replace(minute=30 + i)), "rot": r} for i, r in enumerate(flat_rots)
    ]
    return {
        "name": name,
        "source": "air",
        "cam": "2600MC",
        "night": dt.date(2026, 7, 8),
        "lights": lights,
        "flats": flats,
    }


def test_flat_angle_mismatches_matching_and_flipped_angles_report_nothing():
    from intake_scan import flat_angle_mismatches

    sess = _angle_session(["92.7", "273.9"], ["271.9", "271.9"])

    assert flat_angle_mismatches([sess]) == []


def test_flat_angle_mismatches_empty_flat_angle_beside_angled_lights_is_reported():
    from intake_scan import flat_angle_mismatches

    (found,) = flat_angle_mismatches([_angle_session(["40.54"], ["", ""])])

    assert found["empty"] == 2 and found["off"] == {} and found["light_angles"] == [40.54]


def test_flat_angle_mismatches_flat_at_an_angle_no_light_used_is_reported():
    from intake_scan import flat_angle_mismatches

    (found,) = flat_angle_mismatches([_angle_session(["250"], ["250", "310", "310"])])

    assert found["empty"] == 0 and found["off"] == {310.0: 2}


def test_flat_angle_mismatches_rig_without_rotator_reports_nothing():
    from intake_scan import flat_angle_mismatches

    assert flat_angle_mismatches([_angle_session(["", ""], ["", ""])]) == []


def test_flat_angle_mismatches_two_target_night_compares_with_sibling_lights():
    from intake_scan import flat_angle_mismatches

    first = _angle_session(["325"], [], name="M_33 RASA8 ASI2600MCAir 2026-07-08")
    host = _angle_session(["251.3"], ["251.3", "325"])

    assert flat_angle_mismatches([first, host]) == []


def test_flat_angle_mismatches_library_host_uses_filed_light_names():
    from intake_scan import flat_angle_mismatches

    host = {**_angle_session([], [""]), "library_path": "/lib/M_5"}
    filed = ["Light_M 5_300.0s_Bin1_2600MC_gain100_20260708-220000_246deg_-20.0C_0001.fit"]

    (found,) = flat_angle_mismatches([host], lambda sess: filed)

    assert found["empty"] == 1 and found["light_angles"] == [246.0]


def test_flat_angle_mismatches_second_light_angle_without_flats_is_uncovered():
    from intake_scan import flat_angle_mismatches

    first = _angle_session(["325"], [], name="M_33 RASA8 ASI2600MCAir 2026-07-08")
    host = _angle_session(["251.3"], ["251.3", "251.3"])

    (found,) = flat_angle_mismatches([first, host])

    assert found["uncovered"] == [325.0] and not found["off"] and not found["empty"]


def test_flat_angle_mismatches_meridian_flip_is_not_an_uncovered_angle():
    from intake_scan import flat_angle_mismatches

    assert flat_angle_mismatches([_angle_session(["92.7", "273.9"], ["271.9"])]) == []


# ── dark-flats shot on a later night than their flats (2026-12-11) ───────────
# A dark-flat set belongs to ONE flat set. Shot on a later civil night (a
# reshoot after lunch), it may join only the most recent earlier flat set of
# that camera, at exactly that exposure — never skipping back past a flat set,
# never forward to a later one.

FLAT_MORNING = NIGHT.replace(day=9, hour=7)  # civil night 2026-07-08
RESHOOT = NIGHT.replace(day=9, hour=13)  # after noon: civil night 2026-07-09


def _late_plan(*extra, **kwargs):
    science = [
        rec("light", "M 5", NIGHT),
        rec("flat", "", FLAT_MORNING, exp="391.7", unit="ms"),
        *extra,
    ]
    return group_sessions({"air": scan_of(science)}, RIGS, **kwargs)


def test_group_sessions_later_night_dark_joins_the_previous_flat_set():
    plan = _late_plan(rec("dark", "", RESHOOT, exp="391.7", unit="ms"))

    (darkflat,) = plan["sessions"][0]["darkflats"]
    assert darkflat["night"] == dt.date(2026, 7, 8)
    assert darkflat["shot_night"] == dt.date(2026, 7, 9)
    assert plan["calibration"] == [] and plan["unattached"] == []


def test_group_sessions_later_night_dark_at_another_exposure_is_not_adopted():
    plan = _late_plan(rec("dark", "", RESHOOT, exp="250.0", unit="ms"))

    assert plan["sessions"][0]["darkflats"] == []
    assert len(plan["calibration"]) == 1


def test_group_sessions_later_night_dark_does_not_skip_back_past_a_flat_set():
    # Flats at 250 ms on 07-07, then flats at 391.7 ms on 07-08: a 250 ms dark
    # shot on 07-09 stops at the 07-08 set, which it does not match.
    older = NIGHT.replace(day=8, hour=7)  # civil night 2026-07-07
    plan = _late_plan(
        rec("light", "M 5", NIGHT.replace(day=7)),
        rec("flat", "", older, exp="250.0", unit="ms"),
        rec("dark", "", RESHOOT, exp="250.0", unit="ms"),
    )

    assert all(s["darkflats"] == [] for s in plan["sessions"])
    assert len(plan["calibration"]) == 1


def test_group_sessions_dark_never_joins_a_later_flat_set():
    before = NIGHT.replace(day=7, hour=20)  # civil night 2026-07-07, before the flats
    plan = _late_plan(rec("dark", "", before, exp="391.7", unit="ms"))

    assert plan["sessions"][0]["darkflats"] == []
    assert len(plan["calibration"]) == 1


def test_group_sessions_dark_beside_its_own_nights_flats_is_not_sent_back():
    # The dark's own night has flats (at another exposure): that is the most
    # recent flat set, so the earlier matching set is out of reach.
    plan = _late_plan(
        rec("light", "M 5", NIGHT.replace(day=9)),
        rec("flat", "", RESHOOT.replace(hour=14), exp="600.0", unit="ms"),
        rec("dark", "", RESHOOT, exp="391.7", unit="ms"),
    )

    assert all(s["darkflats"] == [] for s in plan["sessions"])
    assert [r["darkflat_mismatch"] for r in plan["calibration"]] == ["600ms"]


def test_group_sessions_later_night_library_length_dark_is_not_adopted():
    plan = group_sessions(
        {
            "air": scan_of(
                [
                    rec("light", "M 5", NIGHT),
                    rec("flat", "", FLAT_MORNING, exp="60.0", unit="s"),
                    rec("dark", "", RESHOOT, exp="60.0", unit="s"),
                ]
            )
        },
        RIGS,
    )

    assert plan["sessions"][0]["darkflats"] == []
    assert len(plan["calibration"]) == 1


def test_group_sessions_later_night_dark_of_another_camera_is_not_adopted():
    plan = _late_plan(rec("dark", "", RESHOOT, cam="QHYminiCam8M", exp="391.7", unit="ms"))

    assert plan["sessions"][0]["darkflats"] == []


def test_group_sessions_adopted_dark_flat_follows_its_flats_through_the_night_filter():
    late = rec("dark", "", RESHOOT, exp="391.7", unit="ms")

    with_flats = _late_plan(late, nights={dt.date(2026, 7, 8)})
    assert len(with_flats["sessions"][0]["darkflats"]) == 1

    own_night = _late_plan(
        rec("dark", "", RESHOOT, exp="391.7", unit="ms"), nights={dt.date(2026, 7, 9)}
    )
    assert own_night["sessions"] == [] and own_night["calibration"] == []


def test_group_sessions_adopted_dark_flats_cover_the_flats_so_no_mismatch_is_flagged():
    plan = _late_plan(
        rec("dark", "", FLAT_MORNING.replace(minute=5), exp="250.0", unit="ms"),
        rec("dark", "", RESHOOT, exp="391.7", unit="ms"),
    )

    assert len(plan["sessions"][0]["darkflats"]) == 1
    assert "darkflat_mismatch" not in plan["calibration"][0]


def test_late_dark_flat_sets_reports_the_night_they_were_shot():
    from intake_scan import late_dark_flat_sets

    plan = _late_plan(
        rec("dark", "", RESHOOT, exp="391.7", unit="ms"),
        rec("dark", "", RESHOOT.replace(minute=1), exp="391.7", unit="ms"),
    )

    (found,) = late_dark_flat_sets(plan["sessions"])
    assert found["session"] == "M_5 RASA8 ASI2600MCAir 2026-07-08"
    assert found["night"] == dt.date(2026, 7, 8)
    assert found["shot_night"] == dt.date(2026, 7, 9)
    assert found["count"] == 2 and len(found["records"]) == 2
