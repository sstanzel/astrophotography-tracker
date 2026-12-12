#!/usr/bin/env python3
"""What does the tracker make of this file or folder?

Read-only troubleshooting lookup. Point it at one frame, or a folder of them,
anywhere in the pipeline, and it reports what each stage thinks:

  name    which filename grammar matched (or that none did, and why), and
          what was read from the name: type, target, exposure, gain,
          temperature, rotator angle, capture time and civil night
  plan    (import area) what `intake.py` would do with it and why: which
          session, copy / already imported / already in library / held, or
          ignored, quarantined, unmapped, unattached, reported-only
  ledger  whether intake ever imported it: run, when, where it was staged,
          and where that copy is now
  origin  (staging or library) the import-area file it was copied from

    python3 tools/where.py "<file>"             # one file, full detail
    python3 tools/where.py "<folder>"           # a folder, grouped by outcome
    python3 tools/where.py "<folder>" --verbose # ...listing the files in each group

It builds the same plan `intake.py` prints (no night filter), so it takes as
long as a plan and has the plan's one side effect: an import run recorded as
still running is relabelled interrupted. Do not run it during an --apply.

Written 2026-12-11. The questions it answers came up repeatedly: "are these
old Autorun lights being checked?", "why is this night not in the plan?".
"""

from __future__ import annotations

import argparse
import collections
import os
import sys

TRACKER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [TRACKER, os.path.join(TRACKER, "internal")]

import astro_config  # noqa: E402
import fits_parser  # noqa: E402
import intake  # noqa: E402
import intake_scan  # noqa: E402
from angle import session_folder  # noqa: E402
from retarget import classify_location  # noqa: E402

# Why a file the scan set aside never reaches the plan, in plain words.
SCAN_OUTCOMES = {
    "junk": "junk — OS litter or a duplicate log, never copied",
    "ignored": "ignored — not a frame or a recognised log",
    "non_science": "left at source — a snapshot/preview, never copied",
}
DECISIONS = {
    "copy": "copy",
    "skip": "already imported (in the ledger)",
    "already": "already in the library",
    "hold": "held",
}


# ==========================================================================
# The filename
# ==========================================================================
def describe_name(name: str) -> str:
    """One line on what the filename grammars read from a name."""
    if not name.lower().endswith(intake_scan.FITS_EXTS):
        return "not a FITS file — no grammar applies"
    if fits_parser.is_non_science(name):
        return "a snapshot/preview name — deliberately not parsed as a frame"
    m = fits_parser.parse(name)
    if m is None:
        return "NO GRAMMAR MATCHES — intake cannot use this name (see rename.py)"
    safe = fits_parser.safe
    parts = [fits_parser.frame_kind(m), intake_scan.GRAMMAR_NAMES.get(m.re, "?")]
    if fits_parser.is_marked_bad(name):
        parts.insert(0, "marked BAD_ in NINA (a rejected frame)")
    if "target" in m.re.groupindex:
        target = safe(m, "target", "")
        parts.append(f'target "{target}"' if target else "target EMPTY")
    parts.append(f"{m.group('exp')}{safe(m, 'unit', 's')}")
    parts.append(f"camera {safe(m, 'cam', '?')}")
    parts.append(f"gain {safe(m, 'gain', '?')}")
    parts.append(f"{safe(m, 'temp', '?')}C")
    parts.append(f"angle {safe(m, 'rot', '') or 'none'}")
    ts = intake_scan.frame_timestamp(m)
    if ts is None:
        parts.append("timestamp is not a real calendar time")
    else:
        parts.append(f"shot {ts:%Y-%m-%d %H:%M:%S} device-local")
        parts.append(f"civil night {intake_scan.civil_night(ts)}")
    return " · ".join(parts)


