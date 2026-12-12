#!/usr/bin/env python3
"""angle.py — write a rotator angle into flat names that carry none.

A flat is only valid for lights shot at the same camera rotation, and the
angle in the filename is the record of it. NINA leaves the angle token empty
("..._deg_...") when the rotator is not connected while the flat wizard runs,
so a flat set can be perfectly good and still say nothing about its angle.

This command fills that gap on your say-so. It cannot know the camera was not
turned between the lights and the flats: the preview shows the lights' angle
and when the flats were shot, and running --apply is you vouching for the
match. Nothing is read from or written into the FITS data; only the filename
changes, and only the angle token (each new name is parsed back to prove it).

What is touched: flat frames whose name has no angle. Left alone: flats that
already carry an angle, dark-flats (a dark frame does not depend on
rotation), lights, and anything no grammar parses.

The angle: --deg if given; otherwise the angle of the lights the flats
calibrate, when those lights are all at one orientation (a 180-degree
meridian flip counts as one). Lights at two orientations (a two-target
night) need --deg, one run per set of flats.

Works on a flat folder (or one file) in the import area, in staging, or in a
session already filed in a library. That last case is a deliberate exception
to "library frame files are never renamed": only the angle token of a flat
changes, and a filed session's lights are never touched. Ledger rows of
imported files follow the rename. Every --apply action is appended to _organization/dev/actions.log.

Usage:
    python3 angle.py "<flat folder>"                 # preview, angle from the lights
    python3 angle.py "<flat folder>" --deg 40.54     # preview with a stated angle
    python3 angle.py "<flat folder>" --apply         # rename
After a library rename: python3 refresh.py
"""

from __future__ import annotations

import argparse
import collections
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "internal"))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
import intake  # noqa: E402
import intake_ledger  # noqa: E402
import intake_scan  # noqa: E402
from retarget import PREVIEW_SAMPLE, apply_one, classify_location, ledger_rows  # noqa: E402


# ==========================================================================
# Pure helpers
# ==========================================================================
def angle_token(angle: float, match) -> str:
    """The angle spelled the way the frame's own capture program writes it."""
    if match.re is fits_parser.NINA_V2:
        return f"{angle:.2f}"  # NINA: two decimals (40.54deg)
    return f"{angle:g}"  # ASIAir: shortest form (272deg)


def angled_name(filename: str, angle: float) -> str | None:
    """The filename with the angle written in; None when it needs no change.

    Only a flat whose name carries no angle is rewritten. An empty token
    ("_deg_") is filled; a name with no token at all (ASIAir without a
    rotator) gets "{angle}deg_" before the temperature, where ASIAir puts it.

    Raises:
        ValueError: when the rewritten name does not parse back to the same
            frame with only the angle changed.
    """
    m = fits_parser.parse(filename)
    if m is None or fits_parser.frame_kind(m) != "flat" or fits_parser.safe(m, "rot", ""):
        return None
    token = angle_token(angle, m)
    if m.group("rot") is None:
        cut = m.start("temp")
        new = filename[:cut] + token + "deg_" + filename[cut:]
    else:
        cut = m.start("rot")
        new = filename[:cut] + token + filename[cut:]
    back = fits_parser.parse(new)
    before = {k: v for k, v in m.groupdict().items() if k != "rot"}
    after = {k: v for k, v in back.groupdict().items() if k != "rot"} if back else None
    if back is None or back.re is not m.re or after != before or back.group("rot") != token:
        raise ValueError(f"round-trip check failed for {filename} → {new}")
    return new


def one_orientation(angles: list[float]) -> float | None:
    """The most common angle when every angle is one orientation, else None."""
    if not angles:
        return None
    common = collections.Counter(angles).most_common(1)[0][0]
    if all(intake_scan.angles_agree(a, common) for a in angles):
        return common
    return None


def session_folder(path: str) -> str | None:
    """The enclosing session folder (named target scope sensor date), if any.

    The outermost match wins: a session's own "Flat <scope> <sensor> <date>"
    folder has the same four-token shape as a session name.
    """
    found = None
    while True:
        if intake_scan.SESSION_NAME_RE.match(os.path.basename(path)):
            found = path
        parent = os.path.dirname(path)
        if parent == path:
            return found
        path = parent


