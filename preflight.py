#!/usr/bin/env python3
"""
preflight.py — validate staged session folders, then (optionally) file them.

Read-only by default: never touches tracker.db or the staging folder. With
--apply it FILES the passing sessions into the library — creating the target
folder from the registry when the library doesn't have it yet. The registry's
`target folders/` is the single source of truth for target names: libraries
carry no empty target folders; a folder appears in a library the first time a
session for it is filed.

Reuses the exact grammars scan.py applies (SESSION_RE, parse_target_folder,
fits_parser.parse), so a clean pre-flight means ingest will parse the session
the same way after the move.

Checks per staged folder:
  ERROR  name does not parse as `<Target_id> <Scope> <Sensor> <YYYY-MM-DD>`
  ERROR  target token matches neither a library target folder nor a registry entry
  ERROR  destination target folder already has a same-named session (collision)
  WARN   scope / sensor / scope+sensor combo not in the _organization registry
  WARN   no kept light frames found
  WARN   frame filenames that parse to a different target than the folder name
  WARN   frame capture dates more than ±1 day from the session date
  INFO   unparsed FITS filenames, ms-unit lights (excluded from integration)

Usage:
    python3 preflight.py                  # staging + library from config.toml
    python3 preflight.py --staging PATH --library PATH
    python3 preflight.py --apply          # file the OK sessions
    python3 preflight.py --apply --force  # ...including the WARN ones
"""

import argparse
import datetime as dt
import os
import shutil
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "internal"))
import astro_config  # noqa: E402
from scan import SESSION_RE, parse_target_folder, target_base, walk_fits  # noqa: E402
from fits_parser import frame_kind, safe, exposure_seconds, is_non_science  # noqa: E402
from fits_parser import in_rejected_dir, is_marked_bad  # noqa: E402
from fits_parser import parse as parse_fits  # noqa: E402
from intake_scan import frame_timestamp  # noqa: E402

LIGHT_DIRNAME = "Light"

# Session date is the local civil evening; UTC frame stamps can roll past
# midnight, so anything within one day of the folder date is normal.
MAX_FRAME_DATE_SKEW_DAYS = 1

STAGING_DIRNAME = "_sessions to organize"

# Library darks/bias staged by intake: the staged path under this folder IS the
# library-relative destination — Dark/{Camera}/{Temp}/{Gain}/{Exp}/Dark {date}
# (6 parts) or Bias/{Camera}/{Gain}/{date} (4 parts), the trees the scan reads.
CAL_ROOT = "_Calibration Library"
CAL_SET_DEPTH = {"Dark": 6, "Bias": 4}

# Second-rig sessions shot on a field NEXT TO the target carry this suffix
# (e.g. "M_12_adjacent Redcat51 minicam8 2026-07-06") until both scopes are
# co-aligned on the mount. They file under the BASE target's folder: ingest
# keys sessions to the parent target folder, and a separate "M 12 adjacent"
# folder would parse to target_id M_12 and collide with the real target.
ADJACENT_SUFFIX = "_adjacent"


# ==========================================================================
# Intake link — provenance + staging-mismatch reporting (best-effort)
# ==========================================================================
# Reads the PRODUCTION intake setup only (_organization/intake.toml + its
# ledger); dev/test configs stage to scratch locations preflight deliberately
# knows nothing about. Everything here is optional: no intake config, no
# ledger, or an unreadable one just means no provenance lines — preflight
# never fails because of the link.
INTAKE_CONFIG_NAME = "intake.toml"
INTAKE_LEDGER_NAME = "intake_ledger.db"


