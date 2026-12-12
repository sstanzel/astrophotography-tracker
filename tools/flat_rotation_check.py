#!/usr/bin/env python3
"""Survey the import area: does each flat set's rotator angle match its lights?

Read-only troubleshooting report. For every planned session that has flats it
prints the lights' angle range, the flats' angle range and a verdict, using
the same grouping and flat-hosting rules as `intake.py` and the same angle
test as its attention note (within 2 degrees, a 180-degree flip allowed).
Unlike the plan's note, it lists every set in the import area, including
ones already imported, so it answers "have I been doing this consistently?".

    python3 tools/flat_rotation_check.py            # every flat set
    python3 tools/flat_rotation_check.py --problems # only sets with a finding

Written 2026-12-11 after a morning of flats shot with the wrong dark-flat
exposure raised the question of whether flat angles had been kept in step.
"""

import argparse
import collections
import os
import sys

TRACKER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [TRACKER, os.path.join(TRACKER, "internal")]

import astro_config  # noqa: E402
import intake  # noqa: E402
import intake_scan  # noqa: E402


def angle_range(angles: list[float | None]) -> str:
    """'250…323.77', with a count of frames that carry no angle."""
    known = sorted(a for a in angles if a is not None)
    missing = len(angles) - len(known)
    parts = []
    if known:
        parts.append(f"{known[0]:g}" if known[0] == known[-1] else f"{known[0]:g}…{known[-1]:g}")
    if missing:
        parts.append(f"none×{missing}")
    return " ".join(parts) or "-"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--problems", action="store_true", help="only sets with a finding")
    parser.add_argument(
        "--config", default=astro_config.org_path("intake.toml"), help="intake config file"
    )
    args = parser.parse_args()

    cfg = intake.load_intake_config(args.config)
    scans = {
        s["id"]: intake_scan.scan_source(s, cfg["settings"])
        for s in cfg["sources"]
        if os.path.isdir(s["path"])
    }
    lib_index = intake.build_library_index()
    plan = intake_scan.group_sessions(scans, cfg["rigs"])
    intake_scan.host_unattached(plan, lib_index["names"], intake.library_has_flats)
    findings = {
        (m["session"], m["night"]): m
        for m in intake_scan.flat_angle_mismatches(plan["sessions"], intake.library_light_names)
    }

    tally: collections.Counter = collections.Counter()
    for sess in sorted(plan["sessions"], key=lambda s: (s["source"], s["night"], s["name"])):
        names = [os.path.basename(r["relpath"]) for r in sess["lights"]]
        if not names and sess.get("library_path"):
            names = intake.library_light_names(sess)
        light_angles = intake_scan.name_angles(names)
        by_night: dict = collections.defaultdict(list)
        for rec in sess["flats"]:
            by_night[rec["night"]].append(os.path.basename(rec["relpath"]))
        for night, flat_names in sorted(by_night.items()):
            flat_angles = intake_scan.name_angles(flat_names)
            finding = findings.get((sess["name"], night))
            if finding:
                bits = [f"{finding['empty']} flats empty"] if finding["empty"] else []
                bits += [f"{n} flats at {a:g}°" for a, n in sorted(finding["off"].items())]
                bits += [f"lights at {a:g}° have no flats" for a in finding["uncovered"]]
                verdict = "CHECK: " + ", ".join(bits)
            elif all(a is None for a in flat_angles):
                verdict = "no angle on lights or flats"
            else:
                verdict = "match"
            tally[verdict.split(":")[0]] += 1
            if args.problems and not finding:
                continue
            print(
                f"{sess['source']:<8} {sess['name']:<50} flats of {night}  "
                f"lights {len(names):>4} @ {angle_range(light_angles):<16} "
                f"flats {len(flat_names):>4} @ {angle_range(flat_angles):<16} {verdict}"
            )
    print("\n" + " · ".join(f"{label}: {count}" for label, count in sorted(tally.items())))


if __name__ == "__main__":
    main()