# ==========================================================================
# The plan (import area)
# ==========================================================================
def plan_outcomes(scans: dict, ctx: dict) -> dict[tuple[str, str], str]:
    """(source id, relpath) → what the plan does with the file, for every scanned file."""
    out: dict[tuple[str, str], str] = {}
    for sid, scan in scans.items():
        for bucket, text in SCAN_OUTCOMES.items():
            for rec in scan.get(bucket, []):
                out[(sid, rec["relpath"])] = text
        for rec in scan.get("quarantine", []):
            out[(sid, rec["relpath"])] = f"quarantine — {rec.get('reason', '?')}"

    plan = ctx["plan"]
    for sess in plan["sessions"] + plan.get("cal_sets", []):
        sid = sess["source"]
        note = f" — {sess['status_note']}" if sess.get("status_note") else ""
        if sess.get("files"):
            for f in sess["files"]:
                detail = f" ({f['note']})" if f["note"] else ""
                out[(sid, f["rec"]["relpath"])] = (
                    f"{sess['name']}: {DECISIONS[f['decision']]}{detail} → {f['dest_rel']}"
                )
            continue
        status = {
            "ignored": "ignored by an [[ignore]] block in intake.toml",
            "already": "nothing to copy",
        }.get(sess.get("status"), sess.get("status", "?"))
        records = sess.get("records") or (
            sess["lights"] + sess["flats"] + sess["darkflats"] + sess["logs"]
        )
        for rec in records:
            out[(sid, rec["relpath"])] = f"{sess['name']}: {status}{note}"
    for entry in plan.get("cal_reported", []):
        for rec in entry["records"]:
            out[(entry["source"], rec["relpath"])] = (
                f"calibration, reported only — {entry['reason']}"
            )
    for rec in plan["quarantine"]:
        out[(rec.get("source", "?"), rec["relpath"])] = f"quarantine — {rec.get('reason', '?')}"
    for group in plan["unmapped"]:
        for rec in group["records"]:
            out[(group["source"], rec["relpath"])] = (
                f"unmapped — no [[rig]] in intake.toml covers camera {group['cam']!r}"
            )
    for rec in plan["unattached"]:
        out[(rec.get("source", "?"), rec["relpath"])] = f"unattached — {rec.get('reason', '?')}"
    return out


def build_plan(cfg: dict, source: dict) -> tuple[dict, dict]:
    """Scan one source and run intake's decisions over it, with no filters."""
    scans = {source["id"]: intake_scan.scan_source(source, cfg["settings"])}
    args = argparse.Namespace(since=None, night=[], reimport=False)
    return scans, intake.decide(cfg, args, scans)


# ==========================================================================
# The ledger
# ==========================================================================
def ledger_lines(con, lib_index: dict, staging: str | None, where: str, params: tuple) -> list[str]:
    """One line per ledger row matching a WHERE clause: the import and its copy's fate."""
    lines = []
    query = (
        "SELECT run_id, source_id, relpath, session, dest_relpath, status, copied_utc "
        f"FROM files WHERE {where} ORDER BY file_id"
    )
    for run_id, sid, relpath, session, dest_rel, status, copied in con.execute(query, params):
        staged = os.path.join(staging, dest_rel) if staging else None
        filed = intake._filed_path(lib_index, session, dest_rel)
        if staged and os.path.exists(staged):
            now = f"in staging: {staged}"
        elif filed and os.path.exists(filed):
            now = f"filed: {filed}"
        else:
            now = "copy not found in staging or any mounted library"
        lines.append(
            f"run {run_id}, {status} {copied} — from [{sid}] {relpath} → {dest_rel} · now {now}"
        )
    return lines