def load_intake_link(scanned_staging: str, default_staging: str | None) -> dict:
    """The intake-side context for a preflight report.

    Args:
        scanned_staging: the folder this preflight run is scanning.
        default_staging: the working library's `_sessions to organize` (what
            an empty [intake] staging value resolves to), or None.

    Returns:
        {'provenance': {session name → 'intake run(s) … · N file(s) · date'},
         'ledger_path': path or None (a readable ledger was found),
         'other_staging': path or None (intake stages somewhere ELSE),
         'other_count': sessions waiting in that other staging,
         'note': one-line problem description, or ''}
    """
    import sqlite3
    import tomllib

    link: dict = {
        "provenance": {},
        "ledger_path": None,
        "other_staging": None,
        "other_count": 0,
        "note": "",
    }
    staging_cfg = ledger_cfg = ""
    cfg_path = astro_config.org_path(INTAKE_CONFIG_NAME)
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "rb") as fh:
                settings = tomllib.load(fh).get("intake", {})
            staging_cfg = str(settings.get("staging", "") or "")
            ledger_cfg = str(settings.get("ledger", "") or "")
        except tomllib.TOMLDecodeError as exc:
            link["note"] = f"intake.toml unreadable ({exc}) — provenance skipped"
            return link

        intake_staging = staging_cfg or default_staging
        if (
            intake_staging
            and os.path.isdir(intake_staging)
            and os.path.realpath(intake_staging) != os.path.realpath(scanned_staging)
        ):
            link["other_staging"] = intake_staging
            link["other_count"] = sum(
                1
                for d in os.listdir(intake_staging)
                if not d.startswith(".") and os.path.isdir(os.path.join(intake_staging, d))
            )

    ledger_path = ledger_cfg or astro_config.org_path(INTAKE_LEDGER_NAME)
    if os.path.exists(ledger_path):
        try:
            con = sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True)
            rows = con.execute(
                """SELECT session, MIN(run_id), MAX(run_id), COUNT(*), MAX(date(copied_utc))
                   FROM files WHERE status = 'copied' GROUP BY session"""
            ).fetchall()
            con.close()
        except sqlite3.Error as exc:
            link["note"] = f"intake ledger unreadable ({exc}): {ledger_path}"
            return link
        link["ledger_path"] = ledger_path
        for session, run_lo, run_hi, n, day in rows:
            runs = f"run {run_lo}" if run_lo == run_hi else f"runs {run_lo}–{run_hi}"
            link["provenance"][session] = f"intake {runs} · {n} file(s) · {day}"
    return link


def registry_names(subfolder: str) -> set[str]:
    """Return the controlled-vocabulary names under an _organization folder.

    Args:
        subfolder: registry folder name, e.g. "scope_values".

    Returns:
        Set of directory names (the names ARE the data), excluding the
        "."/"!"-prefixed entries scan.py also excludes.
    """
    path = astro_config.org_path(subfolder)
    if not os.path.isdir(path):
        return set()
    return {
        d
        for d in os.listdir(path)
        if not d.startswith((".", "!")) and os.path.isdir(os.path.join(path, d))
    }


def library_target_map(library_root: str) -> dict[str, str]:
    """Map target_id -> target folder name for a capture library root.

    Args:
        library_root: absolute path of the library (parent of target folders).

    Returns:
        Dict like {"M_81": "M 81 Bodes Galaxy", ...} using the same
        parse_target_folder() scan.py uses.
    """
    out: dict[str, str] = {}
    for name in sorted(os.listdir(library_root)):
        if name.startswith((".", "_")) or not os.path.isdir(os.path.join(library_root, name)):
            continue
        out[parse_target_folder(name)["target_id"]] = name
    return out


def calibration_folders(spath: str) -> list[str]:
    """The `Flat …` folders directly inside a staged folder, sorted."""
    return sorted(
        e
        for e in os.listdir(spath)
        if os.path.isdir(os.path.join(spath, e)) and (e.startswith("Flat ") or e.endswith(" Flat"))
    )


def merge_folders(spath: str) -> list[str]:
    """The folders a merge entry may carry: `Light` plus the Flat folders."""
    folders = calibration_folders(spath)
    if os.path.isdir(os.path.join(spath, LIGHT_DIRNAME)):
        folders.insert(0, LIGHT_DIRNAME)
    return folders


