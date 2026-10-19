#!/usr/bin/env python3
"""redate.py — rename a session folder to its night-of (civil night) date.

Sessions hand-filed before the 2026-07-24 civil-night decision can carry the
MORNING's calendar date when every light was captured after midnight. The
audit flags them as NIGHT_OF_DATE; this script fixes one or all of them:

  python3 redate.py                                  # list every misdated session (preview)
  python3 redate.py "M_63 HAC125DX ASI585MCPro 2026-06-06"        # preview one
  python3 redate.py "M_63 HAC125DX ASI585MCPro 2026-06-06" --sweep --apply
  python3 redate.py --all --apply                    # fix every listed session

Per session, --apply does, in order:
  1. (--sweep only) empties PI Process/ + PI Magic/ — refused when a keeper
     (master or .psd) is not yet in Results (run promote.py first).
     Without --sweep a session whose working folders hold files is refused:
     PI Magic manifests embed the old absolute path and would be left stale.
  2. renames every entry (top level and inside Results) whose name contains
     the old session name — notes.toml, the Results folder, the .pxiproject,
     exported TIFFs. Flat folders keep their own date (flats are dated by
     when they were shot, which may genuinely be the next calendar day).
  3. renames the session folder itself.
  4. blanks the auto-filled [sky] and [weather] values in notes.toml so the
     next refresh.py recomputes them for the corrected night.
  5. rewrites the old name inside every OTHER notes.toml that mentions it —
     a hand `[calibration] flats = "<host session>"` pointer would otherwise
     dangle (the tracker-stamped flats_match lines are refreshed anyway).
  6. updates tracker.db in place (sessions.session_date / folder_path and
     frames.file_path) so the next scan upserts the same row — no vanished
     row, no forget.py step.

The new date is the modal civil night of the session's lights in tracker.db
(the audit's rule), cross-checked against the frame names on disk when they
parse. Any disagreement, an existing folder or DB row at the new name, or a
missing library mount refuses that session and touches nothing.

Every --apply action is appended to _organization/dev/actions.log.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import os
import re
import sqlite3
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "internal"))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
from audit import CIVIL_NOON_HOUR, check_night_of_date  # noqa: E402
from promote import find_keepers, results_dir_for  # noqa: E402
from sweep import WORKING_FOLDERS, empty_folder  # noqa: E402

DEFAULT_DB = os.path.join(_HERE, "tracker.db")
# Session folder grammar: <Target_id> <Scope> <Sensor> <YYYY-MM-DD>.
SESSION_RE = re.compile(r"^(?P<stem>\S+ \S+ \S+) (?P<date>\d{4}-\d{2}-\d{2})$")
# notes.toml sections whose values derive from the session date.
DATE_DERIVED_SECTIONS = ("sky", "weather")
# Keys inside those sections that are NOT date-derived and must survive.
KEEP_KEYS = {"source", "seeing", "transparency"}


# ==========================================================================
# Pure helpers (tested)
# ==========================================================================
def civil_night(captured: dt.datetime) -> dt.date:
    """The civil night a capture time belongs to: noon-to-noon, dated by the evening."""
    if captured.hour < CIVIL_NOON_HOUR:
        return captured.date() - dt.timedelta(days=1)
    return captured.date()


def modal_night(times: list[dt.datetime]) -> dt.date | None:
    """The civil night most of the given capture times fall on, or None when empty."""
    if not times:
        return None
    counts = collections.Counter(civil_night(t) for t in times)
    return counts.most_common(1)[0][0]


def redated_name(session_name: str, new_date: dt.date) -> str:
    """The session folder name with its trailing date replaced.

    Raises:
        ValueError: when the name does not follow the 4-token session grammar.
    """
    m = SESSION_RE.match(session_name)
    if not m:
        raise ValueError(f"not a session folder name: {session_name!r}")
    return f"{m.group('stem')} {new_date.isoformat()}"


def frame_time_from_name(filename: str) -> dt.datetime | None:
    """Capture time parsed from an ASIAir or NINA frame name, or None."""
    m = fits_parser.parse(filename)
    if not m:
        return None
    groups = m.groupdict()
    if groups.get("dt"):
        return dt.datetime.strptime(groups["dt"], "%Y%m%d-%H%M%S")
    if groups.get("date") and groups.get("time"):
        return dt.datetime.strptime(f"{groups['date']} {groups['time']}", "%Y-%m-%d %H-%M-%S")
    return None


def plan_renames(session_path: str, old_name: str, new_name: str) -> list[tuple[str, str]]:
    """(old_path, new_path) pairs for every date-bearing entry, deepest first.

    Covers the top level of the session and the inside of its Results folder;
    only entries whose name contains the full old session name qualify, so
    Flat folders (which carry their own shoot date) are left alone. The
    session folder itself is the last pair.
    """
    pairs: list[tuple[str, str]] = []
    results = results_dir_for(session_path)
    if os.path.isdir(results):
        for entry in sorted(os.listdir(results)):
            if old_name in entry:
                pairs.append(
                    (
                        os.path.join(results, entry),
                        os.path.join(results, entry.replace(old_name, new_name)),
                    )
                )
    for entry in sorted(os.listdir(session_path)):
        if old_name in entry:
            pairs.append(
                (
                    os.path.join(session_path, entry),
                    os.path.join(session_path, entry.replace(old_name, new_name)),
                )
            )
    parent = os.path.dirname(session_path)
    pairs.append((session_path, os.path.join(parent, new_name)))
    return pairs


def blank_date_derived(text: str) -> tuple[str, list[str]]:
    """Blank the auto-filled values in notes.toml's [sky] and [weather] sections.

    Mirrors populate_notes.apply_updates, which only writes into fields whose
    value is "" — so blanking is what makes the next refresh recompute them.
    Trailing comments are kept. Returns (new_text, [section.key, ...]).
    """
    out: list[str] = []
    blanked: list[str] = []
    section = None
    for line in text.splitlines(keepends=True):
        sm = re.match(r"\s*\[(\w+)\]", line)
        if sm:
            section = sm.group(1)
            out.append(line)
            continue
        if section not in DATE_DERIVED_SECTIONS:
            out.append(line)
            continue
        fm = re.match(r'(\s*)(\w+)(\s*=\s*)(?!"")(\S.*?)(\s*#.*?)?(\r?\n?)$', line)
        if not fm or fm.group(2) in KEEP_KEYS:
            out.append(line)
            continue
        indent, key, eq, _old, comment, nl = fm.groups()
        out.append(f'{indent}{key}{eq}""{comment or ""}{nl}')
        blanked.append(f"{section}.{key}")
    return "".join(out), blanked


# ==========================================================================
# Library + DB lookups
# ==========================================================================
def mounted_libraries() -> list[dict]:
    """Configured libraries whose paths exist right now."""
    return [lib for lib in astro_config.load_libraries() if os.path.isdir(lib["path"])]


def locate(folder_rel: str, libraries: list[dict]) -> str | None:
    """Absolute path of a DB-relative session folder in the first mounted library holding it."""
    for lib in libraries:
        candidate = os.path.join(lib["path"], folder_rel)
        if os.path.isdir(candidate):
            return candidate
    return None


def load_notes_index(libraries: list[dict]) -> dict[str, str]:
    """{absolute notes.toml path: text} for every session in the mounted libraries.

    Read once per run so pointer searches don't re-walk the NAS per session.
    """
    index: dict[str, str] = {}
    for lib in libraries:
        for target in os.scandir(lib["path"]):
            if not target.is_dir() or target.name.startswith((".", "_")):
                continue
            for session in os.scandir(target.path):
                if not session.is_dir():
                    continue
                notes = os.path.join(session.path, f"{session.name} notes.toml")
                if os.path.isfile(notes):
                    with open(notes, encoding="utf-8") as fh:
                        index[notes] = fh.read()
    return index


def notes_references(index: dict[str, str], old_name: str, own_notes: str | None) -> list[str]:
    """Other sessions' notes files whose text mentions the old session name."""
    return sorted(p for p, text in index.items() if old_name in text and p != own_notes)


