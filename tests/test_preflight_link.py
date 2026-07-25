"""Tests for preflight's intake link (provenance + staging-mismatch)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import astro_config  # noqa: E402
import intake_ledger  # noqa: E402
import preflight  # noqa: E402


def _org(tmp_path, monkeypatch):
    """Point astro_config's _organization folder at a scratch dir."""
    org = tmp_path / "_organization"
    org.mkdir()
    monkeypatch.setattr(astro_config, "ORG_DIR", str(org))
    return org


def _ledger_with(org, rows):
    """A real intake ledger with (run_id, session, relpath) copied rows."""
    con = intake_ledger.open_ledger(str(org / "intake_ledger.db"))
    for run_id, session, relpath in rows:
        while True:  # begin_run assigns sequential ids; advance to the wanted one
            rid = intake_ledger.begin_run(con, "test")
            if rid == run_id:
                break
        rec = {"relpath": relpath, "size": 1, "mtime_ns": 1}
        intake_ledger.record_copy(con, run_id, "src", rec, session, f"{session}/Light/x", "sha")
        intake_ledger.finish_run(con, run_id, 1, 1)
    con.close()


def test_link_absent_setup_is_empty(tmp_path, monkeypatch):
    _org(tmp_path, monkeypatch)

    link = preflight.load_intake_link(str(tmp_path / "scan"), None)

    assert link == {
        "provenance": {}, "ledger_path": None,
        "other_staging": None, "other_count": 0, "note": "",
    }


def test_link_provenance_from_ledger(tmp_path, monkeypatch):
    org = _org(tmp_path, monkeypatch)
    _ledger_with(org, [
        (1, "M_5 RASA8 ASI2600MCAir 2026-07-10", "a.fit"),
        (2, "M_5 RASA8 ASI2600MCAir 2026-07-10", "b.fit"),  # top-up run
        (3, "M_13 Pleiades111 PoseidonCPro 2026-07-11", "c.fit"),
    ])

    link = preflight.load_intake_link(str(tmp_path / "scan"), None)

    assert link["ledger_path"].endswith("intake_ledger.db")
    assert "runs 1–2 · 2 file(s)" in link["provenance"]["M_5 RASA8 ASI2600MCAir 2026-07-10"]
    assert "run 3 · 1 file(s)" in link["provenance"]["M_13 Pleiades111 PoseidonCPro 2026-07-11"]


def test_link_warns_when_intake_stages_elsewhere(tmp_path, monkeypatch):
    org = _org(tmp_path, monkeypatch)
    other = tmp_path / "other_staging"
    (other / "M_5 RASA8 ASI2600MCAir 2026-07-10").mkdir(parents=True)
    (other / "M_13 Pleiades111 PoseidonCPro 2026-07-11").mkdir()
    (org / "intake.toml").write_text(f'[intake]\nstaging = "{other}"\n')

    link = preflight.load_intake_link(str(tmp_path / "scan"), None)

    assert link["other_staging"] == str(other)
    assert link["other_count"] == 2


def test_link_quiet_when_staging_matches(tmp_path, monkeypatch):
    org = _org(tmp_path, monkeypatch)
    scan = tmp_path / "scan"
    scan.mkdir()
    (org / "intake.toml").write_text(f'[intake]\nstaging = "{scan}"\n')

    link = preflight.load_intake_link(str(scan), None)

    assert link["other_staging"] is None


def test_link_empty_staging_resolves_to_default(tmp_path, monkeypatch):
    # staging = "" means "the working library's _sessions to organize" — when
    # that's exactly what preflight scans, there is no mismatch to report.
    org = _org(tmp_path, monkeypatch)
    scan = tmp_path / "scan"
    scan.mkdir()
    (org / "intake.toml").write_text('[intake]\nstaging = ""\n')

    link = preflight.load_intake_link(str(scan), str(scan))

    assert link["other_staging"] is None


def test_link_bad_toml_noted_not_fatal(tmp_path, monkeypatch):
    org = _org(tmp_path, monkeypatch)
    (org / "intake.toml").write_text("not [ valid toml")

    link = preflight.load_intake_link(str(tmp_path / "scan"), None)

    assert "unreadable" in link["note"]
    assert link["provenance"] == {}