def is_merge_only(spath: str) -> bool:
    """True for a staged folder holding only Light/Flat folders — intake's merge
    entry for a session already in the library (hosted flats, recovered lights):
    no notes, no project, nothing a new session would be stamped with."""
    entries = [e for e in os.listdir(spath) if not e.startswith(".")]
    return bool(entries) and all(e in merge_folders(spath) for e in entries)


is_calibration_only = is_merge_only  # former name; the flats-only case is a merge entry


def merge_light_clashes(spath: str, target_session: str) -> int:
    """Staged lights already in the library session BY CAPTURE TIME (any name)."""
    staged_dir = os.path.join(spath, LIGHT_DIRNAME)
    if not os.path.isdir(staged_dir):
        return 0
    library_times = set()
    for _root, _dirs, files in os.walk(os.path.join(target_session, LIGHT_DIRNAME)):
        for f in files:
            m = parse_fits(f)
            if m is not None:
                library_times.add(frame_timestamp(m))
    return sum(
        1
        for f in os.listdir(staged_dir)
        if (m := parse_fits(f)) is not None and frame_timestamp(m) in library_times
    )


def _staged_files(spath: str) -> list[str]:
    """Relative paths of every file under a staged folder's merge folders."""
    out = []
    for folder in merge_folders(spath):
        for root, _dirs, files in os.walk(os.path.join(spath, folder)):
            for f in files:
                if not f.startswith("."):
                    out.append(os.path.relpath(os.path.join(root, f), spath))
    return sorted(out)


def merge_file_clashes(spath: str, target_session: str) -> list[str]:
    """Staged files whose destination inside the library session already exists."""
    return [
        rel for rel in _staged_files(spath) if os.path.exists(os.path.join(target_session, rel))
    ]


def merge_calibration(spath: str, target_session: str) -> list[str]:
    """Move a merge entry's Light/Flat folders into the library session.

    A folder the session lacks moves whole; one it already has (Light, or a
    hand-filed partial flat set) receives the staged files one by one. The
    staged folder is removed once empty. Returns action-log lines.
    """
    lines: list[str] = []
    for folder in merge_folders(spath):
        src, dst = os.path.join(spath, folder), os.path.join(target_session, folder)
        if not os.path.exists(dst):
            shutil.move(src, dst)
            lines.append(f"move '{src}' → '{dst}'")
            continue
        n = 0
        for rel in _staged_files(spath):
            if not rel.startswith(folder + os.sep):
                continue
            os.makedirs(os.path.dirname(os.path.join(target_session, rel)), exist_ok=True)
            shutil.move(os.path.join(spath, rel), os.path.join(target_session, rel))
            n += 1
        shutil.rmtree(src)
        lines.append(f"merge {n} file(s) '{src}' → '{dst}' (folder already existed)")
    if not [e for e in os.listdir(spath) if not e.startswith(".")]:
        shutil.rmtree(spath)
        lines.append(f"rmdir '{spath}' (merged)")
    return lines


# ==========================================================================
# Library calibration sets (darks / bias staged by intake)
# ==========================================================================
def staged_calibration_sets(cal_root: str) -> list[str]:
    """Relative paths of every set folder (a folder holding files) under a staged CAL_ROOT."""
    out = []
    for root, _dirs, files in os.walk(cal_root):
        if any(not f.startswith(".") for f in files):
            out.append(os.path.relpath(root, cal_root))
    return sorted(out)


def _gain_token(folder: str) -> str:
    """'Gain125' → '125'; an ISO folder stays as written."""
    return folder[4:] if folder.startswith("Gain") else folder