def name_nights(names: list[str]) -> set:
    """The civil nights of the frames these filenames describe."""
    nights = set()
    for name in names:
        m = fits_parser.parse(name)
        ts = intake_scan.frame_timestamp(m) if m else None
        if ts is not None:
            nights.add(intake_scan.civil_night(ts))
    return nights


# ==========================================================================
# Decide
# ==========================================================================
def survey(folder: str, only: str | None) -> dict:
    """Sort the folder's frames into flats lacking an angle and everything else."""
    flats: list[tuple[str, str]] = []
    left: collections.Counter = collections.Counter()
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            if only is not None and name != only:
                continue
            if name.startswith(".") or not name.lower().endswith(intake_scan.FITS_EXTS):
                continue
            m = fits_parser.parse(name)
            if m is None:
                left["files no grammar parses"] += 1
            elif fits_parser.frame_kind(m) != "flat":
                left[f"{fits_parser.frame_kind(m)} frame(s) — only flats are renamed"] += 1
            elif fits_parser.safe(m, "rot", ""):
                left["flats that already carry an angle"] += 1
            else:
                flats.append((dirpath, name))
    return {"flats": flats, "left": left}


def light_angles_for(folder: str, location: dict, cfg: dict, flats: list) -> tuple[list, str, set]:
    """Angles of the lights these flats calibrate, where they were found, their nights.

    In a session folder (staging or library) the lights are that session's.
    In the import area the answer comes from intake's own grouping, so "the
    lights these flats go with" means what it means in a plan.
    """
    session = session_folder(folder)
    if location["kind"] in ("library", "staging") and session:
        names = intake.library_light_names({"library_path": session})
        angles = [a for a in intake_scan.name_angles(names) if a is not None]
        return angles, f"lights of {os.path.basename(session)}", name_nights(names)
    if location["kind"] != "source":
        return [], "no session found for these flats", set()
    source = location["source"]
    scans = {source["id"]: intake_scan.scan_source(source, cfg["settings"])}
    lib_index = intake.build_library_index()
    plan = intake_scan.group_sessions(scans, cfg["rigs"])
    intake_scan.host_unattached(plan, lib_index["names"], intake.library_has_flats)
    wanted = {os.path.relpath(os.path.join(d, n), source["path"]) for d, n in flats}
    angles: list[float] = []
    hosts: list[str] = []
    nights: set = set()
    findings = intake_scan.flat_angle_mismatches(plan["sessions"], intake.library_light_names)
    for finding in findings:
        if any(r["relpath"] in wanted for r in finding["records"]):
            angles += finding["light_angles"]
            hosts.append(finding["session"])
            nights.add(finding["host_night"])
    evidence = ("lights of " + ", ".join(hosts)) if hosts else "no host session in the plan"
    return angles, evidence, nights


def decide(folder: str, args: argparse.Namespace) -> dict:
    """Everything the preview shows and --apply performs for one folder."""
    info: dict = {"folder": folder, "refusals": [], "notes": [], "renames": []}
    only = None
    if os.path.isfile(folder):
        folder, only = os.path.dirname(folder), os.path.basename(folder)
        info["folder"], info["only"] = folder, only
    if not os.path.isdir(folder):
        info["refusals"].append("folder not found")
        return info

    cfg = intake.load_intake_config(args.config)
    staging = intake.resolve_staging(cfg["settings"])
    location = classify_location(folder, cfg, staging, astro_config.load_libraries())
    location["staging_root"] = staging
    info["location"] = location
    if location["kind"] == "elsewhere":
        info["refusals"].append("not in the import area, staging or a library")
        return info

    sv = survey(folder, only)
    info["left"] = sv["left"]
    if not sv["flats"]:
        info["refusals"].append("nothing to rename: no flat here lacks an angle")
        return info

    angle = args.deg
    if angle is None:
        angles, info["evidence"], light_nights = light_angles_for(
            folder, location, cfg, sv["flats"]
        )
        distinct = ", ".join(f"{a:g}°" for a in sorted(set(angles)))
        info["light_angles"] = distinct
        angle = one_orientation(angles)
        if not angles:
            info["refusals"].append(
                f"{info['evidence']}: no light carries an angle — state one with --deg"
            )
            return info
        if angle is None:
            info["refusals"].append(
                f"the lights are at more than one orientation ({distinct}) — choose with --deg"
            )
            return info
        flat_nights = name_nights([name for _dir, name in sv["flats"]])
        if not flat_nights & light_nights:
            # The M 101 case (flats the next afternoon) and the worse one: the
            # night's real lights are unrecognised, so the plan has parked the
            # flats on an older session at some other angle.
            info["refusals"].append(
                f"these flats were shot on {', '.join(map(str, sorted(flat_nights)))}, a "
                f"different night from those lights "
                f"({', '.join(map(str, sorted(light_nights)))}) — if you judge the camera was "
                f"not turned in between, say so with --deg {angle:g}"
            )
            return info
    info["angle"] = angle

    for dirpath, name in sv["flats"]:
        try:
            new = angled_name(name, angle)
        except ValueError as exc:
            info["refusals"].append(str(exc))
            continue
        if os.path.exists(os.path.join(dirpath, new)):
            info["refusals"].append(f"destination already exists: {os.path.join(dirpath, new)}")
            continue
        info["renames"].append((dirpath, name, new))

    info["ledger_path"] = intake.resolve_ledger(cfg["settings"])
    info["ledger_rows"] = []
    if os.path.exists(info["ledger_path"]) and info["renames"]:
        ledger_location = location
        session = session_folder(folder)
        if location["kind"] == "library" and session:
            # A filed file's ledger row still holds its staging-relative path,
            # "<session>/<inner path>"; the library session's parent stands in
            # for the staging root so the same lookup finds it.
            ledger_location = {"kind": "staging", "staging_root": os.path.dirname(session)}
        con = intake_ledger.open_ledger(info["ledger_path"])
        try:
            info["ledger_rows"] = ledger_rows(con, ledger_location, folder, info["renames"])
        finally:
            con.close()
    return info


