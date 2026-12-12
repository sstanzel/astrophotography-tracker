"""intake_scan.py — read-only discovery + classification of device dump trees.

Walks each [[source]] root from intake.toml and gives every file exactly one
disposition (the census invariant intake.py prints and enforces):

    science     — filename parsed by a fits_parser grammar
    logs        — capture-software logs (ASIAir Autorun + PHD2 guide logs)
    non-science — deliberate snapshots/previews (fits_parser.is_non_science)
    ignored     — files that are neither frames nor logs (jpg, json, txt, …)
    junk        — macOS/CCC noise (.DS_Store, ._*, CCC markers, *.part)
    quarantine  — FITS-extension files matching NO grammar: reported, never
                  copied, never guessed

Directories in a layout profile's prune set (_CCC SafetyNet, Preview, …) are
not entered at all; the census names them so nothing is silently invisible.

Nothing here writes anything, ever.
"""

import datetime as dt
import os
import re
import sys
import tomllib
import zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
from fits_parser import frame_kind, is_non_science, safe  # noqa: E402
from scan import RAW_IMAGE_EXT  # noqa: E402  (single source for raw formats)

WILDCARD_CAMERA = "*"

FITS_EXTS = (".fit", ".fits", ".xisf")

JUNK_BASENAMES = {".DS_Store"}
JUNK_PREFIXES = ("._", ".com.bombich.ccc")
JUNK_SUFFIXES = (".part",)

# Frames captured before local noon belong to the previous evening's civil
# night — the same convention as the session folder date and the
# next-morning-flats rule (see preflight.MAX_FRAME_DATE_SKEW_DAYS).
CIVIL_NOON_HOUR = 12

# Per-layout walk profiles. prune_dirs are never entered (CCC's SafetyNet
# archive, ASIAir preview/video buckets, NINA's non-capture folders);
# log_dirs route their .txt files to the log collector instead of "ignored".
LAYOUT_PROFILES = {
    "asiair": {
        "prune_dirs": {"_CCC SafetyNet", "Preview", "Live", "Video"},
        "log_dirs": {"log"},
    },
    "nina": {
        "prune_dirs": {
            "_CCC SafetyNet",
            "Targets",
            "profile-backup",
            "advanced_sequencer",
            "Templates",
            "horizon",
        },
        "log_dirs": set(),
    },
    # Bare camera-card dumps (Canon R5 CR3s and kin): no capture software, no
    # metadata in the filenames — night comes from mtime, semantics from the
    # dump folder's name (see _classify_dslr).
    "dslr": {
        "prune_dirs": {"_CCC SafetyNet"},
        "log_dirs": set(),
    },
}

# A dslr dump folder whose name carries one of these tokens holds calibration
# frames (reported, never staged); any other name is read as a target name.
DSLR_CAL_TOKENS = ("calibration", "dark", "bias", "flat")

# ASIAir writes a Chinese duplicate of every Autorun log.
CHN_LOG_SUFFIX = "_CHN.txt"
LOG_NAME_PREFIXES = ("Autorun_Log", "Plan_Log", "PHD2_GuideLog")

GRAMMAR_NAMES = {
    fits_parser.NINA_V2: "nina v2",
    fits_parser.NINA_LEGACY: "nina legacy",
    fits_parser.ASIAIR_SCI_ROTFIRST: "asiair science (rot-first)",
    fits_parser.ASIAIR_CAL_ROTFIRST: "asiair calibration (rot-first)",
    fits_parser.ASIAIR_SCI: "asiair science",
    fits_parser.ASIAIR_CAL: "asiair calibration",
    fits_parser.ASIAIR_DSLR_SCI: "asiair dslr science",
    fits_parser.ASIAIR_DSLR_CAL: "asiair dslr calibration",
}


def frame_timestamp(m) -> dt.datetime | None:
    """Capture timestamp from a parsed frame match (device-local time).

    Both stamp families write the capture device's local wall clock: ASIAir
    'dt' tokens (verified against library evening sessions — a 22:36 stamp on
    the session's own date) and NINA 'date'+'time' tokens (the capture PC's
    clock). No timezone conversion is ever needed for filename stamps; the
    [intake] timezone matters only for mtime-dated card dumps.

    Args:
        m: regex match from fits_parser.parse().

    Returns:
        Naive datetime, or None when the digits are not a real calendar time.
    """
    stamp = safe(m, "dt")
    try:
        if stamp:
            return dt.datetime.strptime(stamp, "%Y%m%d-%H%M%S")
        date, time = safe(m, "date"), safe(m, "time")
        if date and time:
            return dt.datetime.strptime(f"{date} {time}", "%Y-%m-%d %H-%M-%S")
    except ValueError:
        return None
    return None


def load_timezone(name: str) -> dt.tzinfo:
    """The configured capture timezone ([intake] timezone).

    Only mtime-dated files (dslr card dumps) need it: an mtime is an absolute
    epoch instant, and turning it into a civil-night date requires the wall
    clock of wherever the shutter fired. Filename stamps are already local.

    Args:
        name: IANA zone name, e.g. "America/Denver".

    Raises:
        SystemExit: on an unknown zone name (config error, fail loud).
    """
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise SystemExit(f"[intake] timezone {name!r} is not a known IANA timezone")


def civil_night(ts: dt.datetime) -> dt.date:
    """The civil night a local timestamp belongs to (local-noon cutoff)."""
    if ts.hour < CIVIL_NOON_HOUR:
        return ts.date() - dt.timedelta(days=1)
    return ts.date()


def _is_junk(name: str) -> bool:
    return name in JUNK_BASENAMES or name.startswith(JUNK_PREFIXES) or name.endswith(JUNK_SUFFIXES)


def _classify_log(name: str, copy_chn_logs: bool) -> str:
    """Disposition for a file inside a log dir: 'logs', 'junk' (CHN dupe) or
    'ignored' (unrecognized)."""
    if name.endswith(CHN_LOG_SUFFIX):
        return "logs" if copy_chn_logs else "junk"
    if name.startswith(LOG_NAME_PREFIXES) and name.endswith(".txt"):
        return "logs"
    return "ignored"