def db_light_times(cur: sqlite3.Cursor, session_id: int) -> list[dt.datetime]:
    """Capture times of a session's lights as recorded by the last scan."""
    times = []
    for (captured,) in cur.execute(
        "SELECT captured_at_utc FROM frames WHERE session_id=? AND frame_type='light'",
        (session_id,),
    ):
        try:
            times.append(dt.datetime.fromisoformat(captured))
        except (TypeError, ValueError):
            continue
    return times


def disk_light_times(session_path: str) -> list[dt.datetime]:
    """Capture times parsed from frame names under Light/ and Rejected/ (recursive)."""
    times = []
    for sub in ("Light", "Rejected"):
        for _root, _dirs, files in os.walk(os.path.join(session_path, sub)):
            for name in files:
                t = frame_time_from_name(name)
                if t is not None and fits_parser.frame_kind(fits_parser.parse(name)) == "light":
                    times.append(t)
    return times


def misdated_sessions(cur: sqlite3.Cursor) -> list[str]:
    """DB-relative folder paths the audit's NIGHT_OF_DATE check flags."""
    return [ref for _sev, code, ref, _msg in check_night_of_date(cur) if code == "NIGHT_OF_DATE"]


# ==========================================================================
# Per-session decision
# ==========================================================================
def decide(
    cur: sqlite3.Cursor,
    folder_rel: str,
    libraries: list[dict],
    sweep: bool,
    notes_index: dict[str, str] | None = None,
) -> dict:
    """Everything needed to redate one session, or the reason it is refused."""
    old_name = os.path.basename(folder_rel)
    info: dict = {"folder_rel": folder_rel, "old_name": old_name, "refuse": None}
    row = cur.execute(
        "SELECT session_id, target_id, scope, sensor, session_date FROM sessions WHERE folder_path=?",
        (folder_rel,),
    ).fetchone()
    if not row:
        info["refuse"] = "not in tracker.db — run refresh.py first"
        return info
    sid, target_id, scope, sensor, old_date = row
    path = locate(folder_rel, libraries)
    if not path:
        info["refuse"] = "folder not found in any mounted library"
        return info
    info.update(session_id=sid, path=path)

    db_night = modal_night(db_light_times(cur, sid))
    disk_night = modal_night(disk_light_times(path))
    if db_night is None:
        info["refuse"] = "no light frames recorded for this session"
        return info
    if disk_night is not None and disk_night != db_night:
        info["refuse"] = f"frame names on disk say {disk_night} but tracker.db says {db_night}"
        return info
    if db_night.isoformat() == old_date:
        info["refuse"] = f"already dated by night-of ({old_date})"
        return info
    try:
        new_name = redated_name(old_name, db_night)
    except ValueError as exc:
        info["refuse"] = str(exc)
        return info
    new_rel = os.path.join(os.path.dirname(folder_rel), new_name)
    info.update(new_date=db_night, new_name=new_name, new_rel=new_rel)

    if os.path.exists(os.path.join(os.path.dirname(path), new_name)):
        info["refuse"] = f"a folder named {new_name!r} already exists beside it"
        return info
    clash = cur.execute(
        "SELECT folder_path FROM sessions WHERE target_id=? AND scope=? AND sensor=? AND session_date=?",
        (target_id, scope, sensor, db_night.isoformat()),
    ).fetchone()
    if clash:
        info["refuse"] = f"tracker.db already has a session on {db_night}: {clash[0]}"
        return info

    working = {
        wf: sum(len(files) for _r, _d, files in os.walk(os.path.join(path, wf)))
        for wf in WORKING_FOLDERS
        if os.path.isdir(os.path.join(path, wf))
    }
    info["working_files"] = {wf: n for wf, n in working.items() if n}
    if info["working_files"]:
        if not sweep:
            info["refuse"] = (
                "working folders hold files ("
                + ", ".join(f"{wf} {n}" for wf, n in info["working_files"].items())
                + ") — their manifests embed the old path; re-run with --sweep"
            )
            return info
        rdir = results_dir_for(path)
        unpromoted = [
            k
            for k in find_keepers(path)
            if not os.path.exists(os.path.join(rdir, os.path.basename(k)))
        ]
        if unpromoted:
            info["refuse"] = (
                f"{len(unpromoted)} keeper(s) not yet in Results — run promote.py first"
            )
            return info

    info["renames"] = plan_renames(path, old_name, new_name)
    notes = os.path.join(path, f"{old_name} notes.toml")
    info["notes"] = notes if os.path.isfile(notes) else None
    info["references"] = notes_references(notes_index or {}, old_name, info["notes"])
    return info