def check_calibration_set(
    set_path: str, relpath: str, sensors: set[str], library_root: str
) -> tuple[list[str], list[str], list[str]]:
    """Validate one staged calibration set against its own path.

    The folder path names the camera, gain and (darks) exposure; every frame
    inside must be a dark/bias of that gain and exposure, or the set is not
    what its address says. Returns (errors, warnings, infos).
    """
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []
    parts = relpath.split(os.sep)
    kind = parts[0]
    if kind not in CAL_SET_DEPTH or len(parts) != CAL_SET_DEPTH[kind]:
        errors.append(
            f"not a library set path: expected {CAL_ROOT}/Dark/<Camera>/<Temp>/<Gain>/<Exp>/"
            f"Dark <date> or {CAL_ROOT}/Bias/<Camera>/<Gain>/<date>"
        )
        return errors, warnings, infos
    camera = parts[1]
    gain = _gain_token(parts[3] if kind == "Dark" else parts[2])
    exposure = float(parts[4][:-1]) if kind == "Dark" else None
    if camera not in sensors:
        warnings.append(f"camera {camera!r} not in registry sensor_values/")

    entries = sorted(e for e in os.listdir(set_path) if not e.startswith("."))
    subdirs = [e for e in entries if os.path.isdir(os.path.join(set_path, e))]
    if subdirs:
        errors.append(f"a set folder holds frames only; found sub-folder(s): {', '.join(subdirs)}")
    files = [e for e in entries if e not in subdirs]
    if not files:
        errors.append("empty set folder")
    wrong: Counter[str] = Counter()
    for name in files:
        m = parse_fits(name)
        if m is None:
            wrong["unparsed name"] += 1
            continue
        if frame_kind(m) != kind.lower():
            wrong[f"{frame_kind(m)} frame in a {kind} set"] += 1
            continue
        if (safe(m, "gain", "") or "") != gain:
            wrong[f"gain {safe(m, 'gain', '?')} in a gain-{gain} set"] += 1
            continue
        if exposure is not None and exposure_seconds(m) != exposure:
            wrong[f"{safe(m, 'exp', '?')}{safe(m, 'unit', 's')} frame in a {parts[4]} set"] += 1
    for what, n in sorted(wrong.items()):
        errors.append(f"{n} file(s): {what}")

    dest = os.path.join(library_root, CAL_ROOT, relpath)
    if os.path.isdir(dest):
        clashes = [f for f in files if os.path.exists(os.path.join(dest, f))]
        if clashes:
            errors.append(f"merge collision: {len(clashes)} file(s) already in the library set")
        else:
            infos.append(
                f"merges into the existing set ({len(os.listdir(dest))} file(s) already there)"
            )
    else:
        infos.append(f"destination: {CAL_ROOT}/{relpath}/")
    return errors, warnings, infos


