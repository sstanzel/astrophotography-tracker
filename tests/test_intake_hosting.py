"""Hosting unattached flats on the nearest same-rig session, across the dedupe boundary."""

import datetime as dt
import os

import intake
from conftest import write_file
from intake_scan import flat_groups, group_sessions, host_night_order, host_unattached
from test_intake_copy import make_args, make_env, scan_all
from test_intake_grouping import rec, scan_of

RIG = {
    "source": "air",
    "camera": "2600MC",
    "scope": "RASA8",
    "sensor": "ASI2600MCAir",
    "adjacent": False,
    "from": None,
    "to": None,
}
NIGHT = dt.date(2026, 7, 11)
FLAT_TS = dt.datetime(2026, 7, 12, 6, 40)  # morning set → civil night 07-11
AFTERNOON_TS = dt.datetime(2026, 7, 11, 13, 0)  # afternoon set → civil night 07-11


def _flat_set(ts, n=3):
    return [
        rec(
            "flat",
            None,
            ts + dt.timedelta(seconds=i),
            exp="0.2",
            relpath=f"Autorun/Flat/f{i}_{ts:%H%M%S}.fit",
        )
        for i in range(n)
    ] + [
        rec(
            "dark",
            None,
            ts + dt.timedelta(minutes=5, seconds=i),
            exp="0.2",
            relpath=f"Autorun/Dark/d{i}_{ts:%H%M%S}.fit",
        )
        for i in range(n)
    ]


def _plan(science, rigs=(RIG,)):
    return group_sessions({"air": scan_of(science)}, list(rigs))


# --- the ordering rule --------------------------------------------------------


def test_host_night_order_morning_set_prefers_the_night_that_follows():
    nights = [n for n, _ in host_night_order(NIGHT, morning=True)]
    assert nights == [NIGHT, NIGHT + dt.timedelta(days=1), NIGHT - dt.timedelta(days=1)]


def test_host_night_order_afternoon_set_prefers_the_night_before():
    nights = [n for n, _ in host_night_order(NIGHT, morning=False)]
    assert nights == [NIGHT, NIGHT - dt.timedelta(days=1), NIGHT + dt.timedelta(days=1)]


# --- hosting on a planned (dump) session ----------------------------------------


