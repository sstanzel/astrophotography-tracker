#!/usr/bin/env python3
"""retarget.py — set or change the target name written into light-frame files.

The frame files are the truth about what was shot; when the capture software
wrote no target (NINA's $$TARGETNAME$$ placeholder, a sequence started before
the target was set) or the wrong one, fix the files and every later step
(intake, preflight, scan) reads the corrected name. Nothing but the target
token changes; the timestamp, camera, gain and every other token stay
byte-identical, so library dedupe still recognizes the frames.

  python3 retarget.py "<folder>" --target "M 12"                      # preview: blank targets only
  python3 retarget.py "<folder>" --target "M 12" --apply
  python3 retarget.py "<folder>" --from "M_12 adjacent" --target "M 12" --apply   # reassign
  python3 retarget.py "<folder>" --all --target "M 106 adjacent" --apply         # every light
  python3 retarget.py "<one frame file>" --target "M 106 adjacent" --apply       # just that frame

Which frames: light frames anywhere under <folder> (a file path names just
that frame) whose target token is
blank (default), equals --from (spaces and underscores interchangeable, case
ignored), or every light with --all. Flats, darks, bias, snapshots and files
no grammar recognizes are never touched and are counted in the preview.

Where <folder> may be: a dump folder under the import area (the usual case
— the quarantine block of the intake plan names them), or a staged session
in `_sessions to organize` (the session folder is renamed too). A session
already filed in a library is refused: that move spans target folders and
tracker.db and is not built (docs/BACKLOG.md).

Refused, touching nothing: a target not in the registry (the message names
the folder to create), a renamed file whose name would not parse back to the
same frame, or a destination name that already exists.

The ledger follows the rename: a source file already imported keeps its row
(relpath updated), so the next plan still reports it `already copied` or
`already in library` instead of planning a second copy. Every --apply action
is appended to _organization/dev/actions.log.

The plate-solve workflow for a blank target is in docs/IMPORTING.md,
"A light with no target name".
"""

from __future__ import annotations

import argparse
import collections
import os
import sqlite3
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "internal"))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
import intake_ledger  # noqa: E402
import intake_scan  # noqa: E402
from intake import (  # noqa: E402
    load_intake_config,
    load_registry_vocab,
    registry_folder_hint,
    resolve_ledger,
    resolve_staging,
    similar_registry_targets,
)
from scan import ADJACENT_SUFFIX, SESSION_RE  # noqa: E402

# How many renames the preview prints in full before switching to a count —
# every line of one run carries the identical token change, so a sample
# plus a count reads faster than a 60-line list (--verbose prints all).
PREVIEW_SAMPLE = 5
BLANK = ""  # the "no target" token as the grammars parse it


# ==========================================================================
# Pure helpers
# ==========================================================================
def normalize_token(token: str) -> str:
    """Comparison form of a target token: spaces = underscores, case ignored."""
    return token.strip().replace(" ", "_").lower()


def target_id(token: str) -> str:
    """The session-name form of a target token ("M 12 adjacent" → "M_12_adjacent")."""
    return token.strip().replace(" ", "_")


def registry_base(token: str) -> str:
    """The registry lookup key: the id without the adjacent suffix."""
    tid = target_id(token)
    if tid.lower().endswith(ADJACENT_SUFFIX):
        tid = tid[: -len(ADJACENT_SUFFIX)]
    return tid


def validate_target(token: str) -> str | None:
    """A reason the new target token is unusable in a filename, or None."""
    if not token.strip():
        return "the new target is empty"
    if token != token.strip():
        return "the new target has leading/trailing whitespace"
    if any(ch in token for ch in "/\\:$"):
        return "the new target contains a path separator or '$'"
    return None


def light_target(filename: str) -> tuple[object, str] | None:
    """(match, target token) when the file is a light frame with a target group, else None."""
    if fits_parser.is_non_science(filename):
        return None
    m = fits_parser.parse(filename)
    if m is None or fits_parser.frame_kind(m) != "light":
        return None
    if "target" not in m.groupdict():
        return None
    return m, (m.group("target") or "")


def retargeted_name(filename: str, new_target: str) -> str:
    """The filename with only its target token replaced.

    The target group's span is substituted and the result is parsed again:
    it must match the SAME grammar with the new target and every other
    token unchanged, or the rename is refused — a token that happens to
    collide with the grammar ("300s") would otherwise corrupt the frame's
    identity.

    Raises:
        ValueError: when the file is not a light with a target group, or the
            new name does not round-trip.
    """
    parsed = light_target(filename)
    if parsed is None:
        raise ValueError(f"not a light frame with a target token: {filename}")
    m, _old = parsed
    new_name = filename[: m.start("target")] + new_target + filename[m.end("target") :]
    check = fits_parser.parse(new_name)
    if check is None or check.re is not m.re:
        raise ValueError(f"renamed file would not parse as the same grammar: {new_name}")
    before = {k: v for k, v in m.groupdict().items() if k != "target"}
    after = {k: v for k, v in check.groupdict().items() if k != "target"}
    if before != after or (check.group("target") or "") != new_target:
        raise ValueError(f"renamed file would change more than the target: {new_name}")
    return new_name