def scan_source(source: dict, settings: dict) -> dict:
    """Walk one device root and classify every file. Read-only.

    Args:
        source: a [[source]] dict (id/label/path/layout).
        settings: the [intake] settings dict (copy_chn_logs matters here).

    Returns:
        Dict with per-disposition record lists ('science', 'logs',
        'non_science', 'ignored', 'junk', 'quarantine'), plus 'scanned'
        (total file count), 'bytes' (total size of scanned files) and
        'pruned_dirs' (names of directories never entered). Science records
        carry kind/grammar/cam/target/ts/night/exp/unit for grouping;
        every record carries relpath/size/mtime_ns.
    """
    root = source["path"]
    layout = source["layout"]
    profile = LAYOUT_PROFILES[layout]
    copy_chn = settings.get("copy_chn_logs", False)
    tz = load_timezone(settings.get("timezone") or astro_config.DEFAULT_TIMEZONE)

    out: dict = {
        "science": [],
        "logs": [],
        "non_science": [],
        "ignored": [],
        "junk": [],
        "quarantine": [],
        "scanned": 0,
        "bytes": 0,
        "pruned_dirs": [],
    }

    for dirpath, dirnames, filenames in os.walk(root):
        pruned = sorted(d for d in dirnames if d in profile["prune_dirs"])
        if pruned:
            rel = os.path.relpath(dirpath, root)
            prefix = "" if rel == "." else rel + "/"
            out["pruned_dirs"].extend(prefix + d for d in pruned)
            dirnames[:] = [d for d in dirnames if d not in profile["prune_dirs"]]

        in_log_dir = os.path.basename(dirpath) in profile["log_dirs"]
        for name in sorted(filenames):
            fpath = os.path.join(dirpath, name)
            try:
                st = os.stat(fpath)
            except OSError:
                continue  # vanished mid-walk (never expected on a snapshot)
            rec = {
                "relpath": os.path.relpath(fpath, root),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
            }
            out["scanned"] += 1
            out["bytes"] += st.st_size
            if layout == "dslr":
                dump = rec["relpath"].split(os.sep, 1)
                dump_label = dump[0] if len(dump) == 2 else os.path.basename(root)
                cls = _classify_dslr(name, rec, dump_label, tz)
            else:
                cls = _classify(name, in_log_dir, copy_chn, rec)
            out[cls].append(rec)

    # Optional [[source]] logs = "<dir>" — an extra folder walked entirely as
    # a log directory, for setups whose guiding logs live outside the source
    # root (PHD2 on a NINA PC). Records keep relpaths anchored to the source
    # root (they may start with "../"), so copy/ledger paths work unchanged.
    logs_dir = source.get("logs") or ""
    if logs_dir and not os.path.isdir(logs_dir):
        out["logs_dir_missing"] = logs_dir
    elif logs_dir:
        for dirpath, _dirnames, filenames in os.walk(logs_dir):
            for name in sorted(filenames):
                fpath = os.path.join(dirpath, name)
                try:
                    st = os.stat(fpath)
                except OSError:
                    continue
                rec = {
                    "relpath": os.path.relpath(fpath, root),
                    "size": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                }
                out["scanned"] += 1
                out["bytes"] += st.st_size
                cls = "junk" if _is_junk(name) else _classify_log(name, copy_chn)
                out[cls].append(rec)
    return out


def _classify(name: str, in_log_dir: bool, copy_chn: bool, rec: dict) -> str:
    """Give one file its disposition; science records gain parse fields.

    Science records carry 'ts' (device-local capture time, drives the civil
    night) and 'sig' — the stamp exactly as written in the filename, the
    identity token the library dedupe probe compares across renames.
    """
    if _is_junk(name):
        return "junk"
    if in_log_dir:
        return _classify_log(name, copy_chn)
    if not name.lower().endswith(FITS_EXTS):
        return "ignored"
    if is_non_science(name):
        return "non_science"
    m = fits_parser.parse(name)
    if m is None:
        rec["reason"] = "no filename grammar matched"
        return "quarantine"
    ts = frame_timestamp(m)
    if ts is None:
        rec["reason"] = "timestamp is not a real calendar time"
        return "quarantine"
    kind = frame_kind(m)
    marked = fits_parser.is_marked_bad(name)
    if marked and kind != "light":
        # Rejected/ is for culled lights; a BAD_ flat/dark has no session
        # folder that means "rejected", so it waits for a hand decision.
        rec["reason"] = (
            "marked BAD_ in NINA but not a light — delete it, or remove the BAD_ prefix to keep it"
        )
        return "quarantine"
    rec.update(
        kind=kind,
        rejected=marked,
        grammar=GRAMMAR_NAMES.get(m.re, "?"),
        cam=safe(m, "cam", "?"),
        target=safe(m, "target", ""),
        ts=ts,
        night=civil_night(ts),
        sig=ts.isoformat(),
        exp=m.group("exp"),
        unit=safe(m, "unit", "s"),
        gain=safe(m, "gain", "?"),
        temp=safe(m, "temp", "?"),
        rot=safe(m, "rot", "") or "",
    )
    return "science"


def _classify_dslr(name: str, rec: dict, dump_label: str, tz: dt.tzinfo) -> str:
    """Disposition for a file in a dslr card-dump source.

    Raw camera files (CR3 and kin) carry nothing in their names, so the night
    comes from mtime (camera-written capture time, preserved by CCC/Finder
    copies and by intake's own copy protocol) and the meaning comes from the
    dump folder's name: a calibration-token name is a calibration dump
    (reported, never staged), anything else is a target name. FITS files in a
    dslr source (an ASIAir-run DSLR night copied to the same card) still go
    through the normal grammar classifier — without a log dir.
    """
    if _is_junk(name):
        return "junk"
    if name.lower().endswith(FITS_EXTS):
        return _classify(name, False, False, rec)
    if not name.lower().endswith(RAW_IMAGE_EXT):
        return "ignored"
    mtime_s = rec["mtime_ns"] // 1_000_000_000
    ts = dt.datetime.fromtimestamp(mtime_s, tz=tz).replace(tzinfo=None)
    label_l = dump_label.lower()
    is_cal = any(tok in label_l for tok in DSLR_CAL_TOKENS)
    # The camera token is the filename prefix (R5__5328.CR3 → "R5"); map rigs
    # with camera = "*" when a card names files differently.
    rec.update(
        kind="raw cal" if is_cal else "light",
        grammar="raw card dump",
        cam=name.split("_")[0] or "raw",
        target="" if is_cal else dump_label,
        ts=ts,
        night=civil_night(ts),
        sig=str(mtime_s),
        exp="?",
        unit="",
        gain="?",
        temp="?",
    )
    return "science"