# ==========================================================================
# Rendering + apply
# ==========================================================================
def render(info: dict, apply: bool) -> None:
    """Print one session's plan (or refusal)."""
    print(f"\n{info['old_name']}")
    if info["refuse"]:
        print(f"  refused: {info['refuse']}")
        return
    print(f"  → {info['new_name']}   (lights' civil night {info['new_date']})")
    for wf, n in info["working_files"].items():
        print(f"  sweep  {wf}/  ({n} files)")
    for old, new in info["renames"]:
        print(f"  rename {os.path.basename(old)}  →  {os.path.basename(new)}")
    if info["notes"]:
        print("  notes  blank [sky] + [weather] values for refresh.py to recompute")
    for ref in info["references"]:
        print(f"  notes  rewrite pointer in {os.path.basename(ref)}")
    print(
        f"  db     session {info['session_id']}: date → {info['new_date']}, paths → {info['new_rel']}"
    )


def rewrite_references(infos: list[dict]) -> list[str]:
    """Replace every ready session's old name in the notes files that point at it.

    Runs BEFORE any rename so the referencing files are still at their
    indexed paths (one of them may itself be renamed later in the run).
    """
    lines: list[str] = []
    for info in infos:
        for ref in info["references"]:
            with open(ref, encoding="utf-8") as fh:
                text = fh.read()
            with open(ref, "w", encoding="utf-8") as fh:
                fh.write(text.replace(info["old_name"], info["new_name"]))
            lines.append(f"  rewrite '{info['old_name']}' → '{info['new_name']}' in '{ref}'")
    return lines