def wants_rename(token: str, from_token: str | None, all_lights: bool) -> bool:
    """The selection rule: blank only (default), equal to --from, or every light."""
    if all_lights:
        return True
    if from_token is None:
        return token == BLANK
    return normalize_token(token) == normalize_token(from_token)


def retargeted_session_name(session_name: str, new_target: str) -> str | None:
    """A staged session folder's new name, or None when it is not a session folder.

    The adjacent suffix is a property of the rig, not the target: a folder
    that carried it keeps it unless the new token already ends with it.
    """
    m = SESSION_RE.match(session_name)
    if not m:
        return None
    old_id = m.group("target")
    new_id = target_id(new_target)
    if old_id.lower().endswith(ADJACENT_SUFFIX) and not new_id.lower().endswith(ADJACENT_SUFFIX):
        new_id += ADJACENT_SUFFIX
    return f"{new_id} {m.group('scope')} {m.group('sensor')} {m.group('date')}"


# ==========================================================================
# Where the folder lives
# ==========================================================================
def _under(path: str, root: str) -> bool:
    path, root = os.path.abspath(path), os.path.abspath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def classify_location(folder: str, cfg: dict, staging: str | None, libraries: list[dict]) -> dict:
    """Which part of the pipeline a folder belongs to.

    Returns:
        {'kind': 'source'|'staging'|'library'|'elsewhere', 'source': dict|None,
         'label': str}
    """
    for src in cfg["sources"]:
        if _under(folder, src["path"]):
            return {"kind": "source", "source": src, "label": f"import area ({src['id']})"}
    if staging and _under(folder, staging):
        return {"kind": "staging", "source": None, "label": "staging"}
    for lib in libraries:
        if _under(folder, lib["path"]):
            return {"kind": "library", "source": None, "label": f"library ({lib['label']})"}
    return {"kind": "elsewhere", "source": None, "label": "outside the import area and staging"}


# ==========================================================================
# Decide
# ==========================================================================
def survey(
    folder: str, from_token: str | None, all_lights: bool, new_target: str, only: str | None = None
) -> dict:
    """Walk the folder and sort every file into rename / left alone / refused.

    `only` restricts the walk to one basename (the single-file form).

    Returns:
        {'renames': [(dir, old, new)], 'left': Counter(label → n),
         'problems': [str], 'first_light': match|None}
    """
    renames: list[tuple[str, str, str]] = []
    left: collections.Counter = collections.Counter()
    problems: list[str] = []
    first_light = None
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            if only is not None and name != only:
                continue
            if name.startswith(".") or not name.lower().endswith(intake_scan.FITS_EXTS):
                continue
            if fits_parser.is_non_science(name):
                left["snapshots/previews"] += 1
                continue
            m = fits_parser.parse(name)
            if m is None:
                left["no grammar matched"] += 1
                continue
            kind = fits_parser.frame_kind(m)
            if kind != "light":
                left[f"{kind} frames"] += 1
                continue
            token = m.group("target") or ""
            if token == new_target:
                left[f"lights already named {token!r}"] += 1
                continue
            if not wants_rename(token, from_token, all_lights):
                left[f"lights named {token!r}"] += 1
                continue
            if first_light is None:
                first_light = m
            try:
                new_name = retargeted_name(name, new_target)
            except ValueError as exc:
                problems.append(str(exc))
                continue
            if os.path.exists(os.path.join(dirpath, new_name)):
                problems.append(f"destination already exists: {os.path.join(dirpath, new_name)}")
                continue
            renames.append((dirpath, name, new_name))
    targets = collections.Counter(os.path.join(d, n) for d, _o, n in renames)
    for path, count in targets.items():
        if count > 1:
            problems.append(f"{count} files would collide on {path}")
    return {"renames": renames, "left": left, "problems": problems, "first_light": first_light}


def nothing_to_do(args: argparse.Namespace, only: str | None, left: collections.Counter) -> str:
    """The refusal line when the selection matched no light frame."""
    if only is not None:
        if any(label.startswith("lights already named") for label in left):
            return f"nothing to do: this frame is already named {args.target!r}"
        return "nothing to do: this file is not a light frame"
    if args.all:
        what = "no light frames"
    elif args.from_token:
        what = f"no lights named {args.from_token!r}"
    else:
        what = "no blank-target lights"
    return f"nothing to do: {what} under this folder"


