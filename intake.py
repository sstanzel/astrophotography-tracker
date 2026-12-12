#!/usr/bin/env python3
"""intake.py — plan-first importer: CCC device dumps → staged session folders.

The pipeline step BEFORE preflight. Each capture device (ASIAir, NINA PC) is
cloned by Carbon Copy Cloner into an import area that is NEVER modified here —
intake only reads it. From those device trees intake groups science frames
into correctly-named session folders (`<Target_id> <Scope> <Sensor>
<YYYY-MM-DD>`), copies them into `_sessions to organize`, and stamps the
per-session templates. preflight.py stays the gate that files sessions into
the library.

Safety invariants:
  * The source tree is opened read-only everywhere; the only writes are
    `.part` files + renames under staging, and ledger rows after verification.
  * Every scanned file gets exactly one disposition; the census equation is
    printed every run and a nonzero remainder is a bug (exit 1).

All device / rig / naming specifics live in `_organization/intake.toml`
(template: templates/intake.example.toml) — none in this code.

Usage:
    python3 intake.py                    # plan only (default, read-only)
    python3 intake.py --show-config      # parse + print the resolved config
    python3 intake.py --config PATH      # alternate config (dev/test)
"""

import argparse
import collections
import datetime as dt
import hashlib
import os
import re
import shutil
import sys
import tomllib

# preflight/ingest are imported lazily from the top level; the shared modules
# (astro_config, intake_scan, intake_ledger, fits_parser) live in internal/.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "internal"))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
import intake_ledger  # noqa: E402
import intake_scan  # noqa: E402

from intake_scan import (  # noqa: E402
    LIBRARY_CAL_ROOT,
    calibration_sets,
    flat_folder_name,  # noqa: F401  (re-exported for tests and callers)
    flat_groups,
    group_sessions,
    host_unattached,
    resolve_rig,  # noqa: F401  (re-exported for tests and callers)
    rig_is_dated,
    LIGHT_SUBDIR,
    REJECTED_SUBDIR,
    LOG_SUBDIR,
)

VALID_LAYOUTS = ("asiair", "nina", "dslr")
VALID_HASHES = ("sha256", "sha1", "md5")
DEFAULT_LEDGER_NAME = "intake_ledger.db"


# ==========================================================================
# Config loading
# ==========================================================================
def _as_date(value, where: str, errors: list[str]):
    """Coerce a TOML date or ISO string to datetime.date (None passes through)."""
    if value is None or isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        errors.append(f"{where}: {value!r} is not a date (use YYYY-MM-DD)")
        return None


def _resolve_source_path(value: str, import_root: str, where: str, errors: list[str]) -> str:
    """Absolute form of a [[source]] path/logs value.

    Absolute values pass through; relative ones are joined onto import_root.
    A relative value with no import_root is a config error (recorded in
    errors, value returned unchanged so loading can continue).
    """
    if not value or os.path.isabs(value):
        return value
    if not import_root:
        errors.append(f"{where}: {value!r} is relative but [intake] import_root is not set")
        return value
    return os.path.normpath(os.path.join(import_root, value))


def load_intake_config(path: str) -> dict:
    """Parse and validate intake.toml.

    Args:
        path: absolute path of the config file.

    Returns:
        {'settings': dict, 'sources': [dict], 'rigs': [dict], 'ignores': [dict]}
        — sources carry id/label/path/layout/logs with path and logs already
        absolute (relative values are joined onto [intake] import_root); rigs
        carry source/camera/scope/sensor/adjacent plus optional from/to dates.

    Raises:
        SystemExit: on a missing/unparseable file or any validation problem —
            every problem is listed, one line each, so one run fixes them all.
    """
    if not os.path.exists(path):
        raise SystemExit(
            f"Intake config not found:\n  {path}\n\n"
            f"Copy templates/intake.example.toml to _organization/intake.toml "
            f"and edit the [[source]] and [[rig]] blocks."
        )
    try:
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"{path}: TOML syntax error: {exc}")

    errors: list[str] = []
    settings_raw = raw.get("intake", {})
    settings = {
        "staging": str(settings_raw.get("staging", "") or ""),
        "pxiproject_template": str(settings_raw.get("pxiproject_template", "") or ""),
        "hash": str(settings_raw.get("hash", "sha256") or "sha256").lower(),
        "copy_chn_logs": bool(settings_raw.get("copy_chn_logs", False)),
        "ledger": str(settings_raw.get("ledger", "") or ""),
        # The one folder every device dump lives under. Declared once so a
        # rename is a one-line fix and so intake can notice dump folders that
        # no [[source]] covers (see unconfigured_root_folders).
        "import_root": str(settings_raw.get("import_root", "") or "").strip(),
        "ignore_root_folders": settings_raw.get("ignore_root_folders", []) or [],
        # The capture location's IANA zone — dates mtime-based frames (dslr
        # card dumps; filename stamps are already device-local). Change it
        # for an away-from-home import run, then change it back; see USAGE.md.
        "timezone": str(
            settings_raw.get("timezone", astro_config.DEFAULT_TIMEZONE)
            or astro_config.DEFAULT_TIMEZONE
        ),
    }
    if settings["hash"] not in VALID_HASHES:
        errors.append(f"[intake] hash {settings['hash']!r} not one of {VALID_HASHES}")
    if settings["import_root"] and not os.path.isabs(settings["import_root"]):
        errors.append(f"[intake] import_root {settings['import_root']!r} must be an absolute path")
    if not isinstance(settings["ignore_root_folders"], list) or not all(
        isinstance(name, str) for name in settings["ignore_root_folders"]
    ):
        errors.append("[intake] ignore_root_folders must be a list of folder names")
        settings["ignore_root_folders"] = []
    try:
        intake_scan.load_timezone(settings["timezone"])
    except SystemExit as exc:
        errors.append(str(exc))

    sources: list[dict] = []
    seen_ids: set[str] = set()
    for i, b in enumerate(raw.get("source", [])):
        where = f"[[source]] #{i + 1}"
        sid = str(b.get("id", "") or "").strip()
        spath = str(b.get("path", "") or "").strip()
        logs = str(b.get("logs", "") or "").strip()
        layout = str(b.get("layout", "") or "").strip().lower()
        if not sid:
            errors.append(f"{where}: missing id")
        elif sid in seen_ids:
            errors.append(f"{where}: duplicate id {sid!r}")
        seen_ids.add(sid)
        if not spath:
            errors.append(f"{where} ({sid}): missing path")
        spath = _resolve_source_path(
            spath, settings["import_root"], f"{where} ({sid}): path", errors
        )
        logs = _resolve_source_path(logs, settings["import_root"], f"{where} ({sid}): logs", errors)
        if layout not in VALID_LAYOUTS:
            errors.append(f"{where} ({sid}): layout {layout!r} not one of {VALID_LAYOUTS}")
        sources.append(
            {
                "id": sid,
                "label": str(b.get("label", "") or sid).strip(),
                "path": spath,
                "layout": layout,
                # Optional extra directory walked as a log folder — for capture
                # setups whose guiding logs live OUTSIDE the source root (e.g.
                # PHD2 on a NINA PC writing to a sibling PHD2/ folder).
                "logs": logs,
            }
        )
    if not sources:
        errors.append("no [[source]] blocks — nothing to import from")

    rigs: list[dict] = []
    for i, b in enumerate(raw.get("rig", [])):
        where = f"[[rig]] #{i + 1}"
        source = str(b.get("source", "") or "").strip()
        camera = str(b.get("camera", "") or "").strip()
        scope = str(b.get("scope", "") or "").strip()
        sensor = str(b.get("sensor", "") or "").strip()
        if not source or (seen_ids and source not in seen_ids):
            errors.append(f"{where}: source {source!r} does not match any [[source]] id")
        for key, val in (("camera", camera), ("scope", scope), ("sensor", sensor)):
            if not val:
                errors.append(f"{where} ({source}/{camera or '?'}): missing {key}")
        # Scope/sensor become session-name tokens, which are whitespace-split.
        for key, val in (("scope", scope), ("sensor", sensor)):
            if " " in val:
                errors.append(f"{where} ({source}/{camera}): {key} {val!r} contains a space")
        rigs.append(
            {
                "source": source,
                "camera": camera,
                "scope": scope,
                "sensor": sensor,
                "adjacent": bool(b.get("adjacent", False)),
                "from": _as_date(b.get("from"), f"{where}: from", errors),
                "to": _as_date(b.get("to"), f"{where}: to", errors),
            }
        )

    ignores: list[dict] = []
    for i, b in enumerate(raw.get("ignore", [])):
        where = f"[[ignore]] #{i + 1}"
        entry = {
            "source": str(b.get("source", "") or "").strip(),
            "target": str(b.get("target", "") or "").strip(),
            "night": _as_date(b.get("night"), f"{where}: night", errors),
        }
        if not (entry["source"] or entry["target"] or entry["night"]):
            errors.append(f"{where}: needs at least one of source/target/night")
        if entry["source"] and seen_ids and entry["source"] not in seen_ids:
            errors.append(f"{where}: source {entry['source']!r} does not match any [[source]] id")
        ignores.append(entry)

    _check_rig_conflicts(rigs, errors)
    if errors:
        raise SystemExit(f"{path}: {len(errors)} problem(s):\n  " + "\n  ".join(errors))
    return {"settings": settings, "sources": sources, "rigs": rigs, "ignores": ignores}


def ignore_match(ignores: list[dict], session: dict) -> dict | None:
    """The first [[ignore]] block matching a planned session, or None.

    All keys present in a block must match (AND); target compares against the
    session's normalized target id, case-insensitive, underscores or spaces.
    """
    sess_target = session["name"].split(" ")[0].lower()
    for ig in ignores:
        if ig["source"] and ig["source"] != session["source"]:
            continue
        if ig["target"] and ig["target"].replace(" ", "_").lower() != sess_target:
            continue
        if ig["night"] and ig["night"] != session["night"]:
            continue
        return ig
    return None