def test_host_unattached_morning_flats_join_next_nights_planned_session():
    lights = [
        rec("light", "M 81", dt.datetime(2026, 7, 12, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    plan = _plan(lights + _flat_set(FLAT_TS))
    assert len(plan["unattached"]) == 6

    host_unattached(plan, {}, lambda p: False)

    assert plan["unattached"] == []
    host = plan["sessions"][0]
    assert host["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-12"
    assert len(host["flats"]) == 3 and len(host["darkflats"]) == 3
    assert host["hosted_sets"][0]["label"] == "morning-of, +1 day"
    # the set lands in a Flat folder dated by ITS night, not the host's
    assert [g[2] for g in flat_groups(host)] == [
        "Flat RASA8 ASI2600MCAir 2026-07-11/Flat",
        "Flat RASA8 ASI2600MCAir 2026-07-11/Dark Flat",
    ]


def test_host_unattached_afternoon_flats_join_previous_nights_planned_session():
    lights = [
        rec("light", "M 81", dt.datetime(2026, 7, 10, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    plan = _plan(lights + _flat_set(AFTERNOON_TS))

    host_unattached(plan, {}, lambda p: False)

    assert plan["unattached"] == []
    assert plan["sessions"][0]["hosted_sets"][0]["label"] == "afternoon-after, -1 day"


# --- hosting on a library session ----------------------------------------------


def test_host_unattached_library_session_becomes_calibration_only_entry(tmp_path):
    plan = _plan(_flat_set(FLAT_TS))
    lib = {
        "M_81 RASA8 ASI2600MCAir 2026-07-12": str(tmp_path / "M_81 RASA8 ASI2600MCAir 2026-07-12")
    }

    host_unattached(plan, lib, lambda p: False)

    assert plan["unattached"] == []
    (entry,) = plan["sessions"]
    assert entry["calibration_only"] and entry["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-12"
    assert entry["lights"] == [] and len(entry["flats"]) == 3 and len(entry["darkflats"]) == 3
    assert entry["library_path"] == lib[entry["name"]]


def test_host_unattached_prefers_library_session_without_flats():
    plan = _plan(_flat_set(FLAT_TS))
    lib = {
        "M_81 RASA8 ASI2600MCAir 2026-07-12": "/lib/a",
        "M_82 RASA8 ASI2600MCAir 2026-07-12": "/lib/b",
    }

    host_unattached(plan, lib, lambda p: p == "/lib/a")  # M_81 already has flats

    assert plan["sessions"][0]["name"] == "M_82 RASA8 ASI2600MCAir 2026-07-12"


def test_host_unattached_planned_session_already_in_library_counts_as_library_host():
    lights = [rec("light", "M 81", dt.datetime(2026, 7, 12, 22, 0))]
    plan = _plan(lights + _flat_set(FLAT_TS))
    lib = {"M_81 RASA8 ASI2600MCAir 2026-07-12": "/lib/a"}

    host_unattached(plan, lib, lambda p: False)

    cal = [s for s in plan["sessions"] if s.get("calibration_only")]
    assert len(cal) == 1 and cal[0]["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-12"
    lightsess = [s for s in plan["sessions"] if not s.get("calibration_only")]
    assert lightsess[0]["flats"] == []


def test_host_unattached_no_session_in_window_stays_unattached_with_reason():
    plan = _plan(_flat_set(FLAT_TS))

    host_unattached(plan, {"M_81 RASA8 ASI2600MCAir 2026-07-20": "/lib/x"}, lambda p: False)

    assert len(plan["unattached"]) == 6
    assert "within ±1 day of 2026-07-11" in plan["unattached"][0]["reason"]


def test_host_unattached_other_rig_never_hosts():
    plan = _plan(_flat_set(FLAT_TS))

    host_unattached(plan, {"M_81 HAC125DX ASI585MCPro 2026-07-12": "/lib/x"}, lambda p: False)

    assert len(plan["unattached"]) == 6


# --- end to end: decide + apply stage a calibration-only folder -------------------

FLAT = "Flat_0.2s_Bin1_2600MC_gain100_20260712-0640{i:02d}_-4.0C_{i:04d}.fit"
DARKFLAT = "Dark_0.2s_Bin1_2600MC_gain100_20260712-0645{i:02d}_-4.0C_{i:04d}.fit"
HOST = "M_5 RASA8 ASI2600MCAir 2026-07-12"


def _env_with_library_host(tmp_path, monkeypatch, prefiled=()):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    src = tmp_path / "device"
    for i in range(2):
        write_file(str(src / "Autorun" / "Flat" / FLAT.format(i=i)))
        write_file(str(src / "Autorun" / "Dark" / DARKFLAT.format(i=i)))
    host = tmp_path / "lib" / "M 5 globular cluster" / HOST
    write_file(
        str(host / "Light" / "Light_M 5_300.0s_Bin1_2600MC_gain100_20260712-220000_-4.0C_0001.fit")
    )
    for name in prefiled:
        write_file(str(host / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Flat" / name))
    monkeypatch.setattr(
        intake,
        "build_library_index",
        lambda: {"names": {HOST: str(host)}, "by_folder_night": {}, "libraries": []},
    )
    return cfg, host


def test_apply_stages_hosted_flats_under_library_session_name_without_stamping(
    tmp_path, monkeypatch
):
    cfg, host = _env_with_library_host(tmp_path, monkeypatch)
    scans = scan_all(cfg)
    ctx = intake.decide(cfg, make_args(), scans)
    (entry,) = ctx["plan"]["sessions"]
    assert entry["calibration_only"] and entry["status"] == "new"
    assert {f["decision"] for f in entry["files"]} == {"copy"}

    rc = intake.run_apply(cfg, make_args(), scans, ctx)

    staged = tmp_path / "staging" / HOST
    assert rc == 0
    assert sorted(os.listdir(staged)) == ["Flat RASA8 ASI2600MCAir 2026-07-11"]
    assert len(os.listdir(staged / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Flat")) == 2
    assert len(os.listdir(staged / "Flat RASA8 ASI2600MCAir 2026-07-11" / "Dark Flat")) == 2
    assert not (staged / f"{HOST} notes.toml").exists()
    assert len(os.listdir(host)) == 1  # intake never wrote into the library


def test_decide_marks_hand_filed_flats_as_already_in_library(tmp_path, monkeypatch):
    cfg, _host = _env_with_library_host(
        tmp_path, monkeypatch, prefiled=[FLAT.format(i=0), FLAT.format(i=1)]
    )
    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))

    (entry,) = ctx["plan"]["sessions"]
    decisions = sorted(f["decision"] for f in entry["files"])
    assert decisions == ["already", "already", "copy", "copy"]  # flats filed, dark-flats not


def test_decide_stages_into_hand_named_flat_folder_of_the_host(tmp_path, monkeypatch):
    cfg, host = _env_with_library_host(tmp_path, monkeypatch)
    write_file(str(host / "Flat RASA8_ASI2600MCAir 2026-07-11" / "Flat" / "hand_0001.fit"))
    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))

    (entry,) = ctx["plan"]["sessions"]
    dests = {f["dest_rel"].split("/")[1] for f in entry["files"]}
    assert dests == {"Flat RASA8_ASI2600MCAir 2026-07-11"}