def registry_check(new_target: str, vocab: dict) -> tuple[str | None, str | None]:
    """(destination registry folder, refusal line) for the new target."""
    base = registry_base(new_target)
    dest = vocab["targets"].get(base)
    if dest:
        return dest, None
    similar = similar_registry_targets(base, vocab["targets"])
    line = f"target {base!r} is not in the registry — "
    if similar:
        line += f"did you mean {similar[0]!r}? Otherwise {registry_folder_hint(base)}"
    else:
        line += registry_folder_hint(base)
    return None, line


def adjacent_note(location: dict, cfg: dict, first_light, new_target: str) -> str | None:
    """Explain the rig-driven suffix when the folder's rig is an adjacent one."""
    if location["kind"] != "source" or first_light is None:
        return None
    ts = intake_scan.frame_timestamp(first_light)
    if ts is None:
        return None
    cam = fits_parser.safe(first_light, "cam", "?")
    rig, _rule = intake_scan.resolve_rig(
        cfg["rigs"], location["source"]["id"], cam, intake_scan.civil_night(ts)
    )
    if rig is None or not rig["adjacent"]:
        return None
    sid = intake_scan.session_folder_name(new_target, rig, intake_scan.civil_night(ts))
    return (
        f"rig {rig['scope']} {rig['sensor']} is marked adjacent = true in intake.toml, so the "
        f"session will be named like {sid.split(' ')[0]!r} whatever the frames say; drop the "
        f"suffix by changing the rig entry, not the files"
    )


def ledger_rows(con: sqlite3.Connection, location: dict, folder: str, renames: list) -> list:
    """Ledger rows that must follow the rename: [(file_id, column, old, new)]."""
    rows: list[tuple[int, str, str, str]] = []
    if location["kind"] == "source":
        root = location["source"]["path"]
        column, source_filter = "relpath", "source_id=? AND "
        params: tuple = (location["source"]["id"],)
    elif location["kind"] == "staging":
        root, column, source_filter, params = location["staging_root"], "dest_relpath", "", ()
    else:
        return rows
    for dirpath, old, new in renames:
        old_rel = os.path.relpath(os.path.join(dirpath, old), root)
        new_rel = os.path.relpath(os.path.join(dirpath, new), root)
        for (file_id,) in con.execute(
            f"SELECT file_id FROM files WHERE {source_filter}{column}=? AND status='copied'",
            params + (old_rel,),
        ):
            rows.append((file_id, column, old_rel, new_rel))
    return rows


def decide(folder: str, args: argparse.Namespace) -> dict:
    """Everything the preview shows and --apply performs for one folder."""
    info: dict = {"folder": folder, "refusals": [], "notes": [], "session_rename": None}
    only = None
    if os.path.isfile(folder):  # single-file form: act on that one frame only
        folder, only = os.path.dirname(folder), os.path.basename(folder)
        info["folder"], info["only"] = folder, only
    if not os.path.isdir(folder):
        info["refusals"].append("folder not found")
        return info
    problem = validate_target(args.target)
    if problem:
        info["refusals"].append(problem)
        return info

    cfg = load_intake_config(args.config)
    staging = resolve_staging(cfg["settings"])
    libraries = astro_config.load_libraries()
    location = classify_location(folder, cfg, staging, libraries)
    location["staging_root"] = staging
    info["location"] = location
    if location["kind"] == "library":
        info["refusals"].append(
            "this session is already filed in a library — retargeting a filed session "
            "(move between target folders + tracker.db) is not built; see docs/BACKLOG.md"
        )
        return info

    dest, refusal = registry_check(args.target, load_registry_vocab())
    info["dest"] = dest
    if refusal:
        info["refusals"].append(refusal)

    # A named file is the selection; the blank-only default is for folders.
    sv = survey(folder, args.from_token, args.all or only is not None, args.target, only)
    info.update(sv)
    info["refusals"].extend(sv["problems"])
    if not sv["renames"] and not sv["problems"]:
        info["refusals"].append(nothing_to_do(args, only, sv["left"]))

    if location["kind"] == "staging" and only is None:
        new_name = retargeted_session_name(os.path.basename(folder), args.target)
        if new_name and new_name != os.path.basename(folder):
            new_path = os.path.join(os.path.dirname(folder), new_name)
            if os.path.exists(new_path):
                info["refusals"].append(f"a staged folder already has the new name: {new_name}")
            info["session_rename"] = (folder, new_path)

    note = adjacent_note(location, cfg, sv["first_light"], args.target)
    if note:
        info["notes"].append(note)

    info["ledger_path"] = resolve_ledger(cfg["settings"])
    info["ledger_rows"] = []
    if os.path.exists(info["ledger_path"]) and sv["renames"]:
        con = intake_ledger.open_ledger(info["ledger_path"])
        try:
            info["ledger_rows"] = ledger_rows(con, location, folder, sv["renames"])
        finally:
            con.close()
    return info