# ==========================================================================
# One file
# ==========================================================================
def investigate(path: str, world: dict) -> dict:
    """Everything known about one file: {'name', 'plan', 'ledger', 'origin', 'where'}."""
    cfg, staging, con = world["cfg"], world["staging"], world["con"]
    location = classify_location(os.path.dirname(path), cfg, staging, world["libraries"])
    info = {"where": location["label"], "name": describe_name(os.path.basename(path))}
    if location["kind"] == "source":
        source = location["source"]
        if source["id"] not in world["plans"]:
            scans, ctx = build_plan(cfg, source)
            world["plans"][source["id"]] = plan_outcomes(scans, ctx)
        relpath = os.path.relpath(path, source["path"])
        info["plan"] = world["plans"][source["id"]].get(
            (source["id"], relpath), "not seen by the scan (inside a pruned folder?)"
        )
        info["ledger"] = ledger_lines(
            con, world["lib_index"], staging, "source_id=? AND relpath=?", (source["id"], relpath)
        ) or ["never imported by intake (no ledger row)"]
    elif location["kind"] in ("staging", "library"):
        session = session_folder(os.path.dirname(path))
        root = staging if location["kind"] == "staging" else None
        if session and location["kind"] == "library":
            root = os.path.dirname(session)  # ledger paths are "<session>/<inner path>"
        if root:
            dest_rel = os.path.relpath(path, root).replace(os.sep, "/")
            info["origin"] = ledger_lines(
                con, world["lib_index"], staging, "dest_relpath=?", (dest_rel,)
            ) or ["no ledger row — filed by hand, or imported before intake existed"]
        info["session"] = os.path.basename(session) if session else "not inside a session folder"
    return info


def outcome_key(info: dict) -> str:
    """The grouping line for folder mode: the most decisive thing known about the file."""
    if "plan" in info:
        text = info["plan"].split(" → ")[0]
        return text.split(" (")[0] if ": " in text and " (" in text else text
    if "NO GRAMMAR" in info["name"] or "not a FITS" in info["name"]:
        return info["name"]
    imported = "origin" in info and not info["origin"][0].startswith("no ledger row")
    return f"{info.get('session', '?')}: {'imported by intake' if imported else 'no ledger row'}"


def print_file(path: str, info: dict) -> None:
    """Full detail for one file."""
    print(f"\n{path}")
    print(f"  where   : {info['where']}")
    print(f"  name    : {info['name']}")
    if "session" in info:
        print(f"  session : {info['session']}")
    if "plan" in info:
        print(f"  plan    : {info['plan']}")
    for label in ("ledger", "origin"):
        for line in info.get(label, []):
            print(f"  {label:<8}: {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", help="a frame file, or a folder of them")
    parser.add_argument("--verbose", action="store_true", help="folder mode: list every file")
    parser.add_argument(
        "--config", default=astro_config.org_path("intake.toml"), help="intake config file"
    )
    args = parser.parse_args()

    path = os.path.abspath(args.path)
    if not os.path.exists(path):
        raise SystemExit(f"not found: {path}")
    cfg = intake.load_intake_config(args.config)
    ledger_path = intake.resolve_ledger(cfg["settings"])
    world = {
        "cfg": cfg,
        "staging": intake.resolve_staging(cfg["settings"]),
        "libraries": astro_config.load_libraries(),
        "lib_index": intake.build_library_index(),
        "con": intake.intake_ledger.open_ledger(ledger_path),
        "plans": {},
    }
    unmounted = intake.unmounted_labels(world["lib_index"])
    if unmounted:
        print(f"note: not mounted, so invisible here: {', '.join(unmounted)}")

    if os.path.isfile(path):
        print_file(path, investigate(path, world))
        return

    groups: dict[str, list[str]] = collections.defaultdict(list)
    where = ""
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames.sort()
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            info = investigate(os.path.join(dirpath, name), world)
            where = info["where"]
            groups[outcome_key(info)].append(os.path.relpath(os.path.join(dirpath, name), path))
    print(f"\n{path}")
    print(f"  where   : {where or 'no files'}")
    for key, files in sorted(groups.items()):
        print(f"  {len(files):>5} file(s) — {key}")
        for rel in files if args.verbose else []:
            print(f"          {rel}")
    if groups and not args.verbose:
        print("\nrun it on one file for full detail, or add --verbose to list the files.")


if __name__ == "__main__":
    main()