def _check_rig_conflicts(rigs: list[dict], errors: list[str]) -> None:
    """Flag ambiguous [[rig]] sets: overlapping dated ranges or duplicate
    open-ended entries for the same (source, camera)."""
    by_key: dict[tuple[str, str], list[dict]] = {}
    for r in rigs:
        by_key.setdefault((r["source"], r["camera"]), []).append(r)
    for (source, camera), group in by_key.items():
        open_ended = [r for r in group if not rig_is_dated(r)]
        if len(open_ended) > 1:
            errors.append(f"[[rig]] {source}/{camera}: more than one open-ended entry")
        dated = [r for r in group if rig_is_dated(r)]
        for a_i, a in enumerate(dated):
            for b in dated[a_i + 1 :]:
                a_from = a["from"] or dt.date.min
                a_to = a["to"] or dt.date.max
                b_from = b["from"] or dt.date.min
                b_to = b["to"] or dt.date.max
                if a_from <= b_to and b_from <= a_to:
                    errors.append(f"[[rig]] {source}/{camera}: dated ranges overlap")


# ==========================================================================
# Resolved paths
# ==========================================================================
def resolve_staging(settings: dict) -> str | None:
    """The staging directory: [intake] staging, or the working library's
    `_sessions to organize` (preflight's default)."""
    if settings["staging"]:
        return settings["staging"]
    from preflight import STAGING_DIRNAME  # local import: needs config.toml

    libs = astro_config.load_libraries()
    working = next(
        (lib for lib in libs if lib["role"] == "working" and os.path.isdir(lib["path"])), None
    )
    return os.path.join(working["path"], STAGING_DIRNAME) if working else None


def resolve_ledger(settings: dict) -> str:
    """The ledger DB path: [intake] ledger, or _organization/intake_ledger.db."""
    return settings["ledger"] or astro_config.org_path(DEFAULT_LEDGER_NAME)


# ==========================================================================
# --show-config
# ==========================================================================
def import_root_problem(settings: dict) -> str | None:
    """Why the configured import root is unusable, or None when it exists or is unset.

    Names the nearest ancestor that does exist so a renamed folder (the
    volume is there, the folder is not) reads differently from a dismounted
    volume (only the mount point's parent, e.g. /Volumes, exists).
    """
    root = settings.get("import_root", "")
    if not root or os.path.isdir(root):
        return None
    ancestor = os.path.dirname(root.rstrip(os.sep))
    while ancestor and not os.path.isdir(ancestor):
        parent = os.path.dirname(ancestor)
        if parent == ancestor:
            break
        ancestor = parent
    return (
        f"import root not found:\n  {root}\n"
        f"nearest existing folder:\n  {ancestor or os.sep}\n"
        "If that folder is on the volume, the import root was renamed or moved — "
        "update [intake] import_root in intake.toml. If it is only the mount point's "
        "parent (e.g. /Volumes), the volume is not mounted."
    )


def unconfigured_root_folders(cfg: dict) -> list[str]:
    """Top-level folders under import_root that no [[source]] path or logs covers.

    A folder is covered when a configured path equals it or lies beneath it
    (Mele1_data is covered by Mele1_data/NINA and Mele1_data/PHD2). Hidden
    entries and names listed in [intake] ignore_root_folders are left out.
    Returns [] when no import root is configured, it does not exist, or a
    source IS the root (its walk already covers everything).
    """
    root = cfg["settings"].get("import_root", "")
    if not root or not os.path.isdir(root):
        return []
    covered: set[str] = set()
    for source in cfg["sources"]:
        for path in (source["path"], source["logs"]):
            if not path:
                continue
            rel = os.path.relpath(os.path.normpath(path), root)
            if rel == ".":
                return []
            if not rel.startswith(".."):
                covered.add(rel.split(os.sep)[0])
    ignored = set(cfg["settings"].get("ignore_root_folders", []))
    return sorted(
        name
        for name in os.listdir(root)
        if os.path.isdir(os.path.join(root, name))
        and not name.startswith(".")
        and name not in covered
        and name not in ignored
    )


def require_import_root(settings: dict) -> None:
    """Exit with the import-root diagnosis when the configured root is missing."""
    problem = import_root_problem(settings)
    if problem:
        raise SystemExit(problem)


def print_unconfigured(root: str, names: list[str]) -> None:
    """The block both --census and the plan print for uncovered dump folders."""
    print("\nunconfigured folders under the import root — NOT scanned, nothing in them is counted")
    for name in names:
        print(f"  {os.path.join(root, name)}")
    print(
        "  add a [[source]] block for each, or list the name under [intake] "
        "ignore_root_folders; --apply is blocked until then"
    )


def show_config(cfg: dict, config_path: str) -> None:
    """Print the resolved configuration: settings, sources, rig table."""
    settings = cfg["settings"]
    staging = resolve_staging(settings)
    template = settings["pxiproject_template"]

    print(f"Intake config : {config_path}")
    print(f"Staging       : {staging or 'NOT RESOLVED — no mounted working library'}")
    print(f"Ledger        : {resolve_ledger(settings)}")
    print(f"Hash          : {settings['hash']}")
    if template:
        state = "" if os.path.isdir(template) else "  (NOT FOUND — stamping will be skipped)"
        print(f"pxiproject    : {template}{state}")
    else:
        print("pxiproject    : not set — session projects will not be stamped")
    print(f"CHN logs      : {'copied' if settings['copy_chn_logs'] else 'skipped'}")
    print(f"Timezone      : {settings['timezone']}  (civil-night dating)")
    if settings["import_root"]:
        state = "mounted" if os.path.isdir(settings["import_root"]) else "NOT FOUND"
        print(f"Import root   : {settings['import_root']}  ({state})")
        if settings["ignore_root_folders"]:
            print(
                f"              ignored root folders: {', '.join(settings['ignore_root_folders'])}"
            )
        unconfigured = unconfigured_root_folders(cfg)
        if unconfigured:
            print(f"              UNCONFIGURED root folders: {', '.join(unconfigured)}")
    else:
        print("Import root   : not set — source paths are absolute; new dump folders go unnoticed")

    print(f"\nSources ({len(cfg['sources'])}):")
    for s in cfg["sources"]:
        state = "mounted" if os.path.isdir(s["path"]) else "NOT MOUNTED"
        print(f"  [{s['id']}] {s['label']} — layout {s['layout']}, {state}")
        print(f"      {s['path']}")
        if s["logs"]:
            note = "" if os.path.isdir(s["logs"]) else "  (NOT FOUND)"
            print(f"      logs: {s['logs']}{note}")

    bins = cfg.get("dark_bins") or intake_scan.DEFAULT_DARK_BINS
    print(
        f"\nDark temperature bins ({intake_scan.DARK_BINS_FILE} [dark_bins]): every "
        f"{bins['step_c']:g} °C, frames within ±{bins['tolerance_c']:g} °C, "
        f"edge warning under {bins['edge_warn_c']:g} °C"
    )
    print(f"\nRig mappings ({len(cfg['rigs'])}):")
    for r in cfg["rigs"]:
        span = ""
        if rig_is_dated(r):
            span = f"  ({r['from'] or '…'} → {r['to'] or '…'})"
        adj = "  [adjacent]" if r["adjacent"] else ""
        print(f"  {r['source']} / {r['camera']:<16} → {r['scope']} + {r['sensor']}{span}{adj}")


# ==========================================================================
# --census
# ==========================================================================
def _gb(n_bytes: int) -> str:
    return f"{n_bytes / 1e9:,.1f} GB"


def _census_equation(scan: dict) -> tuple[str, int]:
    """The census invariant for one scanned source.

    Returns:
        (equation line, remainder) — remainder must be 0; anything else means
        a file got zero or two dispositions, which is a bug in the scanner.
    """
    parts = [
        (len(scan["science"]), "science"),
        (len(scan["logs"]), "logs"),
        (len(scan["non_science"]), "non-science"),
        (len(scan["ignored"]), "ignored"),
        (len(scan["junk"]), "junk"),
        (len(scan["quarantine"]), "quarantine"),
    ]
    remainder = scan["scanned"] - sum(n for n, _ in parts)
    eq = " + ".join(f"{n:,} {label}" for n, label in parts)
    return f"census {scan['scanned']:,} = {eq} · remainder {remainder}", remainder


def _grouped_counter(records: list[dict], key) -> list[tuple[str, int]]:
    """Count records by a key function, most-common first."""
    counts: dict[str, int] = {}
    for rec in records:
        counts[key(rec)] = counts.get(key(rec), 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])


def render_census(source: dict, scan: dict, verbose: bool) -> int:
    """Print one source's census block; return the equation remainder."""
    print(f"\n[{source['id']}] {source['label']} — layout {source['layout']}")
    print(f"  scanned {scan['scanned']:,} files · {_gb(scan['bytes'])}")

    science = scan["science"]
    if science:
        kinds = " · ".join(f"{k} {n:,}" for k, n in _grouped_counter(science, lambda r: r["kind"]))
        grammars = ", ".join(
            f"{g} {n:,}" for g, n in _grouped_counter(science, lambda r: r["grammar"])
        )
        cameras = ", ".join(f"{c} {n:,}" for c, n in _grouped_counter(science, lambda r: r["cam"]))
        nights = sorted({r["night"] for r in science})
        print(f"  science {len(science):,}: {kinds}")
        print(f"    grammars: {grammars}")
        print(f"    cameras : {cameras}")
        print(f"    nights  : {len(nights)} ({nights[0]} → {nights[-1]})")
    else:
        print("  science 0")

    print(
        f"  logs {len(scan['logs']):,} · non-science {len(scan['non_science']):,} · "
        f"ignored {len(scan['ignored']):,} · junk {len(scan['junk']):,} · "
        f"quarantine {len(scan['quarantine']):,}"
    )
    if scan["pruned_dirs"]:
        print(f"  pruned dirs (never entered): {', '.join(scan['pruned_dirs'])}")
    if scan.get("logs_dir_missing"):
        print(f"  warning: configured logs folder not found: {scan['logs_dir_missing']}")

    for rec in scan["quarantine"] if verbose else []:
        print(f"    quarantine: {rec['relpath']} — {rec.get('reason', '?')}")
    if scan["quarantine"] and not verbose:
        by_dir = _grouped_counter(
            scan["quarantine"], lambda r: os.path.dirname(r["relpath"]) or "."
        )
        for d, n in by_dir:
            example = next(
                os.path.basename(r["relpath"])
                for r in scan["quarantine"]
                if (os.path.dirname(r["relpath"]) or ".") == d
            )
            print(f"    quarantine: {d}/ — {n:,} file(s), e.g. {example}")
    if scan["ignored"]:
        by_ext = _grouped_counter(
            scan["ignored"], lambda r: os.path.splitext(r["relpath"])[1].lower() or "(none)"
        )
        detail = ", ".join(f"{ext} {n:,}" for ext, n in by_ext)
        print(f"    ignored by extension: {detail}")

    equation, remainder = _census_equation(scan)
    print(f"  {equation}")
    if remainder:
        print("  ERROR census remainder is not zero — scanner bug, do not trust this run")
    return remainder