# ==========================================================================
# Rig resolution — which Scope+Sensor a (source, camera, night) maps to
# ==========================================================================
def rig_is_dated(rig: dict) -> bool:
    """True when a [[rig]] entry carries a from/to bound."""
    return rig["from"] is not None or rig["to"] is not None


def resolve_rig(rigs: list[dict], source_id: str, camera: str, night: dt.date):
    """Pick the [[rig]] entry for a (source, camera token, civil night).

    Precedence: dated exact-camera → dated wildcard → open-ended exact →
    open-ended wildcard. Dated entries match only when the night is in range.

    Args:
        rigs: parsed [[rig]] blocks.
        source_id: the [[source]] id the frame came from.
        camera: the camera token exactly as parsed from the filename.
        night: the civil night being resolved.

    Returns:
        (rig, rule) — the winning entry and a human-readable one-liner naming
        the rule (shown in the plan so a wrong mapping is visible before
        --apply) — or (None, None) when no entry matches.
    """

    def in_range(r: dict) -> bool:
        return (r["from"] or dt.date.min) <= night <= (r["to"] or dt.date.max)

    tiers = (
        [
            r
            for r in rigs
            if r["source"] == source_id
            and r["camera"] == camera
            and rig_is_dated(r)
            and in_range(r)
        ],
        [
            r
            for r in rigs
            if r["source"] == source_id
            and r["camera"] == WILDCARD_CAMERA
            and rig_is_dated(r)
            and in_range(r)
        ],
        [
            r
            for r in rigs
            if r["source"] == source_id and r["camera"] == camera and not rig_is_dated(r)
        ],
        [
            r
            for r in rigs
            if r["source"] == source_id and r["camera"] == WILDCARD_CAMERA and not rig_is_dated(r)
        ],
    )
    for tier in tiers:
        if tier:
            r = tier[0]
            if rig_is_dated(r):
                rule = f"dated rule {r['from'] or '…'} → {r['to'] or '…'}"
            else:
                rule = "open-ended rule"
            if r["camera"] == WILDCARD_CAMERA:
                rule += ", any-camera"
            return r, rule
    return None, None


# ==========================================================================
# Grouping — science frames + logs → planned session folders
# ==========================================================================
# ASIAir log stamps: Autorun_Log_2026-04-19_223348.txt (PHD2 logs likewise).
LOG_TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})")

# NINA sources nest captures under a per-night date folder; a folder date that
# disagrees with the computed civil night means a clock or $$DATE$$-token
# problem worth surfacing.
DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Current library conventions (July 2026 hand-filed sessions): lights sit
# directly in Light/, session-local calibration in "Flat <Scope> <Sensor>
# <date>"/Flat + /Dark Flat, logs in log/.
LIGHT_SUBDIR = "Light"
# Lights marked BAD_ in NINA stage here, beside Light/ (same folder the
# session skeleton stamps and the scan counts as rejected).
REJECTED_SUBDIR = fits_parser.REJECTED_DIRNAME
DARKFLAT_SUBDIR = "Dark Flat"
FLAT_SUBDIR = "Flat"
LOG_SUBDIR = "log"


def log_night(name: str) -> dt.date | None:
    """The civil night an ASIAir/PHD2 log filename belongs to, or None."""
    m = LOG_TS_RE.search(name)
    if not m:
        return None
    try:
        ts = dt.datetime.strptime(
            f"{m.group(1)} {m.group(2)}{m.group(3)}{m.group(4)}", "%Y-%m-%d %H%M%S"
        )
    except ValueError:
        return None
    return civil_night(ts)


def _night_selected(night: dt.date, since: dt.date | None, nights: set | None) -> bool:
    if since and night < since:
        return False
    if nights and night not in nights:
        return False
    return True


ADJACENT_SUFFIX = "_adjacent"  # matches preflight.ADJACENT_SUFFIX


def session_folder_name(target_token: str, rig: dict, night: dt.date) -> str:
    """The 4-token session folder name for a light group (adjacent-aware).

    A rig marked adjacent appends the suffix ONLY when the capture software's
    target name doesn't already carry it (NINA targets like "M 106 adjacent"
    normalize to an already-suffixed id).
    """
    target_id = target_token.replace(" ", "_")
    if rig["adjacent"] and not target_id.lower().endswith(ADJACENT_SUFFIX):
        target_id += ADJACENT_SUFFIX
    return f"{target_id} {rig['scope']} {rig['sensor']} {night.isoformat()}"


def flat_folder_name(rig: dict, night: dt.date) -> str:
    """The session-local calibration folder name, current library convention."""
    return f"Flat {rig['scope']} {rig['sensor']} {night.isoformat()}"


def _date_dir_mismatches(records: list[dict]) -> int:
    """Count frames whose top-level NINA date folder ≠ computed civil night."""
    n = 0
    for rec in records:
        top = rec["relpath"].split(os.sep, 1)[0]
        if DATE_DIR_RE.match(top) and dt.date.fromisoformat(top) != rec["night"]:
            n += 1
    return n


# Dark-flats at the wrong exposure (2026-12-11). ASIAir names a dark-flat as a
# plain Dark_* file, so the only thing that marks one is its exposure equalling
# a flat exposure of the same camera and night. Shot at any other exposure it
# reads as library material and would be filed as a dark set. A dark is held
# back as a suspected mismatch when that night's flats have an exposure with no
# dark-flats AND the dark is shorter than any library dark: the library's
# shortest dark set, like the shortest deep-sky light, is 30 s.
SHORTEST_LIBRARY_DARK_S = 30.0


def exposure_seconds(exp: str, unit: str) -> float | None:
    """A filename exposure token in seconds (None when it is not a number)."""
    try:
        value = float(exp)
    except (TypeError, ValueError):
        return None
    return value / 1000.0 if unit == "ms" else value


