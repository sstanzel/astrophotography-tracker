"""Import-root checks: a missing root is diagnosed, uncovered dump folders are found."""

import os

import intake
from intake import import_root_problem, unconfigured_root_folders


def _cfg(root: str, paths: list[tuple[str, str]], ignore: list[str] | None = None) -> dict:
    """A loaded-config shape with already-absolute source paths."""
    return {
        "settings": {"import_root": root, "ignore_root_folders": ignore or []},
        "sources": [{"id": f"s{i}", "path": p, "logs": lg} for i, (p, lg) in enumerate(paths)],
    }


# --- import_root_problem ----------------------------------------------------


def test_import_root_problem_unset_is_none():
    assert import_root_problem({"import_root": ""}) is None


def test_import_root_problem_existing_root_is_none(tmp_path):
    assert import_root_problem({"import_root": str(tmp_path)}) is None


def test_import_root_problem_renamed_folder_names_nearest_existing_ancestor(tmp_path):
    (tmp_path / "Pictures to Import").mkdir()
    missing = tmp_path / "Pictures to Import" / "Astro_imports"

    msg = import_root_problem({"import_root": str(missing)})

    assert msg is not None
    assert str(missing) in msg
    assert str(tmp_path / "Pictures to Import") in msg
    assert "renamed or moved" in msg


def test_import_root_problem_walks_up_past_several_missing_levels(tmp_path):
    missing = tmp_path / "a" / "b" / "c"

    msg = import_root_problem({"import_root": str(missing)})

    assert msg is not None and str(tmp_path) in msg


# --- unconfigured_root_folders ----------------------------------------------


def test_unconfigured_root_folders_no_root_is_empty(tmp_path):
    cfg = _cfg("", [(str(tmp_path / "dump"), "")])
    assert unconfigured_root_folders(cfg) == []


def test_unconfigured_root_folders_missing_root_is_empty(tmp_path):
    cfg = _cfg(str(tmp_path / "gone"), [])
    assert unconfigured_root_folders(cfg) == []


def test_unconfigured_root_folders_reports_folder_no_source_covers(tmp_path):
    for name in ("2600AIR EMCC_CCC", "DwarfLabs"):
        (tmp_path / name).mkdir()
    cfg = _cfg(str(tmp_path), [(str(tmp_path / "2600AIR EMCC_CCC"), "")])

    assert unconfigured_root_folders(cfg) == ["DwarfLabs"]


def test_unconfigured_root_folders_nested_source_and_logs_cover_their_parent(tmp_path):
    os.makedirs(tmp_path / "Mele1_data" / "NINA")
    os.makedirs(tmp_path / "Mele1_data" / "PHD2")
    cfg = _cfg(
        str(tmp_path),
        [(str(tmp_path / "Mele1_data" / "NINA"), str(tmp_path / "Mele1_data" / "PHD2"))],
    )

    assert unconfigured_root_folders(cfg) == []


def test_unconfigured_root_folders_skips_hidden_entries_and_plain_files(tmp_path):
    (tmp_path / ".DS_Store").write_text("")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "README.txt").write_text("not a dump")
    cfg = _cfg(str(tmp_path), [])

    assert unconfigured_root_folders(cfg) == []


def test_unconfigured_root_folders_honors_ignore_list(tmp_path):
    (tmp_path / "DwarfLabs").mkdir()
    (tmp_path / "Seestar").mkdir()
    cfg = _cfg(str(tmp_path), [], ignore=["DwarfLabs"])

    assert unconfigured_root_folders(cfg) == ["Seestar"]


def test_unconfigured_root_folders_source_at_root_covers_everything(tmp_path):
    (tmp_path / "anything").mkdir()
    cfg = _cfg(str(tmp_path), [(str(tmp_path), "")])

    assert unconfigured_root_folders(cfg) == []


def test_unconfigured_root_folders_source_outside_root_covers_nothing(tmp_path):
    root = tmp_path / "root"
    (root / "DwarfLabs").mkdir(parents=True)
    cfg = _cfg(str(root), [(str(tmp_path / "elsewhere"), "")])

    assert unconfigured_root_folders(cfg) == ["DwarfLabs"]


def test_render_plan_blocks_apply_while_a_library_is_unmounted(tmp_path, monkeypatch, capsys):
    from test_intake_copy import make_args, make_env, scan_all

    cfg = make_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        intake,
        "build_library_index",
        lambda: {
            "names": {},
            "by_folder_night": {},
            "libraries": [("Peak", str(tmp_path / "nope"), False)],
        },
    )
    scans = scan_all(cfg)
    ctx = intake.decide(cfg, make_args(), scans)
    assert any("Peak is NOT MOUNTED" in a for a in ctx["attention"])

    assert intake.render_plan(cfg, make_args(apply=True), scans, ctx) == 1
    assert "ERROR library Peak not mounted" in capsys.readouterr().out
    assert intake.render_plan(cfg, make_args(apply=False), scans, ctx) == 0
    assert intake.render_plan(cfg, make_args(apply=True, unmounted_ok=True), scans, ctx) == 0