def run_census(cfg: dict, args) -> None:
    """Scan every (selected, mounted) source and print the census."""
    sources = [s for s in cfg["sources"] if not args.source or s["id"] in args.source]
    if not sources:
        raise SystemExit(f"no source matches {args.source}")

    require_import_root(cfg["settings"])
    bad = 0
    for source in sources:
        if not os.path.isdir(source["path"]):
            print(f"\n[{source['id']}] {source['label']} — NOT MOUNTED, skipped")
            continue
        scan = intake_scan.scan_source(source, cfg["settings"])
        bad += 1 if render_census(source, scan, args.verbose) else 0
    unconfigured = unconfigured_root_folders(cfg)
    if unconfigured:
        print_unconfigured(cfg["settings"]["import_root"], unconfigured)
        bad += 1
    print("\ncensus only — nothing was copied.")
    sys.exit(1 if bad else 0)


# ==========================================================================
# Library dedupe index + preflight projection
# ==========================================================================
def unmounted_labels(lib_index: dict) -> list[str]:
    """Labels of configured libraries that are not mounted right now."""
    return [label for label, _path, mounted in lib_index["libraries"] if not mounted]


def build_library_index() -> dict:
    """Index every session folder in every mounted configured library.

    A projected session that already exists anywhere is `already in library`
    (never copied); a session for the SAME destination folder + night under a
    different name (companion-galaxy naming like NGC_3729 inside the NGC 3718
    folder, a wrong rig token, a spelling variant) is surfaced for review
    instead of silently duplicated. The twin index keys on the session's
    PARENT FOLDER — the folder is the physical identity per the registry —
    with `_adjacent` sessions tracked apart (two rigs legitimately share a
    folder+night when one is the adjacent-field rig).

    Returns:
        {'names': {session name → absolute path},
         'by_folder_night': {(target folder, date) → [(session name, is_adjacent)]},
         'libraries': [(label, path, mounted)]}
    """
    from scan import SESSION_RE, parse_target_folder  # noqa: F401
    from preflight import ADJACENT_SUFFIX

    names: dict[str, str] = {}
    by_fn: dict[tuple, list[tuple[str, bool]]] = {}
    libraries: list[tuple[str, str, bool]] = []
    for lib in astro_config.load_libraries():
        mounted = os.path.isdir(lib["path"])
        libraries.append((lib["label"], lib["path"], mounted))
        if not mounted:
            continue
        for tf in sorted(os.listdir(lib["path"])):
            tfpath = os.path.join(lib["path"], tf)
            if tf.startswith((".", "_")) or not os.path.isdir(tfpath):
                continue
            for entry in sorted(os.listdir(tfpath)):
                m = SESSION_RE.match(entry)
                if not m or not os.path.isdir(os.path.join(tfpath, entry)):
                    continue
                names[entry] = os.path.join(tfpath, entry)
                is_adjacent = m.group("target").lower().endswith(ADJACENT_SUFFIX)
                by_fn.setdefault((tf, m.group("date")), []).append((entry, is_adjacent))
    return {"names": names, "by_folder_night": by_fn, "libraries": libraries}


# Recreatable working folders inside a session — copies of frames in there
# (PI Magic's Discarded/, PixInsight scratch) must not inflate the dedupe
# light count. Same concern as audit.py's SCRATCH_FRAME check.
SCRATCH_DIR_MARKERS = ("PI Process", "PI Magic")
SCRATCH_DIR_SUFFIXES = (".pxiproject", " Results")