def flag_darkflat_mismatch(
    darks: list[dict], flat_exposures: set[tuple], darkflat_exposures: set[tuple]
) -> None:
    """Mark short darks shot beside flats that have no dark-flats.

    Sets rec['darkflat_mismatch'] to the uncovered flat exposures (e.g.
    "500ms"), which keeps the set out of the dark library and puts the reason
    in the plan. Nothing is flagged when every flat exposure has dark-flats.

    Args:
        darks: one (camera, night) group's darks that matched no flat exposure.
        flat_exposures: (exp, unit) of that group's flats.
        darkflat_exposures: (exp, unit) of that group's dark-flats.
    """
    uncovered = sorted(
        flat_exposures - darkflat_exposures, key=lambda e: exposure_seconds(*e) or 0.0
    )
    if not uncovered:
        return
    label = ", ".join(f"{float(exp):g}{unit}" for exp, unit in uncovered)
    for rec in darks:
        seconds = exposure_seconds(rec["exp"], rec["unit"])
        if seconds is not None and seconds < SHORTEST_LIBRARY_DARK_S:
            rec["darkflat_mismatch"] = label


def adopt_late_dark_flats(science: list[dict]) -> None:
    """Send dark-flats shot on a later civil night back to the flats they calibrate.

    A dark-flat set belongs to ONE flat set (decided with Steve 2026-12-11):
    the flats of its own night, or — when it was shot later, e.g. a reshoot
    after lunch — the most recent EARLIER flat set of that camera, and only
    at exactly that set's exposure. It never skips back past a flat set to an
    older one, and never joins a later one. Darks from SHORTEST_LIBRARY_DARK_S
    up are left alone: they are library material.

    An adopted record becomes kind 'darkflat', takes the flat set's night as
    its 'night' (so selection, hosting and the Flat folder all follow the
    flats) and keeps the night it was shot in 'shot_night'. Safe to repeat.

    Args:
        science: one source's science records (mutated in place).
    """
    flat_nights: dict[str, dict[dt.date, set[tuple]]] = {}
    for rec in science:
        if rec["kind"] == "flat":
            by_night = flat_nights.setdefault(rec["cam"], {})
            by_night.setdefault(rec["night"], set()).add((rec["exp"], rec["unit"]))
    for rec in science:
        if rec["kind"] != "dark":
            continue
        by_night = flat_nights.get(rec["cam"], {})
        if rec["night"] in by_night:
            continue  # its own night has flats: that is the most recent set
        earlier = [n for n in by_night if n < rec["night"]]
        if not earlier:
            continue
        seconds = exposure_seconds(rec["exp"], rec["unit"])
        if seconds is None or seconds >= SHORTEST_LIBRARY_DARK_S:
            continue
        previous = max(earlier)
        if (rec["exp"], rec["unit"]) in by_night[previous]:
            rec["kind"] = "darkflat"
            rec["shot_night"] = rec["night"]
            rec["night"] = previous


def late_dark_flat_sets(sessions: list[dict]) -> list[dict]:
    """Dark-flats that joined a flat set from a later night, for the plan's note.

    Args:
        sessions: planned sessions with 'darkflats' records.

    Returns:
        One dict per (session, flat night, night shot): session, night,
        shot_night, count, records.
    """
    found: dict[tuple, dict] = {}
    for sess in sessions:
        for rec in sess["darkflats"]:
            if "shot_night" not in rec:
                continue
            key = (sess["name"], rec["night"], rec["shot_night"])
            entry = found.setdefault(
                key,
                {
                    "session": sess["name"],
                    "night": rec["night"],
                    "shot_night": rec["shot_night"],
                    "count": 0,
                    "records": [],
                },
            )
            entry["count"] += 1
            entry["records"].append(rec)
    return [found[k] for k in sorted(found)]