# ==========================================================================
# Render / main
# ==========================================================================
def render(info: dict, args: argparse.Namespace) -> None:
    """Print the preview / result block."""
    print(f"\n{info['folder']}")
    if info.get("location"):
        print(f"  where      : {info['location']['label']}")
    if info.get("evidence"):
        print(f"  lights     : {info['evidence']} — at {info.get('light_angles') or 'no angle'}")
    if "angle" in info:
        source = "stated with --deg" if args.deg is not None else "taken from the lights"
        print(f"  angle      : {info['angle']:g}° ({source})")
    renames = info["renames"]
    if renames:
        shown = renames if (args.verbose or len(renames) <= PREVIEW_SAMPLE) else renames[:2]
        print(f"  rename     : {len(renames)} flat(s) with no angle in the name")
        for dirpath, old, new in shown:
            rel = os.path.relpath(dirpath, info["folder"])
            prefix = "" if rel == "." else rel + "/"
            print(f"    {prefix}{old}")
            print(f"      → {prefix}{new}")
        if len(shown) < len(renames):
            print(f"    … and {len(renames) - len(shown)} more (--verbose lists all)")
        print(
            "  judgement  : the tracker cannot tell whether the camera was turned between "
            "the lights and these flats. --apply records that you believe it was not."
        )
    for label, n in sorted(info.get("left", {}).items()):
        print(f"  left alone : {n} {label}")
    if info.get("ledger_rows"):
        print(f"  ledger     : {len(info['ledger_rows'])} imported row(s) follow the rename")
    for line in info["refusals"]:
        print(f"  REFUSED    : {line}")


def main() -> None:
    """CLI entry point."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("folder", help="a folder of flats (import area, staging or library) or a file")
    ap.add_argument("--deg", type=float, help="the angle to write (default: the lights' angle)")
    ap.add_argument("--apply", action="store_true", help="perform the renames (default: preview)")
    ap.add_argument("--verbose", action="store_true", help="list every rename in the preview")
    ap.add_argument(
        "--config",
        default=astro_config.org_path("intake.toml"),
        help="intake config file (default: _organization/intake.toml)",
    )
    args = ap.parse_args()

    info = decide(os.path.abspath(args.folder), args)
    render(info, args)
    if info["refusals"]:
        print("\nrefused — nothing was renamed.")
        sys.exit(1)
    if not args.apply:
        print("\npreview only — nothing was renamed. Add --apply to rename.")
        return
    log_lines = apply_one(info)
    astro_config.log_actions("angle", log_lines)
    in_library = info["location"]["kind"] == "library"
    print(
        f"\nrenamed {len(info['renames'])} flat(s). Next: python3 "
        f"{'refresh.py' if in_library else 'intake.py'}"
    )


if __name__ == "__main__":
    main()