def library_light_signature(session_path: str) -> tuple[int, set[str]]:
    """Light frames (kept + Rejected) in an existing library session:
    count plus their capture-identity tokens, excluding processing-scratch
    and results folders.

    The identity token matches what the intake scanner records per source
    frame ('sig'): for FITS lights the filename timestamp exactly as stamped
    (it survives every rename pass — rot-first, hand fixes — and never
    depends on the configured timezone); for DSLR raw images (CR3 and kin,
    which carry nothing in their names) the mtime in epoch seconds, preserved
    end-to-end by CCC and intake's own copy protocol. Signature overlap
    therefore means the same physical capture set — the check that lets the
    ±1-day dedupe probe tell an off-by-one duplicate from a genuine
    consecutive-night session.
    """
    from fits_parser import frame_kind, parse
    from intake_scan import frame_timestamp
    from scan import RAW_IMAGE_EXT

    n = 0
    sigs: set[str] = set()
    for root, dirs, files in os.walk(session_path):
        dirs[:] = [
            d for d in dirs if d not in SCRATCH_DIR_MARKERS and not d.endswith(SCRATCH_DIR_SUFFIXES)
        ]
        for f in files:
            if f.startswith("._"):
                continue
            if f.lower().endswith((".fit", ".fits", ".xisf")):
                m = parse(f)
                if m is None or frame_kind(m) != "light":
                    continue
                n += 1
                ts = frame_timestamp(m)
                if ts is not None:
                    sigs.add(ts.isoformat())
            elif f.lower().endswith(RAW_IMAGE_EXT):
                # A raw file can't declare its frame type; anything inside the
                # session-local calibration folder is a flat, not a light.
                rel = os.path.relpath(root, session_path)
                if any(part.startswith("Flat ") for part in rel.split(os.sep)):
                    continue
                fpath = os.path.join(root, f)
                try:
                    st = os.stat(fpath)
                except OSError:
                    continue
                n += 1
                sigs.add(str(st.st_mtime_ns // 1_000_000_000))
    return n, sigs


def library_light_names(session: dict) -> list[str]:
    """Kept light filenames of a session already filed in a library (Rejected/ excluded)."""
    names: list[str] = []
    for folder, _dirs, files in os.walk(session["library_path"]):
        if fits_parser.in_rejected_dir(os.path.relpath(folder, session["library_path"])):
            continue
        names += [f for f in files if f.lower().startswith("light")]
    return names


def load_registry_vocab() -> dict:
    """Registry vocabularies used by the projected preflight verdict."""
    from scan import parse_target_folder
    from preflight import registry_names

    return {
        "targets": {
            parse_target_folder(name)["target_id"]: name
            for name in registry_names("target folders")
        },
        "scopes": registry_names("scope_values"),
        "sensors": registry_names("sensor_values"),
        "combos": registry_names("scope+sensor_values"),
    }


def registry_folder_hint(target_id: str) -> str:
    """What to create so a target id is accepted: the registry folder name pattern."""
    catalog_number = target_id.replace("_", " ")
    return (
        f'create the folder "{catalog_number} <common name>" in '
        f"{astro_config.org_path('target folders')}/ "
        f'(catalog, number, common name — like "M 81 Bodes Galaxy"), then re-run'
    )


def similar_registry_targets(base: str, targets: dict[str, str], limit: int = 3) -> list[str]:
    """Registry target ids that a target id missing from the registry probably means.

    Checked in order, first hits first, no duplicates:
      1. the same id in another case ("m_52" → "M_52");
      2. a registry id followed by more words ("IC_5146_Cocoon_Nebula" →
         "IC_5146", "M_31_Andromeda" → "M_31"); the longest id wins;
      3. Caldwell spelled either way ("C_22" ↔ "Caldwell_22"), or the words
         appearing in a registry folder name ("Caldwell_5" → "IC 342 Caldwell 5");
      4. a close spelling (difflib, the original "did you mean"), except two
         different plain catalog numbers, which are different objects.

    Args:
        base: the target id without the adjacent suffix, as in a session name.
        targets: {registry target id: registry folder name}.
    """
    import difflib
    import re

    found: list[str] = []

    def add(tid: str) -> None:
        if tid not in found and tid != base:
            found.append(tid)

    low = base.lower()
    for tid in targets:
        if tid.lower() == low:
            add(tid)
    for tid in sorted(targets, key=len, reverse=True):
        if low.startswith(tid.lower() + "_"):
            add(tid)
            break
    phrases = [base.replace("_", " ")]
    m = re.fullmatch(r"(?i)(c|caldwell)_(\d+)", base)
    if m:
        phrases = [f"Caldwell {m.group(2)}", f"C {m.group(2)}"]
    for phrase in phrases:
        pat = re.compile(r"(?i)(?<![\w])" + re.escape(phrase) + r"(?![\w])")
        for tid, folder in sorted(targets.items()):
            if pat.search(folder):
                add(tid)
    for tid in difflib.get_close_matches(base, list(targets), n=1, cutoff=0.75):
        # Two plain catalog numbers that differ are two different objects
        # (M_52 vs M_5, NGC_7380 vs NGC_7635), not a misspelling.
        a, b = base.split("_", 2)[1:2], tid.split("_", 2)[1:2]
        if a and b and a[0].isdigit() and b[0].isdigit() and a[0] != b[0]:
            continue
        add(tid)
    return found[:limit]


def registry_miss_line(base: str, targets: dict[str, str]) -> str:
    """The reason line for a target id the registry does not know."""
    similar = similar_registry_targets(base, targets)
    line = f"target {base!r} is not in the registry"
    if similar:
        named = ", ".join(f'{tid!r} (folder "{targets[tid]}")' for tid in similar)
        line += f", but {named} {'is' if len(similar) == 1 else 'are'}. If the lights are that "
        line += "target, retarget them (below); otherwise "
    else:
        line += " — "
    return line + registry_folder_hint(base)


def retarget_hint(full_target: str, suggestion: str, light_dir: str | None) -> str:
    """The retarget.py preview command that rewrites a wrong target token in the files.

    Args:
        full_target: the target token as the session name has it, adjacent suffix included.
        suggestion: the registry id to write instead.
        light_dir: the folder holding the session's lights, or None for a placeholder.
    """
    from scan import ADJACENT_SUFFIX

    new = suggestion.replace("_", " ")
    if full_target.lower().endswith(ADJACENT_SUFFIX):
        new += " adjacent"
    folder = light_dir or "<the night's LIGHT folder>"
    return (
        f'to retarget: python3 retarget.py "{folder}" --from "{full_target}" '
        f'--target "{new}"   (preview; add --apply, then re-run intake). '
        f"retarget.py changes only the target token in the file names."
    )


def projected_preflight(
    session: dict, vocab: dict, staged_names: set[str], light_dir: str | None = None
) -> tuple[str, list[str]]:
    """The disk-independent subset of preflight's checks for a PLANNED session.

    (The full check_session() needs the folder on disk; --apply runs the real
    thing after copying. This projection covers name grammar, registry
    membership and staging collisions so problems show before any copy.)

    Returns:
        (verdict 'ok'|'warning'|'fail', reason lines)
    """
    from scan import SESSION_RE
    from preflight import ADJACENT_SUFFIX

    reasons: list[str] = []
    verdict = "ok"
    m = SESSION_RE.match(session["name"])
    if not m:  # unreachable by construction; a fail here is an intake bug
        return "fail", [f"name does not parse: {session['name']!r}"]

    base = m.group("target")
    if base.lower().endswith(ADJACENT_SUFFIX):
        base = base[: -len(ADJACENT_SUFFIX)]
    dest = vocab["targets"].get(base)
    if dest:
        reasons.append(f"destination: {dest}/")
    else:
        verdict = "fail"
        reasons.append(registry_miss_line(base, vocab["targets"]))
        similar = similar_registry_targets(base, vocab["targets"])
        if similar:
            reasons.append(retarget_hint(m.group("target"), similar[0], light_dir))

    rig = session["rig"]
    for value, vocab_key, label in (
        (rig["scope"], "scopes", "scope_values"),
        (rig["sensor"], "sensors", "sensor_values"),
        (f"{rig['scope']}_{rig['sensor']}", "combos", "scope+sensor_values"),
    ):
        if value not in vocab[vocab_key]:
            verdict = "warning" if verdict == "ok" else verdict
            reasons.append(f"{value!r} not in registry {label}/")

    if session["name"] in staged_names:
        verdict = "fail"
        reasons.append("a folder with this name is already sitting in staging")
    return verdict, reasons


# ==========================================================================
# Copy protocol — .part, hash-verify, atomic rename (see USAGE.md)
# ==========================================================================
COPY_CHUNK_BYTES = 1024 * 1024


def copy_verified(src: str, dest: str, hash_name: str) -> tuple[str, str | None]:
    """Copy one file with verification; never leaves a partial dest.

    Streams src → dest+'.part' hashing the source read, fsyncs, re-stats the
    source (a change means something wrote it mid-copy — the .part is deleted
    and the file stays new for the next run), re-reads the .part to verify the
    bytes that landed on the destination volume, then atomically renames.

    Args:
        src: absolute source path (opened read-only).
        dest: absolute final destination (must not exist).
        hash_name: digest name from [intake] hash.

    Returns:
        ('ok', hexdigest) on success; ('source-changed', None) or
        ('verify-failed', None) with the .part removed otherwise.
    """
    st0 = os.stat(src)
    part = dest + ".part"
    h = hashlib.new(hash_name)
    with open(src, "rb") as fin, open(part, "wb") as fout:
        while chunk := fin.read(COPY_CHUNK_BYTES):
            h.update(chunk)
            fout.write(chunk)
        fout.flush()
        os.fsync(fout.fileno())
    st1 = os.stat(src)
    if (st1.st_size, st1.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns):
        os.remove(part)
        return "source-changed", None
    h2 = hashlib.new(hash_name)
    with open(part, "rb") as fin:
        while chunk := fin.read(COPY_CHUNK_BYTES):
            h2.update(chunk)
    if h2.hexdigest() != h.hexdigest():
        os.remove(part)
        return "verify-failed", None
    os.rename(part, dest)
    os.utime(dest, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    try:  # best-effort directory durability (SMB volumes may refuse)
        dfd = os.open(os.path.dirname(dest), os.O_RDONLY)
        os.fsync(dfd)
        os.close(dfd)
    except OSError:
        pass
    return "ok", h.hexdigest()


# ==========================================================================
# Plan decisions (shared by the plan display and --apply)
# ==========================================================================
def _session_groups(session: dict) -> list[tuple[str, list[dict], str]]:
    """(label, records, dest subdir) for each mapping group of a session.

    Flats and dark-flats group by the night they were shot, so a session
    hosting a neighbouring night's set gets a second, correctly dated
    Flat folder.
    """
    if session.get("cal_set"):
        # A library dark/bias set: every frame goes straight into the set
        # folder (the staged path IS the library-relative destination).
        return [(f"{session['kind']}s", session["records"], "")]
    groups = flat_groups(session)
    if session.get("calibration_only"):
        # A hand-filed set for the same night may already exist under a
        # variant name (e.g. "Flat RASA8_ASI2600MCAir 2026-04-19"): stage into
        # that exact name so preflight merges files into it, not beside it.
        existing = existing_flat_folders(session["library_path"])
        renamed = []
        for label, records, dest_sub in groups:
            folder, sub = dest_sub.split("/", 1)
            night = folder.rsplit(" ", 1)[-1]
            folder = existing.get(night, folder)
            renamed.append((label, records, f"{folder}/{sub}"))
        groups = renamed
    kept = [r for r in session["lights"] if not r.get("rejected")]
    marked = [r for r in session["lights"] if r.get("rejected")]
    lights = [("lights", kept, LIGHT_SUBDIR)]
    if marked:
        # NINA BAD_ marks: straight into Rejected/, name unchanged, so the
        # scan counts them as captured-and-rejected and no stack loads them.
        lights.append(("rejected lights (BAD_)", marked, REJECTED_SUBDIR))
    return lights + groups + [("logs", session["logs"], LOG_SUBDIR)]


def existing_flat_folders(session_path: str) -> dict[str, str]:
    """{night date: Flat folder name} for the Flat folders a library session holds."""
    out: dict[str, str] = {}
    try:
        entries = os.listdir(session_path)
    except OSError:
        return out
    for e in sorted(entries):
        if _is_flat_folder(e):
            m = re.search(r"\d{4}-\d{2}-\d{2}", e)
            if m:
                out.setdefault(m.group(0), e)
    return out


def library_has_flats(session_path: str) -> bool:
    """True when a library session folder holds any Flat folder."""
    try:
        entries = os.listdir(session_path)
    except OSError:
        return False
    return any(_is_flat_folder(e) for e in entries)


def _is_flat_folder(name: str) -> bool:
    return name.startswith("Flat ") or name.endswith(" Flat")


def library_flat_basenames(session_path: str) -> set[str]:
    """Every file name under a library session's Flat folders (hand-filed sets included)."""
    names: set[str] = set()
    try:
        entries = os.listdir(session_path)
    except OSError:
        return names
    for e in entries:
        if not _is_flat_folder(e):
            continue
        for _root, _dirs, files in os.walk(os.path.join(session_path, e)):
            names.update(f for f in files if not f.startswith("._"))
    return names


def _filed_path(lib_index: dict, session_name: str, dest_relpath: str) -> str | None:
    """Where a ledger row's file would live if preflight already filed its
    session into a library — or None when the session isn't filed."""
    if session_name.startswith(LIBRARY_CAL_ROOT + "/"):
        for _label, root, mounted in lib_index["libraries"]:
            if mounted and os.path.exists(os.path.join(root, dest_relpath)):
                return os.path.join(root, dest_relpath)
        return None
    lib_session = lib_index["names"].get(session_name)
    if not lib_session:
        return None
    inner = dest_relpath.split("/", 1)
    return os.path.join(lib_session, inner[1]) if len(inner) == 2 else None


def library_cal_basenames(lib_index: dict, set_name: str) -> set[str]:
    """File names already in a library's copy of a calibration set folder."""
    names: set[str] = set()
    for _label, root, mounted in lib_index["libraries"]:
        if not mounted:
            continue
        try:
            names.update(
                f for f in os.listdir(os.path.join(root, set_name)) if not f.startswith(".")
            )
        except OSError:
            continue
    return names


def _decide_files(
    sess: dict,
    staging: str,
    known: dict,
    lib_index: dict,
    args,
    attention: list[str],
    already_in_library: set[str],
) -> tuple[int, int]:
    """Attach a copy decision to every file of one planned session.

    Returns:
        (gone_held, gone_reimport): counts of previously-imported files whose
        copy has vanished — aggregated to one attention line by the caller.
    """
    # Vanished-copy notes aggregate to ONE attention line per session:
    # a renamed/deleted staging folder is one event, not N file problems,
    # and per-file lines would drown the --reimport guidance in pages.
    gone_held = gone_reimport = 0
    for label, records, dest_sub in _session_groups(sess):
        for rec in records:
            base = os.path.basename(rec["relpath"])
            dest_rel = "/".join(part for part in (sess["name"], dest_sub, base) if part)
            dest_abs = os.path.join(staging, dest_rel)
            row = known.get(rec["relpath"])
            decision, note = "copy", ""
            if base in already_in_library:
                decision, note = "already", "already in the library"
            elif row and (row["size"], row["mtime_ns"]) == (rec["size"], rec["mtime_ns"]):
                filed = _filed_path(lib_index, row["session"], row["dest_relpath"])
                if os.path.exists(os.path.join(staging, row["dest_relpath"])):
                    decision = "skip"
                elif filed and os.path.exists(filed):
                    decision, note = "skip", "filed"
                elif args.reimport:
                    note = "reimport — previous copy vanished"
                    gone_reimport += 1
                else:
                    decision = "hold"
                    note = "previously imported (run %d) but the copy is gone" % row["run_id"]
                    gone_held += 1
            elif row:
                if os.path.exists(dest_abs):
                    decision, note = "hold", "changed at source AND destination occupied"
                else:
                    note = f"changed at source since run {row['run_id']}"
            elif os.path.exists(dest_abs):
                decision = "hold"
                note = "destination exists but is not in the ledger — never overwritten"
            if (
                note
                and decision not in ("skip", "already")
                and not note.startswith(("previously imported", "reimport —"))
            ):
                attention.append(f"{sess['name']}: {base} — {note}")
            sess["files"].append(
                {
                    "rec": rec,
                    "label": label,
                    "dest_rel": dest_rel,
                    "decision": decision,
                    "note": note,
                }
            )
    return gone_held, gone_reimport


def decide(cfg: dict, args, scans: dict[str, dict]) -> dict:
    """Annotate every planned session and file with its copy decision.

    Read-only. Decisions per file of a NEW session: 'copy' (fresh, or changed
    at source with a free destination, or --reimport of a missing dest),
    'skip' (verified copy already in staging or filed into the library), or
    'hold' (needs a human: destination occupied by an unledgered file, or a
    previously-imported copy vanished and --reimport wasn't given).

    Returns:
        The full plan context consumed by render_plan()/run_apply().
    """
    settings = cfg["settings"]
    staging = resolve_staging(settings)
    ledger_path = resolve_ledger(settings)
    con = intake_ledger.open_ledger(ledger_path)
    interrupted = intake_ledger.relabel_stale_runs(con)

    lib_index = build_library_index()
    vocab = load_registry_vocab()
    since = dt.date.fromisoformat(args.since) if args.since else None
    nights = {dt.date.fromisoformat(n) for n in args.night} if args.night else None
    plan = group_sessions(scans, cfg["rigs"], since=since, nights=nights)
    host_unattached(plan, lib_index["names"], library_has_flats)
    count_mismatches = intake_scan.flat_count_mismatches(plan["sessions"])
    angle_mismatches = intake_scan.flat_angle_mismatches(plan["sessions"], library_light_names)

    attention: list[str] = []
    for label in unmounted_labels(lib_index):
        attention.append(
            f"library {label} is NOT MOUNTED — its sessions are invisible to dedupe: a night "
            f"already filed there would be planned (and copied) as new"
        )
    for sid, scan in sorted(scans.items()):
        if scan.get("logs_dir_missing"):
            attention.append(f"{sid}: configured logs folder not found: {scan['logs_dir_missing']}")
    known_by_source = {sid: intake_ledger.known_files(con, sid) for sid in scans}

    gone_sessions: set[str] = set()  # already carry a missing-from-staging line
    index = 0
    while index < len(plan["sessions"]):  # calibration-only entries may be appended mid-loop
        sess = plan["sessions"][index]
        index += 1
        sess["files"] = []
        sess["status_note"] = ""
        if ignore_match(cfg["ignores"], sess):
            sess["status"] = "ignored"
            continue

        if sess.get("calibration_only"):
            # Flats for a session already filed in the library: staged under
            # the host's name, merged by preflight. A file whose name is
            # already in the host's Flat folders is 'already' (hand-filed).
            sess["status"] = "new"
            n = sum(h["count"] for h in sess["hosted_sets"])
            parts = []
            if sess["lights"]:
                parts.append(f"{len(sess['lights'])} light(s)")
            if n:
                parts.append(f"{n} flats/dark-flats")
            sess["status_note"] = (
                f"{' + '.join(parts)} → existing library session (preflight merges)"
            )
            _decide_files(
                sess,
                staging,
                known_by_source[sess["source"]],
                lib_index,
                args,
                attention,
                library_flat_basenames(sess["library_path"]),
            )
            continue

        existing = lib_index["names"].get(sess["name"])
        date_off_note = ""
        overlap_hold = ""
        if not existing:
            # Night-of vs hand-named dates can disagree by one day (a night
            # whose lights all start after midnight). Probe the same rig name
            # on the adjacent dates and compare capture signatures — counts
            # alone can't tell an off-by-one duplicate from a genuine
            # consecutive-night session of the same target.
            src_sigs = {r["sig"] for r in sess["lights"]}
            for delta in (-1, 1):
                alt_night = sess["night"] + dt.timedelta(days=delta)
                alt_name = " ".join(sess["name"].split(" ")[:-1] + [alt_night.isoformat()])
                alt_path = lib_index["names"].get(alt_name)
                if not alt_path:
                    continue
                _lib_n, lib_sigs = library_light_signature(alt_path)
                if src_sigs and src_sigs <= lib_sigs:
                    existing = alt_path
                    date_off_note = (
                        f"as {alt_name} (library dates it {alt_night}) — timestamps match"
                    )
                    break
                if src_sigs & lib_sigs:
                    overlap_hold = (
                        f"{len(src_sigs & lib_sigs)} of {len(src_sigs)} source lights already "
                        f"in {alt_name} (library dates it {alt_night}) — held, review before staging"
                    )
                    break

        if existing:
            sess["status"] = "already"
            if date_off_note:
                sess["status_note"] = f"already in library {date_off_note}"
                attention.append(f"{sess['name']}: {sess['status_note']}")
            else:
                lib_lights, lib_sigs = library_light_signature(existing)
                src_sigs = {r["sig"] for r in sess["lights"]}
                if src_sigs and src_sigs <= lib_sigs:
                    sess["status_note"] = (
                        f"already in library — timestamps match ({lib_lights} lights)"
                    )
                elif lib_lights == len(sess["lights"]):
                    sess["status_note"] = f"already in library — counts match ({lib_lights} lights)"
                else:
                    sess["status_note"] = (
                        f"already in library — count mismatch: source {len(sess['lights'])} "
                        f"lights, library {lib_lights}"
                    )
                    attention.append(f"{sess['name']}: {sess['status_note']}")
            if sess["logs"]:
                # Hand-filed before intake existed; its logs stay at the
                # import area — intake never writes into the library.
                sess["status_note"] += f" · {len(sess['logs'])} log(s) stay at source"
            # Frames that belong to an already-filed session but are not in
            # its library folder — flats hand-filed without them or shot
            # later, lights recovered after filing (a retargeted stray) —
            # split off into a merge entry under the library name; preflight
            # merges it. Lights are matched by capture time, never by name.
            present = library_flat_basenames(existing)
            missing = [
                r
                for r in sess["flats"] + sess["darkflats"]
                if os.path.basename(r["relpath"]) not in present
            ]
            _n, lib_sigs = library_light_signature(existing)
            missing_lights = [r for r in sess["lights"] if r["sig"] not in lib_sigs]
            if missing or missing_lights:
                lib_name = os.path.basename(existing)
                extra = next(
                    (
                        e
                        for e in plan["sessions"]
                        if e.get("calibration_only") and e["name"] == lib_name
                    ),
                    None,
                )
                if extra is None:
                    extra = {
                        **{k: sess[k] for k in ("source", "cam", "night", "rig", "rule")},
                        "target_token": sess["target_token"],
                        "name": lib_name,
                        "lights": [],
                        "flats": [],
                        "darkflats": [],
                        "logs": [],
                        "calibration_only": True,
                        "library_path": existing,
                        "hosted_sets": [],
                        "date_dir_mismatches": 0,
                    }
                    plan["sessions"].append(extra)
                if missing:
                    extra["hosted_sets"].append(
                        {
                            "night": sess["night"],
                            "label": "same night",
                            "count": len(missing),
                            "gap_days": 0,
                            "host_has_flats": bool(present),
                        }
                    )
                    for r in missing:
                        extra["flats" if r["kind"] == "flat" else "darkflats"].append(r)
                    sess["flats"] = [r for r in sess["flats"] if r not in missing]
                    sess["darkflats"] = [r for r in sess["darkflats"] if r not in missing]
                    sess[
                        "status_note"
                    ] += f" · {len(missing)} flats/dark-flats not filed → offered below"
                if missing_lights:
                    extra["lights"].extend(missing_lights)
                    sess["lights"] = [r for r in sess["lights"] if r not in missing_lights]
                    sess[
                        "status_note"
                    ] += f" · {len(missing_lights)} light(s) not filed → offered below"
            continue

        sess["status"] = "new"
        gone_held, gone_reimport = _decide_files(
            sess, staging, known_by_source[sess["source"]], lib_index, args, attention, set()
        )

        if overlap_hold:
            # Some (not all) of this session's lights already sit in a
            # date-off library session — never copy on ambiguity; a human
            # resolves whether it's a split night or a partial hand-filing.
            sess["status_note"] = overlap_hold
            attention.append(f"{sess['name']}: {overlap_hold}")
            for f in sess["files"]:
                if f["decision"] == "copy":
                    f["decision"] = "hold"
                    f["note"] = f["note"] or "partial overlap with a date-off library session"

        if gone_held:
            gone_sessions.add(sess["name"])
            attention.append(
                f"{sess['name']}: {gone_held} previously-imported file(s) missing from "
                f"staging — held; re-offer with --reimport"
            )
        if gone_reimport:
            attention.append(
                f"{sess['name']}: re-importing {gone_reimport} vanished file(s) (--reimport)"
            )

        # Twin guard: another session for the same DESTINATION FOLDER + night
        # (matching adjacentness) means this night is already in the library
        # under a different name — the exact-name dedupe can't see it, and
        # preflight would file it without a collision. Runs for every new
        # session, staged or not: a staged twin is one preflight --apply away
        # from a duplicated night.
        token = sess["name"].split(" ")[0].lower()
        planned_adjacent = token.endswith("_adjacent")
        base = token[: -len("_adjacent")] if planned_adjacent else token
        dest_folder = next((f for t, f in vocab["targets"].items() if t.lower() == base), None)
        twins = [
            name
            for name, is_adjacent in lib_index["by_folder_night"].get(
                (dest_folder, sess["night"].isoformat()), []
            )
            if name != sess["name"] and is_adjacent == planned_adjacent
        ]
        if twins:
            attention.append(
                f"{sess['name']}: this folder + night is already in the library as "
                f"{', '.join(twins)} — staging/filing this would duplicate that night"
            )
        elif not overlap_hold:  # a name-probe overlap is already reported above
            # Date-off twins: same destination folder on the adjacent night
            # under another name. Adjacent-night sessions of one target are
            # routine (multi-night campaigns), so warn only when capture
            # signatures actually overlap — content, not names, is the tell.
            src_sigs = {r["sig"] for r in sess["lights"]}
            for delta in (-1, 1):
                alt_night = (sess["night"] + dt.timedelta(days=delta)).isoformat()
                for name, is_adjacent in lib_index["by_folder_night"].get(
                    (dest_folder, alt_night), []
                ):
                    if name == sess["name"] or is_adjacent != planned_adjacent:
                        continue
                    _n, lib_sigs = library_light_signature(lib_index["names"][name])
                    if src_sigs & lib_sigs:
                        attention.append(
                            f"{sess['name']}: {len(src_sigs & lib_sigs)} of its lights are "
                            f"already in {name} (library dates it {alt_night}) — "
                            f"staging/filing this would duplicate that night"
                        )

    # Library darks/bias: a set with a derivable destination is staged under
    # that library-relative path (preflight files it); one without stays
    # reported, with the reason. Decisions per file follow the session rules;
    # a set already in a library is 'already', a partly-filed one merges.
    plan["cal_sets"], plan["cal_reported"] = [], []
    bins = cfg.get("dark_bins") or intake_scan.DEFAULT_DARK_BINS
    for entry in calibration_sets(plan["calibration"], cfg["rigs"], bins):
        if not entry["destination"]:
            plan["cal_reported"].append(entry)
            if entry["darkflat_mismatch"]:
                attention.append(
                    f"{entry['source']} night {entry['night']}: {entry['count']} dark(s) at "
                    f"{entry['exp']} look like dark-flats shot at the wrong exposure — the "
                    f"{entry['darkflat_mismatch']} flats have none. Held out of the dark library"
                )
            continue
        entry.update(name=entry["destination"].rstrip("/"), cal_set=True, status="new", files=[])
        entry["status_note"] = ""
        entry["rig"], _rule = intake_scan.resolve_rig(
            cfg["rigs"], entry["source"], entry["cam"], entry["night"]
        )
        present = library_cal_basenames(lib_index, entry["name"])
        gone_held, gone_reimport = _decide_files(
            entry, staging, known_by_source[entry["source"]], lib_index, args, attention, present
        )
        decisions = collections.Counter(f["decision"] for f in entry["files"])
        if decisions["already"] == len(entry["files"]):
            entry["status"] = "already"
            entry["status_note"] = f"already in library — {decisions['already']} file(s) present"
        elif present and decisions["copy"]:
            attention.append(
                f"{entry['name']}: {len(present)} file(s) of this set are already in the "
                f"library — the {decisions['copy']} new one(s) merge in (preflight)"
            )
        if gone_held:
            gone_sessions.add(entry["name"])
            attention.append(
                f"{entry['name']}: {gone_held} previously-imported file(s) missing from "
                f"staging — held; re-offer with --reimport"
            )
        if gone_reimport:
            attention.append(
                f"{entry['name']}: re-importing {gone_reimport} vanished file(s) (--reimport)"
            )
        margin = entry["temp_margin"]
        if decisions["copy"] and margin is not None and margin < bins["edge_warn_c"]:
            attention.append(
                f"{entry['name']}: this set's mean temperature ({entry['temp']}C) is only "
                f"{margin:g}°C from the edge of its temperature bin — confirm the bin before --apply"
            )
        plan["cal_sets"].append(entry)

    # Hosted-flat flags, only for sets that will actually be copied: a set
    # already in the host's Flat folders (every file 'already') needs no look.
    for sess in plan["sessions"]:
        if not any(f["decision"] == "copy" for f in sess.get("files", [])):
            continue
        for h in sess.get("hosted_sets", []):
            if h["gap_days"] > intake_scan.ATTENTION_GAP_DAYS:
                attention.append(
                    f"{sess['name']}: hosts {h['count']} flats/dark-flats shot {h['night']}, "
                    f"{h['gap_days']} days after this session — check they belong here"
                )
            if h["host_has_flats"] and h["gap_days"] == 0:
                attention.append(
                    f"{sess['name']}: the rest of its {h['night']} flat set merges into the "
                    f"Flat folder already there"
                )
            elif h["host_has_flats"]:
                attention.append(
                    f"{sess['name']}: already has flats; the {h['night']} set is filed beside "
                    f"them as a second Flat folder"
                )

    # Flat vs dark-flat counts: a note, never a block, and only for a set this
    # run copies (a night filed long ago is past fixing).
    copying = {
        id(f.get("rec"))
        for sess in plan["sessions"]
        for f in sess.get("files", [])
        if f["decision"] == "copy"
    }
    for m in count_mismatches:
        if not any(id(r) in copying for r in m["records"]):
            continue
        darkflats = f"{m['darkflats']} dark-flats" if m["darkflats"] else "no dark-flats"
        attention.append(
            f"{m['session']}: the {m['night']} flat set has {m['flats']} flats and {darkflats} "
            f"— counts differ (a note, not an error; shoot the rest while the rig is unchanged "
            f"if you want them to match)"
        )

    # Dark-flats shot on a later night than the flats they joined: say so, the
    # match is by camera and exposure only.
    for m in intake_scan.late_dark_flat_sets(plan["sessions"]):
        if not any(id(r) in copying for r in m["records"]):
            continue
        attention.append(
            f"{m['session']}: {m['count']} dark-flat(s) shot on {m['shot_night']} joined the "
            f"{m['night']} flat set — the most recent flats of that camera, at the same exposure"
        )

    # Flat rotator angles: also a note, under the same "this run copies it" rule.
    for m in angle_mismatches:
        if not any(id(r) in copying for r in m["records"]):
            continue
        lights = ", ".join(f"{a:g}°" for a in m["light_angles"])
        if m["empty"]:
            attention.append(
                f"{m['session']}: {m['empty']} of the {m['night']} flats carry no rotator angle "
                f"(lights: {lights}) — cannot confirm they match (a note; was the rotator "
                f"connected when the flats ran?)"
            )
        if m["uncovered"]:
            missing = ", ".join(f"{a:g}°" for a in m["uncovered"])
            attention.append(
                f"{m['session']}: lights at {missing} on {m['night']} have no flats at that "
                f"angle (the flat set covers only part of the night's rotations) — a note"
            )
        for angle, count in sorted(m["off"].items()):
            attention.append(
                f"{m['session']}: {count} of the {m['night']} flats are at {angle:g}° but no "
                f"light they calibrate is (lights: {lights}) — a note, not an error"
            )

    # Reconciliation: every ledger row's copy must still exist somewhere.
    missing_by_session: dict[str, int] = {}
    for row in intake_ledger.all_copied_rows(con):
        if os.path.exists(os.path.join(staging, row["dest_relpath"])):
            continue
        filed = _filed_path(lib_index, row["session"], row["dest_relpath"])
        if filed and os.path.exists(filed):
            continue
        missing_by_session[row["session"]] = missing_by_session.get(row["session"], 0) + 1
    for session_name, n in sorted(missing_by_session.items()):
        if session_name in gone_sessions:
            continue  # the plan already reports this session's missing copies
        attention.append(
            f"ledger: {n} file(s) imported into {session_name!r} are in neither staging nor "
            f"the library — deleted by hand? re-offer with --reimport"
        )

    return {
        "staging": staging,
        "ledger_path": ledger_path,
        "con": con,
        "interrupted": interrupted,
        "lib_index": lib_index,
        "vocab": vocab,
        "plan": plan,
        "attention": attention,
        "unconfigured": unconfigured_root_folders(cfg),
    }


# ==========================================================================
# Plan rendering
# ==========================================================================
def non_science_lines(scans: dict[str, dict]) -> list[tuple[str, int]]:
    """Snapshots/previews per (source, folder) — files intake deliberately never copies.

    Returns:
        [("<source>  <folder>/", count)] sorted by source then folder; empty
        when no source holds any.
    """
    counts: collections.Counter = collections.Counter()
    for sid in sorted(scans):
        for rec in scans[sid].get("non_science", []):
            counts[(sid, os.path.dirname(rec["relpath"]) or ".")] += 1
    return [(f"{sid}  {folder}/", n) for (sid, folder), n in sorted(counts.items())]


def render_plan(cfg: dict, args, scans: dict[str, dict], ctx: dict) -> int:
    """Print the full intake plan; return nonzero when the equation breaks."""
    settings = cfg["settings"]
    staging, plan = ctx["staging"], ctx["plan"]
    staged_names = set()
    if staging and os.path.isdir(staging):
        staged_names = {d for d in os.listdir(staging) if not d.startswith(".")}

    print("Intake plan")
    print(f"Config  : {args.config}")
    state = (
        "" if staging and os.path.isdir(staging) else "  (does not exist yet — created on --apply)"
    )
    print(f"Staging : {staging}{state}")
    n_known = sum(1 for _ in intake_ledger.all_copied_rows(ctx["con"]))
    print(f"Ledger  : {ctx['ledger_path']}  ({n_known:,} copies recorded)")
    if ctx["interrupted"]:
        print(
            f"          {ctx['interrupted']} interrupted run(s) relabeled — their files re-offer below"
        )
    for label, _path, mounted in ctx["lib_index"]["libraries"]:
        note = "mounted" if mounted else "NOT MOUNTED — its sessions are invisible to dedupe"
        print(f"Dedupe  : library {label} — {note}")

    n_copy = n_skip = n_hold = n_already = n_ignored = 0
    log_copy = 0
    total_bytes = 0
    new_sessions = 0
    missing_targets: dict[str, int] = {}  # target id → planned sessions blocked by it

    for sid in sorted(scans):
        sessions = [s for s in plan["sessions"] if s["source"] == sid]
        source = next(s for s in cfg["sources"] if s["id"] == sid)
        print(f"\n[{sid}] {source['label']} — {len(sessions)} session(s) in scope")

        for sess in sessions:
            n_frames = sum(len(sess[k]) for k in ("lights", "flats", "darkflats"))
            if sess["status"] == "already":
                n_already += n_frames
                print(f"  {sess['name']:<52} {sess['status_note']}")
                continue
            if sess["status"] == "ignored":
                n_ignored += n_frames
                print(f"  {sess['name']:<52} ignored (config)")
                continue

            counts = {"copy": 0, "skip": 0, "hold": 0, "already": 0}
            for f in sess["files"]:
                counts[f["decision"]] += 1
                is_science = f["label"] != "logs"
                if f["decision"] == "copy":
                    total_bytes += f["rec"]["size"]
                    if is_science:
                        n_copy += 1
                    else:
                        log_copy += 1
                elif is_science:
                    n_skip += f["decision"] == "skip"
                    n_hold += f["decision"] == "hold"
                    n_already += f["decision"] == "already"
            if counts["copy"] == 0:
                if counts["hold"]:
                    status = sess["status_note"] or "held — see attention"
                elif counts["already"] and not counts["skip"]:
                    status = "flats already in the library session — nothing to copy"
                else:
                    status = "nothing to copy — all files already imported"
                print(f"  {sess['name']:<52} {status}")
                continue

            new_sessions += 1
            if sess.get("calibration_only"):
                print(
                    f"\n  {sess['name']}    frames for an EXISTING library session (preflight merges)"
                )
            else:
                print(f"\n  {sess['name']}    new session folder")
            print(
                f"      rig        {sess['cam']} on {sid} → "
                f"{sess['rig']['scope']} + {sess['rig']['sensor']} ({sess['rule']})"
            )
            for h in sess.get("hosted_sets", []):
                extra = "; host already has flats" if h["host_has_flats"] else ""
                print(
                    f"      hosts      {h['count']} flats/dark-flats shot {h['night']} "
                    f"({h['label']}{extra})"
                )
            by_group: dict[tuple[str, str], list[dict]] = {}
            for f in sess["files"]:
                if f["decision"] != "copy":
                    continue
                src_dir = os.path.dirname(f["rec"]["relpath"]) or "."
                dest_dir = os.path.dirname(f["dest_rel"]).split("/", 1)[1]
                by_group.setdefault((f["label"], f"{src_dir}/ → {dest_dir}/"), []).append(f)
            for (label, arrow), fs in sorted(by_group.items(), key=lambda kv: kv[0]):
                size = sum(f["rec"]["size"] for f in fs)
                print(f"      {label:<10} {arrow}   {len(fs):,} file(s)  {_gb(size)}")
            if counts["skip"]:
                print(f"      skipped    {counts['skip']:,} file(s) already imported (ledger)")
            if counts["hold"]:
                print(
                    f"      held       {counts['hold']:,} file(s) need a decision — see attention"
                )
            if counts["already"]:
                print(f"      already    {counts['already']:,} file(s) in the library session")
            if sess.get("calibration_only"):
                print("      preflight  merges the staged folder(s) into the library session")
                continue
            stamps = f"{sess['name']} notes.toml"
            if settings["pxiproject_template"]:
                stamps += f" · {sess['name']}.pxiproject (from template)"
            else:
                stamps += " · no pxiproject template configured — project not stamped"
            print(f"      stamps     {stamps}")
            if sess["date_dir_mismatches"]:
                print(
                    f"      warning    {sess['date_dir_mismatches']} frame(s) sit in a NINA "
                    f"date folder that differs from the computed civil night"
                )
            light_dir = (
                os.path.join(source["path"], os.path.dirname(sess["lights"][0]["relpath"]))
                if sess["lights"]
                else None
            )
            verdict, reasons = projected_preflight(sess, ctx["vocab"], staged_names, light_dir)
            base = sess["name"].split(" ")[0]
            base = base[: -len("_adjacent")] if base.lower().endswith("_adjacent") else base
            if base not in ctx["vocab"]["targets"]:
                missing_targets[base] = missing_targets.get(base, 0) + 1
            print(
                f"      preflight (projected) {verdict}" + (f" — {reasons[0]}" if reasons else "")
            )
            for extra in reasons[1:]:
                print(f"          {extra}")

    new_sets = 0
    if plan["cal_sets"]:
        print(
            f"\ncalibration sets — library darks/bias, staged under {LIBRARY_CAL_ROOT}/ "
            "(preflight files them into the library)"
        )
        for c in plan["cal_sets"]:
            counts = collections.Counter(f["decision"] for f in c["files"])
            for f in c["files"]:
                if f["decision"] == "copy":
                    total_bytes += f["rec"]["size"]
                    n_copy += 1
                else:
                    n_skip += f["decision"] == "skip"
                    n_hold += f["decision"] == "hold"
                    n_already += f["decision"] == "already"
            print(
                f"  {c['source']:<8} {c['kind']:<5} {c['exp']:<8} gain{c['gain']} "
                f"{c['temp']}C  night {c['night']}  {c['count']:,} file(s)  {_gb(c['bytes'])}"
            )
            if c["status"] == "already":
                print(f"           {c['status_note']}")
                continue
            if counts["copy"]:
                new_sets += 1
            parts = [f"copy {counts['copy']:,}"]
            if counts["skip"]:
                parts.append(f"already imported {counts['skip']:,}")
            if counts["already"]:
                parts.append(f"in library {counts['already']:,}")
            if counts["hold"]:
                parts.append(f"held {counts['hold']:,}")
            print(f"           → {c['destination']}   {' · '.join(parts)}")
            if c["rig"]["sensor"] not in ctx["vocab"]["sensors"]:
                print(
                    f"           preflight (projected) warning — {c['rig']['sensor']!r} not in "
                    f"registry sensor_values/"
                )
    if plan["cal_reported"]:
        print("\ncalibration — reported only, no library destination; leave or ignore")
        for c in plan["cal_reported"]:
            print(
                f"  {c['source']:<8} {c['kind']:<5} {c['exp']:<8} gain{c['gain']} "
                f"{c['temp']}C  night {c['night']}  {c['count']:,} file(s)  {_gb(c['bytes'])}"
            )
            print(f"           → {c['reason']}")

    if plan["quarantine"]:
        print("\nquarantine — nothing copied; fix at the source or ignore")
        by_key = _grouped_counter(
            plan["quarantine"],
            lambda r: (
                f"{r.get('source', '?')}  {os.path.dirname(r['relpath']) or '.'}/ — "
                f"{r.get('reason', '?')}"
            ),
        )
        for line, n in by_key:
            print(f"  {line}  ({n:,} file(s))")

    ns_lines = non_science_lines(scans)
    if ns_lines:
        total = sum(n for _l, n in ns_lines)
        print(
            f"\nnon-science left at source — {total:,} snapshot/preview file(s) intake never "
            f"copies; park any keeper in the Test Snapshot Library, the rest go when you clear "
            f"the import area"
        )
        for line, n in ns_lines:
            print(f"  {line}  ({n:,} file(s))")

    if plan["unmapped"]:
        print("\nunmapped cameras — no [[rig]] entry covers these; add one to intake.toml")
        for grp in plan["unmapped"]:
            print(
                f"  {grp['source']}: camera {grp['cam']!r} on {grp['night']} — "
                f"{len(grp['records']):,} file(s)"
            )

    if plan["unattached"]:
        print("\nunattached — no session to host these")
        by_key = _grouped_counter(
            plan["unattached"], lambda r: f"{r.get('source', '?')}: {r.get('reason', '?')}"
        )
        for line, n in by_key:
            print(f"  {line}  ({n:,} item(s))")

    if ctx["attention"]:
        print("\nattention")
        for line in ctx["attention"]:
            print(f"  {line}")

    if ctx["unconfigured"]:
        print_unconfigured(settings["import_root"], ctx["unconfigured"])

    if missing_targets:
        print("\nbefore --apply: these targets need a registry folder (preflight would FAIL them)")
        for target_id, n in sorted(missing_targets.items()):
            similar = similar_registry_targets(target_id, ctx["vocab"]["targets"])
            if similar:
                names = " or ".join(repr(t) for t in similar)
                print(
                    f"  {target_id}  ({n} session(s)) — the registry has {names}: if that is the "
                    f"target, retarget the lights (command under each session above); otherwise "
                    f"{registry_folder_hint(target_id)}"
                )
            else:
                print(f"  {target_id}  ({n} session(s)) — {registry_folder_hint(target_id)}")

    n_cal = sum(c["count"] for c in plan["cal_reported"])
    n_quar = len(plan["quarantine"])
    n_unmapped = sum(len(g["records"]) for g in plan["unmapped"])
    n_unatt = sum(1 for r in plan["unattached"] if "kind" in r)
    remainder = plan["selected"] - (
        n_copy + n_skip + n_hold + n_already + n_ignored + n_cal + n_quar + n_unmapped + n_unatt
    )
    print(
        f"\ntotals: {new_sessions} session folder(s) to create/fill, {new_sets} calibration "
        f"set(s) to stage, {n_copy:,} frame(s) + {log_copy} log(s), {_gb(total_bytes)} to copy"
    )
    print(
        f"plan equation: {plan['selected']:,} science in scope = {n_copy:,} to copy + "
        f"{n_skip:,} already copied (ledger) + {n_already:,} already in library + "
        f"{n_ignored:,} ignored + {n_cal:,} calibration + {n_quar:,} quarantine + "
        f"{n_unmapped:,} unmapped + {n_unatt:,} unattached + {n_hold:,} held"
        f" · remainder {remainder}"
        + (f" · {plan['filtered_out']:,} outside the night filter" if plan["filtered_out"] else "")
    )
    if remainder:
        print("ERROR plan equation remainder is not zero — grouping bug, do not trust this plan")
        return 1
    if ctx["unconfigured"]:
        print("ERROR unconfigured folders under the import root (see above) — --apply is blocked")
        return 1
    unmounted = unmounted_labels(ctx["lib_index"])
    if args.apply and unmounted and not getattr(args, "unmounted_ok", False):
        print(
            f"ERROR library {', '.join(unmounted)} not mounted — dedupe is blind to its sessions; "
            f"mount it, or add --unmounted-ok to copy anyway (on record in the action log)"
        )
        return 1
    return 0


# ==========================================================================
# Audit — is everything still where the ledger says, byte-for-byte?
# ==========================================================================
def _hash_file(path: str, hash_name: str) -> str:
    h = hashlib.new(hash_name)
    with open(path, "rb") as fin:
        while chunk := fin.read(COPY_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def run_audit(cfg: dict, args) -> None:
    """Verify every ledger row against reality.

    Default: each copied file exists at its staged or filed location with a
    matching size (fast — safe to run habitually). --deep additionally
    re-hashes each file against the stored digest (rereads everything ever
    imported; for occasional full assurance).
    """
    settings = cfg["settings"]
    staging = resolve_staging(settings)
    con = intake_ledger.open_ledger(resolve_ledger(settings))
    lib_index = build_library_index()
    rows = intake_ledger.all_copied_rows(con)

    print(f"Intake audit{' (deep — re-hashing)' if args.deep else ''}")
    print(f"Ledger  : {resolve_ledger(settings)} — {len(rows):,} copied file(s) to verify")
    for label, _path, mounted in lib_index["libraries"]:
        if not mounted:
            print(f"warning : library {label} NOT MOUNTED — its filed sessions can't be verified")

    n_ok = 0
    failures: list[str] = []
    missing_by_session: dict[str, int] = {}
    for row in rows:
        staged = os.path.join(staging, row["dest_relpath"])
        filed = _filed_path(lib_index, row["session"], row["dest_relpath"])
        path = (
            staged
            if os.path.exists(staged)
            else (filed if filed and os.path.exists(filed) else None)
        )
        if path is None:
            missing_by_session[row["session"]] = missing_by_session.get(row["session"], 0) + 1
            continue
        size = os.path.getsize(path)
        if size != row["size"]:
            failures.append(
                f"size mismatch: {path} — ledger {row['size']:,} bytes, on disk {size:,}"
            )
            continue
        if args.deep and _hash_file(path, settings["hash"]) != row["sha"]:
            failures.append(f"hash mismatch: {path} — content differs from the verified copy")
            continue
        n_ok += 1

    for session, n in sorted(missing_by_session.items()):
        failures.append(f"missing: {n} file(s) of {session!r} in neither staging nor the library")
    print(f"\n{n_ok:,} of {len(rows):,} verified ok")
    for line in failures:
        print(f"  FAIL  {line}")
    if failures:
        print(f"\naudit FAILED — {len(failures)} problem(s) above")
        sys.exit(1)
    print("audit ok — every ledgered copy is present" + (" and hash-verified" if args.deep else ""))
    sys.exit(0)


# ==========================================================================
# Apply
# ==========================================================================
def _clean_stale_parts(staging: str) -> int:
    """Delete leftover *.part files under staging (incomplete by construction)."""
    n = 0
    for root, _dirs, files in os.walk(staging):
        for f in files:
            if f.endswith(".part"):
                os.remove(os.path.join(root, f))
                n += 1
    return n


def stamp_session(staging: str, session_name: str, settings: dict) -> list[str]:
    """Stamp the session skeleton into a new staged session.

    Reproduces everything PostHaste stamps into a hand-created session: the
    notes.toml + .pxiproject templates plus the four empty working folders
    ('{name} Results', 'PI Magic', 'PI Process', 'Rejected'). Every stamp is
    skip-if-present (idempotent resume) and the pxiproject is copied opaquely
    — its internals are the user's to maintain, never edited.

    Returns:
        Action-log lines for what was actually stamped.
    """
    lines: list[str] = []
    sdir = os.path.join(staging, session_name)

    for folder in (f"{session_name} Results", "PI Magic", "PI Process", "Rejected"):
        fdir = os.path.join(sdir, folder)
        if not os.path.isdir(fdir):
            os.makedirs(fdir)
            lines.append(f"stamp '{fdir}{os.sep}'")

    notes_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "notes.toml")
    notes_dest = os.path.join(sdir, f"{session_name} notes.toml")
    if os.path.exists(notes_src) and not os.path.exists(notes_dest):
        shutil.copyfile(notes_src, notes_dest)
        lines.append(f"stamp '{notes_dest}'")

    template = settings["pxiproject_template"]
    if template and os.path.isdir(template):
        proj_dest = os.path.join(sdir, f"{session_name}.pxiproject")
        if not os.path.exists(proj_dest):
            shutil.copytree(template, proj_dest + ".part")
            os.rename(proj_dest + ".part", proj_dest)
            lines.append(f"stamp '{proj_dest}' (from template)")
    elif template:
        print(f"      note      pxiproject template not found: {template} — skipped")
    return lines


def _real_preflight_verdict(staging: str, session_name: str, vocab: dict) -> str:
    """Run preflight's actual check_session on a just-created staged folder."""
    from preflight import check_session, library_target_map

    libs = astro_config.load_libraries()
    working = next(
        (lib for lib in libs if lib["role"] == "working" and os.path.isdir(lib["path"])), None
    )
    if not working:
        return "preflight: no mounted working library — run preflight.py once one is mounted"
    targets = library_target_map(working["path"])
    errors, warnings, _infos, _dest = check_session(
        os.path.join(staging, session_name),
        session_name,
        targets,
        vocab["targets"],
        vocab["scopes"],
        vocab["sensors"],
        vocab["combos"],
        working["path"],
    )
    verdict = "FAIL" if errors else ("WARN" if warnings else "OK")
    detail = "; ".join(errors + warnings) or "clean"
    return f"preflight (real) {verdict} — {detail}"


def run_apply(cfg: dict, args, scans: dict[str, dict], ctx: dict) -> int:
    """Execute the plan's copy decisions. Returns the process exit code."""
    staging, con = ctx["staging"], ctx["con"]
    to_do = [
        s
        for s in ctx["plan"]["sessions"] + ctx["plan"]["cal_sets"]
        if s["status"] == "new" and any(f["decision"] == "copy" for f in s["files"])
    ]
    if not to_do:
        print("\napply: nothing to copy — every planned file is already imported.")
        return 0

    os.makedirs(staging, exist_ok=True)
    stale = _clean_stale_parts(staging)
    if stale:
        print(f"\napply: removed {stale} stale .part file(s) from an interrupted run")

    run_id = intake_ledger.begin_run(con, " ".join(sys.argv[1:]))
    print(f"\napply: ledger run {run_id}")
    log_lines: list[str] = []
    unmounted = unmounted_labels(ctx["lib_index"])
    if unmounted:
        note = f"--unmounted-ok: copied with library {', '.join(unmounted)} NOT MOUNTED"
        print(f"apply: {note}")
        log_lines.append(f"note {note}")
    n_files = n_bytes = n_failed = 0

    for sess in to_do:
        sdir = os.path.join(staging, sess["name"])
        source = next(s for s in cfg["sources"] if s["id"] == sess["source"])
        if not os.path.isdir(sdir):
            os.makedirs(sdir)
            intake_ledger.record_dir(con, run_id, sess["name"])
            log_lines.append(f"mkdir '{sdir}'")
        print(f"\n  {sess['name']}")

        copied_here = 0
        for f in sess["files"]:
            if f["decision"] != "copy":
                continue
            src = os.path.join(source["path"], f["rec"]["relpath"])
            dest = os.path.join(staging, f["dest_rel"])
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):  # decided free at plan time; never overwrite
                print(f"      HELD   {f['dest_rel']} — destination appeared since planning")
                n_failed += 1
                continue
            status, sha = copy_verified(src, dest, cfg["settings"]["hash"])
            if status != "ok":
                print(f"      {status.upper()}  {f['rec']['relpath']} — not copied, stays new")
                n_failed += 1
                continue
            intake_ledger.record_copy(
                con, run_id, sess["source"], f["rec"], sess["name"], f["dest_rel"], sha
            )
            copied_here += 1
            n_files += 1
            n_bytes += f["rec"]["size"]

        size = sum(f["rec"]["size"] for f in sess["files"] if f["decision"] == "copy")
        print(f"      copied     {copied_here:,} file(s)  {_gb(size)}  (hash-verified)")
        log_lines.append(
            f"copy {copied_here} file(s) ({_gb(size)}) '{source['path']}' → '{sdir}' "
            f"(ledger run {run_id})"
        )
        if sess.get("calibration_only"):
            print("      staged for merge — preflight --apply moves the frames in")
            continue
        if sess.get("cal_set"):
            print(
                f"      staged — preflight --apply files it into the library's {LIBRARY_CAL_ROOT}"
            )
            continue
        log_lines.extend(stamp_session(staging, sess["name"], cfg["settings"]))
        print(f"      {_real_preflight_verdict(staging, sess['name'], ctx['vocab'])}")

    intake_ledger.finish_run(con, run_id, n_files, n_bytes)
    astro_config.log_actions("intake", log_lines)
    print(
        f"\napply complete: {n_files:,} file(s), {_gb(n_bytes)}, run {run_id} recorded in the "
        f"ledger" + (f" — {n_failed} file(s) NOT copied (see above)" if n_failed else "")
    )
    print("next: python3 preflight.py  (validate + file), then refresh.py")
    return 1 if n_failed else 0


def run_plan(cfg: dict, args) -> None:
    """Scan the selected sources, print the plan, optionally apply it."""
    sources = [s for s in cfg["sources"] if not args.source or s["id"] in args.source]
    if not sources:
        raise SystemExit(f"no source matches {args.source}")
    require_import_root(cfg["settings"])
    scans: dict[str, dict] = {}
    for source in sources:
        if not os.path.isdir(source["path"]):
            print(f"[{source['id']}] {source['label']} — NOT MOUNTED, skipped")
            continue
        scans[source["id"]] = intake_scan.scan_source(source, cfg["settings"])
    if not scans:
        raise SystemExit("no mounted sources — nothing to plan")

    ctx = decide(cfg, args, scans)
    problems = render_plan(cfg, args, scans, ctx)
    if problems:
        sys.exit(1)  # a broken plan equation must never proceed to copies
    if not args.apply:
        print("\nplan only — nothing was copied. Add --apply to execute this plan.")
        sys.exit(0)
    sys.exit(run_apply(cfg, args, scans, ctx))


# ==========================================================================
# main
# ==========================================================================
def main() -> None:
    """Parse arguments and dispatch."""
    ap = argparse.ArgumentParser(
        description="Plan-first importer: CCC device dumps → staged session folders."
    )
    ap.add_argument(
        "--config",
        default=astro_config.org_path("intake.toml"),
        help="intake config file (default: _organization/intake.toml)",
    )
    ap.add_argument(
        "--show-config",
        action="store_true",
        help="print the resolved configuration and exit",
    )
    ap.add_argument(
        "--census",
        action="store_true",
        help="classification census of every source file (read-only, no grouping)",
    )
    ap.add_argument(
        "--source",
        action="append",
        default=[],
        help="limit to this source id (repeatable; default: all)",
    )
    ap.add_argument(
        "--verbose",
        action="store_true",
        help="per-file quarantine listing",
    )
    ap.add_argument(
        "--since",
        help="limit to civil nights on/after this date (YYYY-MM-DD)",
    )
    ap.add_argument(
        "--night",
        action="append",
        default=[],
        help="limit to this civil night (YYYY-MM-DD, repeatable)",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help="execute the plan: copy + verify + ledger + stamp (default: plan only)",
    )
    ap.add_argument(
        "--reimport",
        action="store_true",
        help="re-offer ledgered files whose staged/filed copy has vanished",
    )
    ap.add_argument(
        "--unmounted-ok",
        action="store_true",
        help="with --apply: copy although a configured library is not mounted "
        "(its sessions are invisible to dedupe — a night filed there would be copied again)",
    )
    ap.add_argument(
        "--audit",
        action="store_true",
        help="verify every ledgered copy exists with matching size (see --deep)",
    )
    ap.add_argument(
        "--deep",
        action="store_true",
        help="with --audit: also re-hash every copy against its stored digest",
    )
    args = ap.parse_args()

    cfg = load_intake_config(args.config)
    cfg["dark_bins"] = intake_scan.load_dark_bins()
    if args.show_config:
        show_config(cfg, args.config)
        return
    if args.census:
        run_census(cfg, args)
        return
    if args.audit:
        run_audit(cfg, args)
        return
    run_plan(cfg, args)


if __name__ == "__main__":
    main()