# ==========================================================================
# Render / apply
# ==========================================================================
def render(info: dict, args: argparse.Namespace) -> None:
    print(f"\n{info['folder']}")
    loc = info.get("location")
    if loc:
        print(f"  where      : {loc['label']}")
    if info.get("only"):
        print(f"  only       : {info['only']}")
    if info.get("dest"):
        print(f"  target     : {args.target!r} → registry folder {info['dest']}/")
    renames = info.get("renames", [])
    if renames:
        shown = (
            renames
            if (args.verbose or len(renames) <= PREVIEW_SAMPLE)
            else renames[:PREVIEW_SAMPLE]
        )
        print(f"  rename     : {len(renames)} light frame(s)")
        for dirpath, old, new in shown:
            rel = os.path.relpath(dirpath, info["folder"])
            prefix = "" if rel == "." else rel + "/"
            print(f"    {prefix}{old}")
            print(f"      → {prefix}{new}")
        if len(shown) < len(renames):
            print(
                f"    … and {len(renames) - len(shown)} more with the same change (--verbose lists all)"
            )
    for label, n in sorted(info.get("left", {}).items()):
        print(f"  left alone : {n} {label}")
    if info.get("session_rename"):
        old, new = info["session_rename"]
        print(f"  session    : {os.path.basename(old)}\n      → {os.path.basename(new)}")
    rows = info.get("ledger_rows", [])
    if rows:
        print(f"  ledger     : {len(rows)} row(s) already imported — their paths follow the rename")
    for note in info.get("notes", []):
        print(f"  note       : {note}")
    for line in info.get("refusals", []):
        print(f"  REFUSED    : {line}")


def apply_one(info: dict) -> list[str]:
    """Perform one folder's renames; returns the action-log lines."""
    log: list[str] = []
    for dirpath, old, new in info["renames"]:
        src, dst = os.path.join(dirpath, old), os.path.join(dirpath, new)
        os.rename(src, dst)
        log.append(f"rename {src} → {dst}")
    if info.get("session_rename"):
        old, new = info["session_rename"]
        os.rename(old, new)
        log.append(f"rename {old} → {new}")
    rows = info.get("ledger_rows", [])
    if rows:
        con = intake_ledger.open_ledger(info["ledger_path"])
        try:
            for file_id, column, _old_rel, new_rel in rows:
                con.execute(f"UPDATE files SET {column}=? WHERE file_id=?", (new_rel, file_id))
            if info.get("session_rename"):
                old_name = os.path.basename(info["session_rename"][0])
                new_name = os.path.basename(info["session_rename"][1])
                con.execute(
                    "UPDATE files SET session=?, dest_relpath=replace(dest_relpath, ?, ?)"
                    " WHERE session=?",
                    (new_name, old_name + "/", new_name + "/", old_name),
                )
            con.commit()
        finally:
            con.close()
        log.append(f"ledger {info['ledger_path']}: {len(rows)} row(s) re-pathed")
    return log


def main() -> None:
    """CLI entry point."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "folder", help="a dump folder in the import area, a staged session, or one frame file"
    )
    ap.add_argument("--target", required=True, help='the target name to write, e.g. "M 12"')
    ap.add_argument(
        "--from",
        dest="from_token",
        default=None,
        help="rename only lights carrying this target (default: blank targets only)",
    )
    ap.add_argument("--all", action="store_true", help="rename every light under the folder")
    ap.add_argument("--apply", action="store_true", help="perform the renames (default: preview)")
    ap.add_argument("--verbose", action="store_true", help="list every rename in the preview")
    ap.add_argument(
        "--config",
        default=astro_config.org_path("intake.toml"),
        help="intake config file (default: _organization/intake.toml)",
    )
    args = ap.parse_args()
    if args.all and args.from_token is not None:
        ap.error("--all and --from are exclusive")

    info = decide(os.path.abspath(args.folder), args)
    render(info, args)
    if info["refusals"]:
        print("\nrefused — nothing was renamed.")
        sys.exit(1)
    if not args.apply:
        print("\npreview only — nothing was renamed. Add --apply to rename.")
        return
    log_lines = apply_one(info)
    astro_config.log_actions("retarget", log_lines)
    print(f"\nrenamed {len(info['renames'])} light frame(s). Next: python3 intake.py")


if __name__ == "__main__":
    main()