def file_calibration_set(set_path: str, relpath: str, library_root: str) -> tuple[list[str], str]:
    """Move a validated set into the library; returns (action-log lines, 'FILED'|'MERGED').

    A set folder the library lacks moves whole (parents created); one it
    already has receives the files one by one. Emptied staged parents are
    removed up to the staged CAL_ROOT.
    """
    lines: list[str] = []
    dest = os.path.join(library_root, CAL_ROOT, relpath)
    if not os.path.isdir(dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(set_path, dest)
        lines.append(f"move '{set_path}' → '{dest}'")
        verb = "FILED"
    else:
        n = 0
        for name in sorted(os.listdir(set_path)):
            if name.startswith("."):
                continue
            shutil.move(os.path.join(set_path, name), os.path.join(dest, name))
            n += 1
        shutil.rmtree(set_path)
        lines.append(f"merge {n} file(s) '{set_path}' → '{dest}' (set already existed)")
        verb = "MERGED"
    parent = os.path.dirname(set_path)
    while os.path.basename(parent) != CAL_ROOT and not [
        e for e in os.listdir(parent) if not e.startswith(".")
    ]:
        shutil.rmtree(parent)
        parent = os.path.dirname(parent)
    return lines, verb


def check_session(
    spath: str,
    sname: str,
    targets: dict[str, str],
    reg_targets: dict[str, str],
    scopes: set[str],
    sensors: set[str],
    combos: set[str],
    library_root: str,
    other_libraries: list[tuple[str, str]] | None = None,
) -> tuple[list[str], list[str], list[str], str | None]:
    """Run every pre-flight check against one staged session folder.

    `other_libraries` — (label, root) of every other mounted library. A
    session already filed there (the archive, say) is still the one a merge
    entry belongs to, and still a collision for a stamped folder; the
    returned dest is then that library's absolute target-folder path.

    Args:
        spath: absolute path of the staged session folder.
        sname: folder basename.
        targets: target_id -> folder name map for the destination library.
        reg_targets: target_id -> folder name map for the registry
            (`_organization/target folders/`) — the single source of truth;
            used when the library has no folder for the target yet.
        scopes/sensors/combos: registry vocabularies.
        library_root: destination library root (for collision check).

    Returns:
        (errors, warnings, infos, dest_folder) — findings plus the target
        folder name the session files into (None when the name is unusable).
    """
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []
    dest: str | None = None

    m = SESSION_RE.match(sname)
    if not m:
        errors.append("name does not parse as `<Target_id> <Scope> <Sensor> <YYYY-MM-DD>`")
        return errors, warnings, infos, dest

    target_tok, scope, sensor, sdate = (
        m.group("target"),
        m.group("scope"),
        m.group("sensor"),
        m.group("date"),
    )
    try:
        session_date = dt.date.fromisoformat(sdate)
    except ValueError:
        errors.append(f"date token {sdate!r} is not a real calendar date")
        return errors, warnings, infos, dest

    # -- destination target folder ------------------------------------------
    # Adjacent-field sessions resolve to the BASE target's folder (see
    # ADJACENT_SUFFIX note above). The library folder wins when it exists;
    # otherwise the registry names the folder to create at filing time.
    lookup_tok = target_tok
    if target_tok.lower().endswith(ADJACENT_SUFFIX):
        lookup_tok = target_tok[: -len(ADJACENT_SUFFIX)]
    suffix_note = " (adjacent-field session → base target)" if lookup_tok != target_tok else ""
    tfolder = targets.get(lookup_tok)
    merge_only = is_merge_only(spath)
    has_lights = os.path.isdir(os.path.join(spath, LIGHT_DIRNAME))
    # Where does this session already live? The filing library first, then
    # every other mounted library: a session filed to the archive is still
    # the one its flats and recovered lights belong to.
    found = None  # (label, library root, target folder)
    if tfolder is not None and os.path.isdir(os.path.join(library_root, tfolder, sname)):
        found = ("", library_root, tfolder)
    else:
        for label, root in other_libraries or []:
            other_folder = library_target_map(root).get(lookup_tok)
            if other_folder and os.path.isdir(os.path.join(root, other_folder, sname)):
                found = (label, root, other_folder)
                break
    # A stamp-less folder (Light/Flat folders only) MERGES into the session
    # it names wherever that session is — intake's hosted flats and
    # recovered lights, or a hand-dropped top-up. With lights and no such
    # session it is simply a new session; flats alone with nothing to join
    # is an error. A stamped folder never merges: it claims to be a whole
    # session, so an existing one anywhere is a collision.
    if merge_only and found:
        label, root, folder = found
        existing = os.path.join(root, folder, sname)
        where = f"{folder}/" + (f" in library {label}" if label else "")
        dest = folder if root == library_root else os.path.join(root, folder)
        infos.append(f"destination: {where}{suffix_note}")
        clashes = merge_file_clashes(spath, existing)
        if clashes:
            errors.append(
                f"merge collision: {len(clashes)} file(s) already in {folder}/{sname}, "
                f"e.g. {clashes[0]}"
            )
        same_time = merge_light_clashes(spath, existing)
        if same_time:
            errors.append(
                f"merge collision: {same_time} staged light(s) already in {folder}/{sname} "
                f"by capture time (a duplicate under another name)"
            )
        n_lights = len(os.listdir(os.path.join(spath, LIGHT_DIRNAME))) if has_lights else 0
        infos.append(
            f"merge: {n_lights} light(s) + {len(calibration_folders(spath))} Flat folder(s) "
            f"→ existing session" + (f" ({label})" if label else "")
        )
    elif found:
        label, root, folder = found
        if tfolder is not None:
            dest = tfolder
            infos.append(f"destination: {tfolder}/{suffix_note}")
        errors.append(
            f"collision: {folder}/{sname} already exists in the library"
            + (f" {label}" if label else "")
        )
    elif merge_only and not has_lights:
        if tfolder is not None:
            dest = tfolder
        errors.append(
            f"merge-only folder (flats alone) but {sname} is not in the library — "
            f"no session to join"
        )
    elif tfolder is not None:
        dest = tfolder
        infos.append(f"destination: {tfolder}/{suffix_note}")
    elif lookup_tok in reg_targets:
        dest = reg_targets[lookup_tok]
        infos.append(f"destination: {dest}/ (created from the registry){suffix_note}")
    else:
        catalog_number = lookup_tok.replace("_", " ")
        errors.append(
            f"target token {lookup_tok!r} matches neither a library target folder nor a "
            f'registry entry — create the folder "{catalog_number} <common name>" in '
            f"{astro_config.org_path('target folders')}/ and re-run"
        )

    # -- registry vocabularies ----------------------------------------------
    if scope not in scopes:
        warnings.append(f"scope {scope!r} not in registry scope_values/")
    if sensor not in sensors:
        warnings.append(f"sensor {sensor!r} not in registry sensor_values/")
    if f"{scope}_{sensor}" not in combos:
        warnings.append(f"combo {scope}_{sensor} not in registry scope+sensor_values/")

    # -- frames ---------------------------------------------------------------
    kinds: Counter[str] = Counter()
    unparsed: list[str] = []
    ms_lights = 0
    light_secs = 0.0
    rejected = 0
    frame_targets: Counter[str] = Counter()
    date_skew: Counter[str] = Counter()

    marked_outside: list[str] = []
    for fpath, is_rej, fm in walk_fits(spath):
        fname = os.path.basename(fpath)
        if is_marked_bad(fname) and not in_rejected_dir(
            os.path.relpath(os.path.dirname(fpath), spath)
        ):
            marked_outside.append(fname)
        if fm is None:
            if not is_non_science(fname):
                unparsed.append(fname)
            continue
        kind = frame_kind(fm)
        kinds[kind] += 1
        if is_rej:
            rejected += 1
        if kind == "light":
            secs = exposure_seconds(fm)
            if secs is None:
                ms_lights += 1
            elif not is_rej:
                light_secs += secs
            ft = safe(fm, "target")
            if ft:
                frame_targets[ft] += 1
        fdt = safe(fm, "dt") or safe(fm, "date")
        if fdt:
            try:
                fdate = dt.datetime.strptime(fdt[:8], "%Y%m%d").date()
                if abs((fdate - session_date).days) > MAX_FRAME_DATE_SKEW_DAYS:
                    date_skew[str(fdate)] += 1
            except ValueError:
                pass

    if kinds.get("light", 0) == 0 and not merge_only:
        warnings.append("no light frames found")
    else:
        infos.append(
            f"frames: {dict(kinds)} | rejected: {rejected} | "
            f"kept integration: {light_secs / 3600:.2f} h"
        )

    for ft, n in frame_targets.items():
        # Adjacent-aware: 'M 12', 'M_12 adjacent' and folder token
        # 'M_12_adjacent' are the same target — only a real disagreement warns.
        if target_base(ft) != target_base(target_tok):
            warnings.append(f"{n} light frame(s) name target {ft!r} ≠ folder target {target_tok!r}")
    if date_skew:
        warnings.append(
            f"frame dates >±{MAX_FRAME_DATE_SKEW_DAYS}d from session date: " f"{dict(date_skew)}"
        )
    if marked_outside:
        warnings.append(
            f"{len(marked_outside)} frame(s) marked BAD_ in NINA sit outside Rejected/ "
            f"(counted as rejected; a stack would still load them) — move them to Rejected/, "
            f"e.g. {marked_outside[0]!r}"
        )
    if ms_lights:
        infos.append(f"{ms_lights} ms-unit light(s) — excluded from integration totals")
    if unparsed:
        infos.append(f"{len(unparsed)} unparsed FITS filename(s), e.g. {unparsed[0]!r}")

    return errors, warnings, infos, dest


def main() -> None:
    """Parse arguments, run pre-flight over the staging folder, print a report."""
    libs = astro_config.load_libraries()
    working = next(
        (lib for lib in libs if lib["role"] == "working" and os.path.isdir(lib["path"])), None
    )
    default_library = working["path"] if working else None
    default_staging = os.path.join(default_library, STAGING_DIRNAME) if default_library else None

    ap = argparse.ArgumentParser(
        description="Validate staged sessions before moving " "them into a capture library."
    )
    ap.add_argument(
        "--staging",
        default=default_staging,
        help=f"staged-sessions folder (default: <first mounted working library>/{STAGING_DIRNAME})",
    )
    ap.add_argument(
        "--library",
        default=default_library,
        help="destination library root (default: the first mounted working library)",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help="file the passing sessions into the library (creates "
        "the target folder from the registry when missing)",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="with --apply: also file sessions that only have warnings",
    )
    ap.add_argument(
        "--unmounted-ok",
        action="store_true",
        help="with --apply: file although a configured library is not mounted (a session "
        "already filed there is invisible: its merge entry would FAIL, a duplicate would file)",
    )
    args = ap.parse_args()

    if not args.staging or not os.path.isdir(args.staging):
        sys.exit(f"Staging folder not found: {args.staging}")
    if not args.library or not os.path.isdir(args.library):
        sys.exit(f"Destination library not found: {args.library}")
    unmounted = [lib["label"] for lib in libs if not os.path.isdir(lib["path"])]
    if args.apply and unmounted and not args.unmounted_ok:
        sys.exit(
            f"Library {', '.join(unmounted)} not mounted — sessions filed there are invisible "
            f"(a merge entry for one would FAIL, a stamped duplicate would file as new); "
            f"mount it, or add --unmounted-ok to file anyway"
        )

    targets = library_target_map(args.library)
    reg_targets = {
        parse_target_folder(name)["target_id"]: name for name in registry_names("target folders")
    }
    scopes = registry_names("scope_values")
    sensors = registry_names("sensor_values")
    combos = registry_names("scope+sensor_values")

    link = load_intake_link(args.staging, default_staging)
    other_libraries = [
        (lib["label"], lib["path"])
        for lib in libs
        if os.path.isdir(lib["path"])
        and os.path.realpath(lib["path"]) != os.path.realpath(args.library)
    ]

    print(f"Pre-flight: {args.staging}")
    print(f"Library   : {args.library}")
    for label in unmounted:
        print(f"Library   : WARN {label} NOT MOUNTED — its sessions are invisible to this run")
    print(
        f"Registry  : {len(scopes)} scopes, {len(sensors)} sensors, {len(combos)} combos, "
        f"{len(targets)} library targets"
    )
    if link["note"]:
        print(f"Intake    : {link['note']}")
    if link["ledger_path"]:
        print(
            f"Intake    : ledger {link['ledger_path']} "
            f"({len(link['provenance'])} session(s) recorded)"
        )
    if link["other_staging"]:
        print(
            f"Intake    : WARN intake stages to '{link['other_staging']}' — not this folder; "
            f"{link['other_count']} session(s) are waiting there"
        )
    print()

    n_err = n_warn = n_filed = 0
    log_lines: list[str] = []
    if args.apply and unmounted:
        log_lines.append(
            f"note --unmounted-ok: filed with library {', '.join(unmounted)} NOT MOUNTED"
        )
    entries = sorted(
        d
        for d in os.listdir(args.staging)
        if not d.startswith(".") and os.path.isdir(os.path.join(args.staging, d))
    )
    for sname in entries:
        spath = os.path.join(args.staging, sname)
        if sname == CAL_ROOT:
            for relpath in staged_calibration_sets(spath):
                set_path = os.path.join(spath, relpath)
                errors, warnings, infos = check_calibration_set(
                    set_path, relpath, sensors, args.library
                )
                verdict = "FAIL" if errors else ("WARN" if warnings else "OK")
                print(f"[{verdict}] {CAL_ROOT}/{relpath}")
                prov = link["provenance"].get(f"{CAL_ROOT}/{relpath}")
                if prov:
                    print(f"    from  {prov}")
                elif link["ledger_path"]:
                    print("    from  not in the intake ledger — hand-dropped or pre-intake")
                for e in errors:
                    print(f"    ERROR {e}")
                for w in warnings:
                    print(f"    WARN  {w}")
                for i in infos:
                    print(f"    info  {i}")
                n_err += len(errors)
                n_warn += len(warnings)
                if args.apply and not errors and (not warnings or args.force):
                    lines, verb = file_calibration_set(set_path, relpath, args.library)
                    log_lines.extend(lines)
                    n_filed += 1
                    print(f"    {verb} → {CAL_ROOT}/{relpath}")
            if args.apply and not [e for e in os.listdir(spath) if not e.startswith(".")]:
                shutil.rmtree(spath)
                log_lines.append(f"rmdir '{spath}' (every set filed)")
            continue
        errors, warnings, infos, dest = check_session(
            spath,
            sname,
            targets,
            reg_targets,
            scopes,
            sensors,
            combos,
            args.library,
            other_libraries,
        )
        verdict = "FAIL" if errors else ("WARN" if warnings else "OK")
        print(f"[{verdict}] {sname}")
        prov = link["provenance"].get(sname)
        if prov:
            print(f"    from  {prov}")
        elif link["ledger_path"]:
            print("    from  not in the intake ledger — hand-dropped or pre-intake")
        for e in errors:
            print(f"    ERROR {e}")
        for w in warnings:
            print(f"    WARN  {w}")
        for i in infos:
            print(f"    info  {i}")
        n_err += len(errors)
        n_warn += len(warnings)

        if args.apply and dest and not errors and (not warnings or args.force):
            tdir = dest if os.path.isabs(dest) else os.path.join(args.library, dest)
            if is_merge_only(spath):
                log_lines.extend(merge_calibration(spath, os.path.join(tdir, sname)))
                n_filed += 1
                print(
                    f"    MERGED → {os.path.join(tdir, sname) if os.path.isabs(dest) else f'{dest}/{sname}'}"
                )
                continue
            if not os.path.isdir(tdir):
                os.makedirs(tdir)
                log_lines.append(f"mkdir '{tdir}'")
            shutil.move(spath, os.path.join(tdir, sname))
            log_lines.append(f"move '{spath}' → '{os.path.join(tdir, sname)}'")
            targets[parse_target_folder(dest)["target_id"]] = dest
            n_filed += 1
            print(f"    FILED → {dest}/{sname}")

    astro_config.log_actions("preflight", log_lines)
    summary = f"\n{len(entries)} folder(s): {n_err} error(s), {n_warn} warning(s)"
    if args.apply:
        summary += f", {n_filed} filed"
        if n_filed:
            summary += " — run refresh.py to pick them up"
    print(summary)
    sys.exit(1 if n_err else 0)


if __name__ == "__main__":
    main()
