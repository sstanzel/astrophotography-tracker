"""Hosting unattached flats on the nearest same-rig session, across the dedupe boundary."""

import datetime as dt
import os

import intake
from conftest import write_file
from intake_scan import flat_groups, group_sessions, host_unattached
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


# --- the rule: same civil night, else the most recent prior session, never forward -----


def test_dusk_flats_before_the_lights_join_that_nights_session():
    dusk = dt.datetime(2026, 7, 11, 20, 30)  # civil night 07-11, lights follow at 22:00
    lights = [
        rec("light", "M 81", dt.datetime(2026, 7, 11, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    plan = _plan(lights + _flat_set(dusk))

    # same civil night → group_sessions attaches them directly; nothing is ever unattached
    assert plan["unattached"] == []
    host_unattached(plan, {}, lambda p: False)
    assert len(plan["sessions"][0]["flats"]) == 3 and "hosted_sets" not in plan["sessions"][0]


def test_morning_flats_with_no_session_that_night_go_to_the_prior_session():
    lights = [
        rec("light", "M 81", dt.datetime(2026, 7, 10, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    later = [
        rec("light", "M 82", dt.datetime(2026, 7, 12, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    plan = _plan(lights + later + _flat_set(FLAT_TS))  # 07-12 06:40 → civil night 07-11

    host_unattached(plan, {}, lambda p: False)

    assert plan["unattached"] == []
    host = next(s for s in plan["sessions"] if s["flats"])
    assert host["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-10"
    assert host["hosted_sets"][0] == {
        "night": NIGHT,
        "label": "1 day(s) after the prior session",
        "count": 6,
        "gap_days": 1,
        "host_has_flats": False,
    }
    assert [g[2] for g in flat_groups(host)] == [
        "Flat RASA8 ASI2600MCAir 2026-07-11/Flat",
        "Flat RASA8 ASI2600MCAir 2026-07-11/Dark Flat",
    ]


def test_afternoon_flats_go_to_the_prior_session():
    lights = [
        rec("light", "M 81", dt.datetime(2026, 7, 10, 22, 0) + dt.timedelta(minutes=i))
        for i in range(3)
    ]
    plan = _plan(lights + _flat_set(AFTERNOON_TS))

    host_unattached(plan, {}, lambda p: False)

    assert plan["sessions"][0]["hosted_sets"][0]["gap_days"] == 1


def test_flats_days_later_still_go_back_and_report_the_gap():
    lights = [rec("light", "M 81", dt.datetime(2026, 7, 8, 22, 0))]
    plan = _plan(lights + _flat_set(FLAT_TS))

    host_unattached(plan, {}, lambda p: False)

    assert plan["sessions"][0]["hosted_sets"][0]["gap_days"] == 3


def test_flats_never_attach_to_a_later_night():
    later = [rec("light", "M 82", dt.datetime(2026, 7, 12, 22, 0))]
    plan = _plan(later + _flat_set(FLAT_TS))

    host_unattached(plan, {"M_81 RASA8 ASI2600MCAir 2026-07-20": "/lib/x"}, lambda p: False)

    assert len(plan["unattached"]) == 6
    assert "on or before 2026-07-11" in plan["unattached"][0]["reason"]
    assert plan["sessions"][0]["flats"] == []


def test_host_that_already_has_flats_still_takes_the_set_and_says_so():
    lights = [rec("light", "M 81", dt.datetime(2026, 7, 10, 22, 0))]
    own = [
        rec("flat", None, dt.datetime(2026, 7, 11, 6, 0), exp="0.2", relpath="Autorun/Flat/own.fit")
    ]
    plan = _plan(
        lights + own + _flat_set(AFTERNOON_TS)
    )  # own flats same night; afternoon set a day later

    host_unattached(plan, {}, lambda p: False)

    host = plan["sessions"][0]
    assert len(host["flats"]) == 4 and host["hosted_sets"][0]["host_has_flats"] is True


# --- hosting on a library session ----------------------------------------------


def test_library_session_on_the_prior_night_becomes_calibration_only_entry(tmp_path):
    plan = _plan(_flat_set(FLAT_TS))
    lib = {
        "M_81 RASA8 ASI2600MCAir 2026-07-10": str(tmp_path / "M_81 RASA8 ASI2600MCAir 2026-07-10")
    }

    host_unattached(plan, lib, lambda p: False)

    assert plan["unattached"] == []
    (entry,) = plan["sessions"]
    assert entry["calibration_only"] and entry["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-10"
    assert entry["lights"] == [] and len(entry["flats"]) == 3 and len(entry["darkflats"]) == 3
    assert entry["library_path"] == lib[entry["name"]]


def test_library_host_prefers_the_session_without_flats_and_flags_otherwise():
    plan = _plan(_flat_set(FLAT_TS))
    lib = {
        "M_81 RASA8 ASI2600MCAir 2026-07-11": "/lib/a",
        "M_82 RASA8 ASI2600MCAir 2026-07-11": "/lib/b",
    }

    host_unattached(plan, lib, lambda p: p == "/lib/a")  # M_81 already has flats

    (entry,) = plan["sessions"]
    assert entry["name"] == "M_82 RASA8 ASI2600MCAir 2026-07-11"
    assert entry["hosted_sets"][0]["host_has_flats"] is False


def test_planned_session_already_in_library_counts_as_library_host():
    lights = [rec("light", "M 81", dt.datetime(2026, 7, 10, 22, 0))]
    plan = _plan(lights + _flat_set(FLAT_TS))  # flats the morning after a night with no lights
    lib = {"M_81 RASA8 ASI2600MCAir 2026-07-10": "/lib/a"}

    host_unattached(plan, lib, lambda p: False)

    cal = [s for s in plan["sessions"] if s.get("calibration_only")]
    assert len(cal) == 1 and cal[0]["name"] == "M_81 RASA8 ASI2600MCAir 2026-07-10"
    assert [s for s in plan["sessions"] if not s.get("calibration_only")][0]["flats"] == []


def test_other_rig_never_hosts():
    plan = _plan(_flat_set(FLAT_TS))

    host_unattached(plan, {"M_81 HAC125DX ASI585MCPro 2026-07-10": "/lib/x"}, lambda p: False)

    assert len(plan["unattached"]) == 6


# --- end to end: decide + apply stage a calibration-only folder -------------------

FLAT = "Flat_0.2s_Bin1_2600MC_gain100_20260712-0640{i:02d}_-4.0C_{i:04d}.fit"
DARKFLAT = "Dark_0.2s_Bin1_2600MC_gain100_20260712-0645{i:02d}_-4.0C_{i:04d}.fit"
HOST = "M_5 RASA8 ASI2600MCAir 2026-07-10"


def _env_with_library_host(tmp_path, monkeypatch, prefiled=()):
    cfg = make_env(tmp_path, monkeypatch, n_lights=0)
    src = tmp_path / "device"
    for i in range(2):
        write_file(str(src / "Autorun" / "Flat" / FLAT.format(i=i)))
        write_file(str(src / "Autorun" / "Dark" / DARKFLAT.format(i=i)))
    host = tmp_path / "lib" / "M 5 globular cluster" / HOST
    write_file(
        str(host / "Light" / "Light_M 5_300.0s_Bin1_2600MC_gain100_20260710-220000_-4.0C_0001.fit")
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


def test_decide_adds_attention_for_large_gap_and_host_with_flats(tmp_path, monkeypatch):
    cfg, host = _env_with_library_host(tmp_path, monkeypatch, prefiled=["other_0001.fit"])
    # move the host's lights three nights earlier: 07-11 flats land 4 days later
    src = tmp_path / "lib" / "M 5 globular cluster"
    old = host
    new = src / "M_5 RASA8 ASI2600MCAir 2026-07-07"
    old.rename(new)
    monkeypatch.setattr(
        intake,
        "build_library_index",
        lambda: {"names": {new.name: str(new)}, "by_folder_night": {}, "libraries": []},
    )
    ctx = intake.decide(cfg, make_args(apply=False), scan_all(cfg))

    assert any("4 days after this session" in a for a in ctx["attention"])
    assert any("already has flats" in a for a in ctx["attention"])