def group_sessions(
    scans: dict[str, dict],
    rigs: list[dict],
    since: dt.date | None = None,
    nights: set | None = None,
) -> dict:
    """Group scanned science frames + logs into planned session folders.

    Every selected science record lands in exactly ONE of: a session's
    lights/flats/darkflats, a calibration set (library darks/bias — reported,
    not staged), 'quarantine' (light with no target token), 'unmapped' (no
    [[rig]] entry covers the camera), or 'unattached' (flats with no light
    session to host them). intake.py's plan equation enforces this.

    Args:
        scans: source id → scan_source() result.
        rigs: parsed [[rig]] blocks.
        since: keep only civil nights >= this date.
        nights: keep only these civil nights.

    Returns:
        {'sessions': [...], 'calibration': [...], 'quarantine': [...],
         'unmapped': [...], 'unattached': [...], 'selected': int,
         'filtered_out': int} — sessions sorted by (source, night, name).
    """
    out: dict = {
        "sessions": [],
        "calibration": [],
        "quarantine": [],
        "unmapped": [],
        "unattached": [],
        "selected": 0,
        "filtered_out": 0,
    }

    for sid, scan in sorted(scans.items()):
        # Before the night filter: an adopted dark-flat is selected with its flats.
        adopt_late_dark_flats(scan["science"])
        selected: list[dict] = []
        for rec in scan["science"]:
            if _night_selected(rec["night"], since, nights):
                selected.append(rec)
            else:
                out["filtered_out"] += 1
        out["selected"] += len(selected)

        # Resolve the rig once per (camera, night); unmapped groups drop out
        # whole so the plan can show the observed camera token verbatim.
        by_cam_night: dict[tuple, list[dict]] = {}
        for rec in selected:
            by_cam_night.setdefault((rec["cam"], rec["night"]), []).append(rec)

        sessions_by_key: dict[tuple, dict] = {}
        pending_cal: list[tuple[dict, dict, list[dict]]] = []  # (rig, rule, recs) per group
        for (cam, night), recs in sorted(by_cam_night.items()):
            rig, rule = resolve_rig(rigs, sid, cam, night)
            if rig is None:
                out["unmapped"].append({"source": sid, "cam": cam, "night": night, "records": recs})
                continue

            flat_exposures = {(r["exp"], r["unit"]) for r in recs if r["kind"] == "flat"}
            cal_records: list[dict] = []
            library_darks: list[dict] = []
            for rec in recs:
                kind = rec["kind"]
                if kind == "light":
                    if not rec["target"]:
                        rec["source"] = sid
                        rec["reason"] = "light frame with no target token"
                        out["quarantine"].append(rec)
                        continue
                    # Key on the normalized folder name, not the raw token —
                    # "M 12" and "M_12" are the same target and must not
                    # produce two sessions with one name.
                    name = session_folder_name(rec["target"], rig, night)
                    key = (cam, night, name)
                    sess = sessions_by_key.get(key)
                    if sess is None:
                        sess = sessions_by_key[key] = {
                            "source": sid,
                            "cam": cam,
                            "night": night,
                            "rig": rig,
                            "rule": rule,
                            "target_token": rec["target"],
                            "name": name,
                            "lights": [],
                            "flats": [],
                            "darkflats": [],
                            "logs": [],
                        }
                    sess["lights"].append(rec)
                elif kind in ("flat", "darkflat"):
                    cal_records.append(rec)
                elif kind == "dark" and (rec["exp"], rec["unit"]) in flat_exposures:
                    # ASIAir writes dark-flats as plain Dark_* files; a dark at
                    # a flat exposure that night is a dark-flat by construction.
                    rec["kind"] = "darkflat"
                    cal_records.append(rec)
                else:  # library material: long darks, bias
                    rec["source"] = sid
                    out["calibration"].append(rec)
                    if kind == "dark":
                        library_darks.append(rec)
            flag_darkflat_mismatch(
                library_darks,
                flat_exposures,
                {(r["exp"], r["unit"]) for r in cal_records if r["kind"] == "darkflat"},
            )
            pending_cal.append(((cam, night), rig, cal_records))

        # Attach session-local calibration to ONE host per (camera, night):
        # the last-ending session, same convention resolve_flats() expects.
        def last_ts(sess: dict) -> dt.datetime:
            return max(r["ts"] for r in sess["lights"])

        for (cam, night), rig, cal_records in pending_cal:
            if not cal_records:
                continue
            hosts = [s for s in sessions_by_key.values() if s["cam"] == cam and s["night"] == night]
            if not hosts:
                for rec in cal_records:
                    rec["source"] = sid
                    rec["rig"] = rig
                    rec["rule"] = rule
                    rec["reason"] = f"no light session on {night} to host session calibration"
                out["unattached"].extend(cal_records)
                continue
            host = max(hosts, key=last_ts)
            for rec in cal_records:
                host["flats" if rec["kind"] == "flat" else "darkflats"].append(rec)

        # Logs: that night's last session for the source, any camera.
        for rec in scan["logs"]:
            night = log_night(os.path.basename(rec["relpath"]))
            if night is None:
                rec["source"] = sid
                rec["reason"] = "no timestamp recognized in log filename"
                out["unattached"].append(rec)
                continue
            if not _night_selected(night, since, nights):
                continue
            hosts = [s for s in sessions_by_key.values() if s["night"] == night]
            if not hosts:
                rec["source"] = sid
                rec["reason"] = f"no light session on {night} to host this log"
                out["unattached"].append(rec)
                continue
            max(hosts, key=last_ts)["logs"].append(rec)

        for sess in sessions_by_key.values():
            sess["date_dir_mismatches"] = _date_dir_mismatches(sess["lights"])
            out["sessions"].append(sess)

    out["sessions"].sort(key=lambda s: (s["source"], s["night"], s["name"]))
    return out


# --------------------------------------------------------------------------
# Hosting session calibration across nights (and across the dedupe boundary)
# --------------------------------------------------------------------------
# Where do flats go? (decided with Steve 2026-10-19; USAGE.md and
# docs/IMPORTING.md carry the plain-English version)
#
#   Flats and dark-flats belong to the same-rig session on their OWN civil
#   night when one exists — whether the lights came before the flats (next-
#   morning flats) or after them (dusk flats before the session). Otherwise
#   they belong to the MOST RECENT same-rig session before them, however far
#   back. Flats never attach to a later night.
#
# "Same rig" is scope AND sensor: flats from another optical train are
# useless. Candidates are the light sessions in this plan first, then the
# library (across the dedupe boundary — the night's lights may already be
# filed). Several sessions on the host night: the last-ending one hosts, the
# others point at it. A host that already holds flats still takes the set (a
# reshoot after a dust change is legitimate) and the plan says so; a gap over
# ATTENTION_GAP_DAYS between the prior session and the flats is flagged for a
# look before --apply.
ATTENTION_GAP_DAYS = 2
SESSION_NAME_RE = re.compile(
    r"^(?P<target>\S+) (?P<scope>\S+) (?P<sensor>\S+) (?P<date>\d{4}-\d{2}-\d{2})$"
)


def library_sessions_by_night(library_names: dict[str, str], rig: dict) -> dict[dt.date, list[str]]:
    """{night: [session names]} of every library session for a rig (scope + sensor)."""
    out: dict[dt.date, list[str]] = {}
    for name in library_names:
        m = SESSION_NAME_RE.match(name)
        if m and m.group("scope") == rig["scope"] and m.group("sensor") == rig["sensor"]:
            out.setdefault(dt.date.fromisoformat(m.group("date")), []).append(name)
    return {night: sorted(names) for night, names in out.items()}


def _host_night(cal_night: dt.date, candidate_nights: set[dt.date]) -> dt.date | None:
    """The flats' own night if a session exists then; else the latest earlier night."""
    if cal_night in candidate_nights:
        return cal_night
    earlier = [n for n in candidate_nights if n < cal_night]
    return max(earlier) if earlier else None