def apply_one(con: sqlite3.Connection, info: dict) -> list[str]:
    """Perform the plan for one session; return action-log lines."""
    lines: list[str] = []
    path = info["path"]
    for wf, _n in info["working_files"].items():
        removed = empty_folder(os.path.join(path, wf))
        lines.append(f"  sweep {removed} file(s) from '{os.path.join(path, wf)}'")
    for old, new in info["renames"]:
        os.rename(old, new)
        lines.append(f"  rename '{old}' → '{new}'")
    new_path = info["renames"][-1][1]
    if info["notes"]:
        notes = os.path.join(new_path, f"{info['new_name']} notes.toml")
        with open(notes, encoding="utf-8") as fh:
            text = fh.read()
        new_text, blanked = blank_date_derived(text)
        if blanked:
            with open(notes, "w", encoding="utf-8") as fh:
                fh.write(new_text)
            lines.append(f"  blank {len(blanked)} value(s) in '{notes}'")
    con.execute(
        "UPDATE sessions SET session_date=?, folder_path=? WHERE session_id=?",
        (info["new_date"].isoformat(), info["new_rel"], info["session_id"]),
    )
    con.execute(
        "UPDATE frames SET file_path=replace(file_path, ?, ?) WHERE session_id=?",
        (info["folder_rel"], info["new_rel"], info["session_id"]),
    )
    con.commit()
    lines.append(f"  db session {info['session_id']} → {info['new_rel']}")
    return lines


def main() -> None:
    """Parse arguments and run."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "session", nargs="*", help="session folder name(s) (basename); default: list all"
    )
    ap.add_argument("--all", action="store_true", help="act on every NIGHT_OF_DATE session")
    ap.add_argument(
        "--sweep",
        action="store_true",
        help="empty PI Process/PI Magic first (keepers must be in Results)",
    )
    ap.add_argument("--apply", action="store_true", help="perform the renames (default: preview)")
    ap.add_argument("--db", default=DEFAULT_DB, help="tracker.db (default: at the tracker root)")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        raise SystemExit(f"tracker.db not found: {args.db}")
    con = sqlite3.connect(args.db)
    cur = con.cursor()
    libraries = mounted_libraries()
    if not libraries:
        raise SystemExit("no library is mounted — mount Stream and/or Peak first")

    candidates = misdated_sessions(cur)
    if args.session:
        wanted = set(args.session)
        chosen = [c for c in candidates if os.path.basename(c) in wanted]
        unknown = wanted - {os.path.basename(c) for c in chosen}
        for name in sorted(unknown):
            print(
                f"\n{name}\n  refused: not flagged NIGHT_OF_DATE by the audit (already correct, or not in tracker.db)"
            )
    elif args.all:
        chosen = candidates
    else:
        chosen = candidates
        if args.apply:
            raise SystemExit("--apply needs session name(s) or --all")

    print(f"{len(candidates)} session(s) flagged NIGHT_OF_DATE in {args.db}")
    notes_index = load_notes_index(libraries)
    infos = [decide(cur, rel, libraries, args.sweep, notes_index) for rel in chosen]
    for info in infos:
        render(info, args.apply)
    ready = [i for i in infos if not i["refuse"]]
    print(f"\n{len(ready)} ready, {len(infos) - len(ready)} refused")
    if not args.apply:
        print("preview only — nothing was changed. Add --apply to execute.")
        return
    log_lines = rewrite_references(ready)
    for line in log_lines:
        print(line)
    for info in ready:
        print(f"\napplying {info['old_name']} → {info['new_name']}")
        done = apply_one(con, info)
        for line in done:
            print(line)
        log_lines.extend([f"{info['old_name']} → {info['new_name']}"] + done)
    astro_config.log_actions("redate", log_lines)
    print(
        f"\ndone — {len(ready)} session(s) redated. Run refresh.py to re-render and refill notes."
    )


if __name__ == "__main__":
    main()