def host_unattached(
    plan: dict,
    library_names: dict[str, str],
    library_has_flats,
) -> None:
    """Attach unattached flats/dark-flats to the session they calibrate.

    Mutates the plan in place. Each unattached set (same source, camera, civil
    night) goes to the session chosen by _host_night() over the union of:
      * planned light sessions of the same camera on this source whose name is
        NOT already in the library — the set rides along into that session's
        staged folder, under a Flat folder dated by the SET's night;
      * library sessions of the same rig — a calibration-only plan entry named
        exactly as that library session (`calibration_only=True`), which intake
        stages and preflight merges. A planned session whose name already
        exists in the library counts as a library host (its lights are filed —
        only the flats travel). On a night with several library sessions, one
        without flats is preferred.
    Each host records a `hosted_sets` entry (night, label, count, gap_days,
    host_has_flats) the plan prints and decide() turns into attention lines.
    Sets with no same-rig session on or before their night stay unattached.

    Args:
        plan: group_sessions() output.
        library_names: {session folder name: absolute path} of every mounted
            library session (intake.build_library_index()['names']).
        library_has_flats: callable(abs path) -> bool.
    """
    sets: dict[tuple, list[dict]] = {}
    others: list[dict] = []
    for rec in plan["unattached"]:
        if rec.get("kind") in ("flat", "darkflat") and rec.get("rig"):
            sets.setdefault((rec["source"], rec["cam"], rec["night"]), []).append(rec)
        else:
            others.append(rec)
    plan["unattached"] = others

    planned_by_name = {s["name"]: s for s in plan["sessions"]}
    for (sid, cam, cal_night), records in sorted(sets.items(), key=lambda kv: kv[0]):
        rig = records[0]["rig"]
        planned_by_night: dict[dt.date, list[dict]] = {}
        for s in plan["sessions"]:
            if (
                s["source"] == sid
                and s["cam"] == cam
                and s["lights"]
                and not s.get("calibration_only")
                and s["name"] not in library_names
            ):
                planned_by_night.setdefault(s["night"], []).append(s)
        lib_by_night = library_sessions_by_night(library_names, rig)
        night = _host_night(cal_night, set(planned_by_night) | set(lib_by_night))
        if night is None:
            for rec in records:
                rec["reason"] = (
                    f"no {rig['scope']} {rig['sensor']} light session on or before "
                    f"{cal_night} (plan or library) to host session calibration"
                )
            plan["unattached"].extend(records)
            continue

        gap = (cal_night - night).days
        label = "same night" if gap == 0 else f"{gap} day(s) after the prior session"
        if night in planned_by_night:
            host = max(planned_by_night[night], key=lambda s: max(r["ts"] for r in s["lights"]))
            has_flats = bool(host["flats"])
        else:
            names = lib_by_night[night]
            without = [n for n in names if not library_has_flats(library_names[n])]
            name = (without or names)[0]
            has_flats = not without or name not in without
            host = planned_by_name.get(name)
            if host is None or not host.get("calibration_only"):
                host = planned_by_name[name] = {
                    "source": sid,
                    "cam": cam,
                    "night": night,
                    "rig": rig,
                    "rule": records[0].get("rule", ""),
                    "target_token": name.split(" ")[0],
                    "name": name,
                    "lights": [],
                    "flats": [],
                    "darkflats": [],
                    "logs": [],
                    "calibration_only": True,
                    "library_path": library_names[name],
                    "hosted_sets": [],
                    "date_dir_mismatches": 0,
                }
                plan["sessions"].append(host)
        host.setdefault("hosted_sets", []).append(
            {
                "night": cal_night,
                "label": label,
                "count": len(records),
                "gap_days": gap,
                "host_has_flats": has_flats,
            }
        )
        for rec in records:
            rec.pop("reason", None)
            host["flats" if rec["kind"] == "flat" else "darkflats"].append(rec)
    plan["sessions"].sort(key=lambda s: (s["source"], s["night"], s["name"]))


def flat_groups(session: dict) -> list[tuple[str, list[dict], str]]:
    """(label, records, dest subdir) per flat-set night inside one session.

    A session can host its own night's flats and a neighbouring night's set;
    each lands in a Flat folder dated by the set's civil night.
    """
    out: list[tuple[str, list[dict], str]] = []
    for kind, label, sub in (
        ("flats", "flats", FLAT_SUBDIR),
        ("darkflats", "dark flats", DARKFLAT_SUBDIR),
    ):
        by_night: dict[dt.date, list[dict]] = {}
        for rec in session[kind]:
            by_night.setdefault(rec["night"], []).append(rec)
        for night in sorted(by_night):
            folder = flat_folder_name(session["rig"], night)
            out.append((label, by_night[night], f"{folder}/{sub}"))
    return out


# Library temperature folders step in 5 °C bins (-20C / -10C / 0C …): a set's
# mean sensor temperature rounds to the nearest bin.
TEMP_BIN_STEP_C = 5
# A cooled sensor holds its setpoint within a few degrees across a set; a
# spread wider than this means no cooling was running → the "ambient" folder,
# which the library scan treats as matching lights at any temperature.
# Dark-library temperature bins — policy lives in calibration_thresholds.toml
# [dark_bins] (decided 2026-10-20): a dark set files under the step_c bin
# nearest its mean when EVERY frame is within tolerance_c of that bin; a set
# that drifts more is reported, never filed — the `ambient` folder is a hand
# decision, not an automatic one. edge_warn_c: attention line when the mean
# sits that close to a bin edge.
LIBRARY_CAL_ROOT = "_Calibration Library"

DEFAULT_DARK_BINS = {"step_c": 5.0, "tolerance_c": 3.0, "edge_warn_c": 1.0}
DARK_BINS_FILE = "calibration_thresholds.toml"


def load_dark_bins(path: str | None = None) -> dict:
    """The [dark_bins] policy from calibration_thresholds.toml, defaults filled in.

    Args:
        path: the toml file (default: _organization/calibration_thresholds.toml).
            A missing file or section means the defaults.

    Raises:
        SystemExit: on a value that is not a positive number.
    """
    path = path or astro_config.org_path(DARK_BINS_FILE)
    bins = dict(DEFAULT_DARK_BINS)
    if not os.path.exists(path):
        return bins
    with open(path, "rb") as fh:
        raw = tomllib.load(fh).get("dark_bins", {})
    for key in bins:
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise SystemExit(f"{path}: [dark_bins] {key} must be a positive number")
            bins[key] = float(value)
    return bins


def temperature_bin(temps: list[float], bins: dict | None = None) -> float | None:
    """The bin centre nearest the mean, or None when no frame carried a temperature."""
    if not temps:
        return None
    step = (bins or DEFAULT_DARK_BINS)["step_c"]
    mean = sum(temps) / len(temps)
    return round(mean / step) * step


def temperature_folder(temps: list[float], bins: dict | None = None) -> str | None:
    """Name the library temperature folder a dark set belongs in.

    Args:
        temps: per-frame sensor temperatures (°C) of one calibration set.
        bins: the [dark_bins] policy (defaults when None).

    Returns:
        '-20C'-style bin, or None when no frame carried a temperature or any
        frame sits more than tolerance_c from the bin — such a set is not
        filed automatically (see calibration_reason()).
    """
    bins = bins or DEFAULT_DARK_BINS
    centre = temperature_bin(temps, bins)
    if centre is None or any(abs(t - centre) > bins["tolerance_c"] for t in temps):
        return None
    return f"{centre:g}C"


def temperature_margin(temps: list[float], bins: dict | None = None) -> float | None:
    """How far (°C) a set's mean sits from the nearest temperature-bin edge.

    Bins are step_c wide, so the edge is half a step from the centre; a small
    margin means a degree of drift would have binned the set elsewhere — worth
    a look before it is filed. None when the set has no bin.
    """
    bins = bins or DEFAULT_DARK_BINS
    if temperature_folder(temps, bins) is None:
        return None
    mean = sum(temps) / len(temps)
    return round(bins["step_c"] / 2 - abs(mean - temperature_bin(temps, bins)), 2)


def gain_folder(gain: str) -> str | None:
    """Library gain folder for a frame-name gain token ('125' → 'Gain125', ISO kept)."""
    if gain.isdigit():
        return f"Gain{gain}"
    if re.fullmatch(r"ISO\d+", gain):
        return gain
    return None


def flat_count_mismatches(sessions: list[dict]) -> list[dict]:
    """Flat sets whose dark-flat count differs from their flat count.

    A note for the plan, never a requirement: the two counts are usually set
    to match, so a difference most often means the dark-flat run was left at
    an old count (or never ran), and saying so the next morning leaves time
    to shoot the rest. Counted per flat night, since one session can host
    more than one night's set. Call it before the plan splits sets between
    entries, so the counts are those of the whole set.

    Args:
        sessions: planned sessions, each with 'flats' and 'darkflats' records.

    Returns:
        One dict per differing set: session name, night, flats, darkflats,
        and the set's records (to tell whether any of it is being copied).
    """
    found: list[dict] = []
    for sess in sessions:
        by_night: dict[dt.date, list[dict]] = {}
        for rec in sess["flats"] + sess["darkflats"]:
            by_night.setdefault(rec["night"], []).append(rec)
        for night, recs in sorted(by_night.items()):
            n_flats = sum(1 for r in recs if r["kind"] == "flat")
            n_darkflats = len(recs) - n_flats
            if n_flats != n_darkflats:
                found.append(
                    {
                        "session": sess["name"],
                        "night": night,
                        "flats": n_flats,
                        "darkflats": n_darkflats,
                        "records": recs,
                    }
                )
    return found


# Flat rotator angles (2026-12-11). A flat is only valid for lights shot at
# the same camera rotation; a flipped camera (180 degrees) sees the same dust
# and vignetting, so a flip counts as the same angle. Plate-solved angles
# jitter a degree or two between frames, hence the tolerance.
ANGLE_TOLERANCE_DEG = 2.0


def angles_agree(a: float, b: float, tolerance: float = ANGLE_TOLERANCE_DEG) -> bool:
    """True when two rotator angles are the same orientation, allowing a 180-degree flip."""
    diff = abs(a - b) % 180.0
    return min(diff, 180.0 - diff) <= tolerance


def name_angles(names: list[str]) -> list[float | None]:
    """The rotator angle in each frame filename (None when the name carries none)."""
    angles: list[float | None] = []
    for name in names:
        m = fits_parser.parse(name)
        token = (safe(m, "rot", "") or "") if m else ""
        angles.append(float(token) if token else None)
    return angles


def _record_angle(rec: dict) -> float | None:
    try:
        return float(rec.get("rot") or "")
    except ValueError:
        return None


def flat_angle_mismatches(sessions: list[dict], library_lights=None) -> list[dict]:
    """Flat sets whose rotator angles are missing or match no light they calibrate.

    A note for the plan, never a requirement. A set is compared with the
    lights of its host session plus every session of the same source, camera
    and night (a two-target night shoots one flat set per angle and one
    session hosts them all). Nothing is reported when those lights carry no
    angle (a rig without a rotator) or there are no lights to compare.

    Args:
        sessions: planned sessions with 'lights' and 'flats' records.
        library_lights: optional callable(session) → light filenames, used for
            a host whose lights are already filed in a library.

    Returns:
        One dict per flat night with a finding: session, night, empty (flats
        with no angle), off ({angle: count} of flats agreeing with no light),
        uncovered (light angles no flat of the set agrees with — only when the
        set carries angles and is the same night's), light_angles (sorted,
        distinct) and the set's flat records.
    """
    pools: dict[tuple, list[float]] = {}
    for sess in sessions:
        angles = [_record_angle(r) for r in sess["lights"]]
        if not sess["lights"] and library_lights and sess.get("library_path"):
            angles = name_angles(library_lights(sess))
        key = (sess["source"], sess["cam"], sess["night"])
        pools.setdefault(key, []).extend(a for a in angles if a is not None)

    found: list[dict] = []
    for sess in sessions:
        light_angles = sorted(set(pools[(sess["source"], sess["cam"], sess["night"])]))
        if not light_angles:
            continue
        by_night: dict[dt.date, list[dict]] = {}
        for rec in sess["flats"]:
            by_night.setdefault(rec["night"], []).append(rec)
        for night, recs in sorted(by_night.items()):
            empty = 0
            off: dict[float, int] = {}
            for rec in recs:
                angle = _record_angle(rec)
                if angle is None:
                    empty += 1
                elif not any(angles_agree(angle, light) for light in light_angles):
                    off[angle] = off.get(angle, 0) + 1
            flat_angles = {a for a in map(_record_angle, recs) if a is not None}
            # A second target at another angle with no flat set of its own.
            # Only judged for the night's own set: flats hosted from a later
            # night say nothing about what this night's other target needed.
            uncovered = [
                light
                for light in light_angles
                if flat_angles
                and night == sess["night"]
                and not any(angles_agree(light, flat) for flat in flat_angles)
            ]
            if empty or off or uncovered:
                found.append(
                    {
                        "session": sess["name"],
                        "host_night": sess["night"],
                        "night": night,
                        "empty": empty,
                        "off": off,
                        "uncovered": uncovered,
                        "light_angles": light_angles,
                        "records": recs,
                    }
                )
    return found


def calibration_destination(
    entry: dict, temps: list[float], rigs: list[dict], bins: dict | None = None
) -> str | None:
    """Where a reported dark/bias set belongs in the library, if derivable.

    Mirrors the trees the library scan reads back —
    Dark/{Camera}/{Temp}/{Gain}/{Exp}/Dark {night} and
    Bias/{Camera}/{Gain}/{night} — with the camera resolved through the
    same [[rig]] table lights use. Copying is still a hand step; this only
    names the folder so the plan can print it.

    Args:
        entry: one calibration_sets() entry (source/cam/kind/exp/unit/gain/night).
        temps: per-frame sensor temperatures of the set.
        rigs: parsed [[rig]] blocks.

    Returns:
        A library-relative folder path with trailing slash, or None when the
        camera is unmapped, the gain unreadable, or (darks) the exposure is
        not in seconds or the set looks like dark-flats shot at the wrong
        exposure — the plan says so instead of guessing.
    """
    rig, _ = resolve_rig(rigs, entry["source"], entry["cam"], entry["night"])
    gain = gain_folder(str(entry["gain"]))
    if rig is None or gain is None:
        return None
    camera = rig["sensor"]
    night = entry["night"].isoformat()
    if entry["kind"] == "bias":
        return f"{LIBRARY_CAL_ROOT}/Bias/{camera}/{gain}/{night}/"
    if entry["kind"] != "dark" or entry["unit"] != "s" or entry.get("darkflat_mismatch"):
        return None
    temp = temperature_folder(temps, bins)
    if temp is None:
        return None
    exposure = f"{float(entry['exp']):g}s"
    return f"{LIBRARY_CAL_ROOT}/Dark/{camera}/{temp}/{gain}/{exposure}/Dark {night}/"


def calibration_reason(
    entry: dict, temps: list[float], rigs: list[dict], bins: dict | None = None
) -> str:
    """Why a reported set has no library destination (empty when it has one)."""
    rig, _ = resolve_rig(rigs, entry["source"], entry["cam"], entry["night"])
    if rig is None:
        return "camera has no [[rig]] entry in intake.toml"
    if gain_folder(str(entry["gain"])) is None:
        return "gain token unreadable"
    if entry["kind"] == "bias":
        return ""
    if entry["kind"] != "dark":
        return f"{entry['kind']} frames are not library material"
    if entry.get("darkflat_mismatch"):
        return (
            f"looks like dark-flats shot at the wrong exposure — that night's "
            f"{entry['darkflat_mismatch']} flats have no dark-flats, and this is shorter than "
            f"any library dark. Not filed. Reshoot at the flat exposure, or calibrate the "
            f"flats with the master bias"
        )
    if entry["unit"] != "s":
        return "millisecond exposure — a dark-flat whose flats never arrived, not library material"
    if not temps:
        return "no temperature in the frame names"
    bins = bins or DEFAULT_DARK_BINS
    if temperature_folder(temps, bins) is None:
        centre = temperature_bin(temps, bins)
        return (
            f"frames drift more than ±{bins['tolerance_c']:g} °C from the {centre:g}C bin "
            f"({min(temps):g}…{max(temps):g}C) — unstable cooling: drop the set, or file it "
            f"by hand under …/ambient/"
        )
    return ""


def calibration_sets(
    records: list[dict], rigs: list[dict] | None = None, bins: dict | None = None
) -> list[dict]:
    """Summarize library-calibration records (darks/bias) into display sets.

    Grouped by (source, camera, kind, exposure, gain, night) — deliberately
    NOT by exact temperature: uncooled dark-library nights drift a degree at
    a time and would otherwise explode into one line per frame. The set shows
    its temperature as a min…max range instead.

    Args:
        records: calibration-bucket records from group_sessions() (each
            tagged with its source id).
        rigs: parsed [[rig]] blocks; when given, each set also carries a
            'destination' (see calibration_destination()), else None.
        bins: the [dark_bins] policy (defaults when None).

    Returns:
        One dict per set, with count/bytes/temp range (+ destination), sorted
        for display.
    """
    sets: dict[tuple, dict] = {}
    for rec in records:
        sid = rec.get("source", "?")
        key = (sid, rec["cam"], rec["kind"], rec["exp"], rec["unit"], rec["gain"], rec["night"])
        entry = sets.get(key)
        if entry is None:
            entry = sets[key] = {
                "source": sid,
                "cam": rec["cam"],
                "kind": rec["kind"],
                "exp": f"{rec['exp']}{rec['unit']}",
                "gain": rec["gain"],
                "night": rec["night"],
                "count": 0,
                "bytes": 0,
                "destination": None,
                "reason": "",
                "temp_margin": None,
                "darkflat_mismatch": rec.get("darkflat_mismatch", ""),
                "records": [],
                "_temps": [],
                "_raw": {"exp": rec["exp"], "unit": rec["unit"]},
            }
        entry["records"].append(rec)
        entry["count"] += 1
        entry["bytes"] += rec["size"]
        try:
            entry["_temps"].append(float(rec["temp"]))
        except (TypeError, ValueError):
            pass
    out = sorted(sets.values(), key=lambda e: (e["source"], e["night"], e["kind"], e["exp"]))
    for entry in out:
        temps = entry.pop("_temps")
        raw = entry.pop("_raw")
        if rigs is not None:
            entry["destination"] = calibration_destination({**entry, **raw}, temps, rigs, bins)
            entry["reason"] = calibration_reason({**entry, **raw}, temps, rigs, bins)
            entry["temp_margin"] = (
                temperature_margin(temps, bins) if entry["kind"] == "dark" else None
            )
        if not temps:
            entry["temp"] = "?"
        elif min(temps) == max(temps):
            entry["temp"] = f"{min(temps):g}"
        else:
            entry["temp"] = f"{min(temps):g}…{max(temps):g}"
    return out
