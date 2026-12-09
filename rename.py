#!/usr/bin/env python3
"""rename.py — rebuild a frame's filename from its FITS header.

When NINA runs with the wrong profile it writes its default pattern,
`2026-10-20_22-40-37__-20.00_180.00s_0000.fits` (date, time, an empty
filter token, sensor temperature, exposure, counter), and no grammar in
`internal/fits_parser.py` recognizes it. Intake then does not see the
frames at all: they land in the plan's `ignored` count beside jpg and json
sidecars, the night has no light session, and the night's flats are hosted
on an earlier session instead. Every token the agreed NINA pattern needs is
a card in the frame's own FITS header, so the name is rebuilt from the
header and the night plans as an ordinary session afterwards.

  python3 rename.py "<folder>"            # preview
  python3 rename.py "<folder>" --apply
  python3 intake.py                       # then: re-plan

Which frames: files under <folder> (a file path names just that frame)
whose name is NINA's default pattern. A name a grammar already parses is
left alone, so a second run finds nothing to do; snapshots and previews
(by header image type) and names of any other shape are left alone and
counted in the preview.

What is written, in the rig's existing NINA v2 form:
  {IMAGETYP}_{OBJECT}_{EXPOSURE}s_Bin{X}x{Y}_{INSTRUME}_gain{GAIN}_{date}_{time}_{ROTATOR}deg_{CCD-TEMP}C__HFR_RMS_{FILTER|None}_{counter}
HFR and guiding RMS are not in the header and stay empty (the grammar
allows that); a camera without a rotator gets an empty angle (`_deg_`), a
camera without a filter wheel gets `None`, as NINA itself writes them.
The date, time, temperature and exposure in the default name are checked
against the header and a disagreement refuses that file; the rebuilt name
is parsed back to prove it is the same frame.

Where <folder> may be: a dump folder under the import area, or a staged
session. A session already filed in a library is refused — library frame
files are never renamed. A target the registry does not know is reported
(with the folder to create) but does not stop the rename: the files are
the truth about what was shot, and intake's plan repeats the hint.

The ledger follows the rename like retarget: a source file already
imported keeps its row. Every --apply action is appended to
_organization/dev/actions.log.
"""

from __future__ import annotations

import argparse
import collections
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "internal"))
import astro_config  # noqa: E402
import fits_parser  # noqa: E402
import intake_ledger  # noqa: E402
import intake_scan  # noqa: E402
from intake import load_intake_config, load_registry_vocab  # noqa: E402
from intake import resolve_ledger, resolve_staging  # noqa: E402
from retarget import apply_one, classify_location, ledger_rows, registry_check  # noqa: E402

# NINA's stock file pattern: $$DATE$$_$$TIME$$_$$FILTER$$_$$SENSORTEMP$$_$$EXPOSURETIME$$s_$$FRAMENR$$
# (the filter token is empty on a camera without a wheel, hence the "__").
NINA_DEFAULT = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})_"
    r"(?P<filter>[\w ]*)_"
    r"(?P<temp>-?[\d.]+)_"
    r"(?P<exp>[\d.]+)s_"
    r"(?P<idx>\d+)\.(?P<ext>fit|fits)$",
    re.IGNORECASE,
)

FITS_BLOCK = 2880  # bytes per FITS header block; the header ends at the END card
CARD = 80  # bytes per header card
MAX_HEADER_BLOCKS = 64  # a NINA header is 2–3 blocks; more means the file is not a plain FITS
SCIENCE_TYPES = {"LIGHT", "DARK", "FLAT", "BIAS", "DARKFLAT"}  # the NINA v2 grammar's type group
NON_SCIENCE_TYPES = {"SNAPSHOT", "PREVIEW"}
# NINA's snapshot tool stamps IMAGETYP LIGHT and OBJECT "Snapshot" (folder SNAPSHOT/).
NON_SCIENCE_OBJECTS = {"snapshot", "preview"}
TEMP_TOLERANCE_C = 0.051  # the name carries the header temperature rounded to 0.01 °C
NO_FILTER_TOKEN = "None"  # what NINA writes for $$FILTER$$ without a wheel on this rig
PREVIEW_SAMPLE = 5  # renames printed in full before the preview switches to a count


# ==========================================================================
# Pure helpers
# ==========================================================================
def read_header(path: str) -> dict[str, str | float | int]:
    """Read the primary FITS header of a file into {keyword: value}.

    Strings lose their quotes, numbers become int or float, logicals stay
    'T'/'F'. Comments are dropped. Only the cards needed for a filename are
    looked at by callers, so the parser stays deliberately small.

    Raises:
        ValueError: when no END card appears within MAX_HEADER_BLOCKS.
    """
    cards: dict[str, str | float | int] = {}
    with open(path, "rb") as fh:
        for _ in range(MAX_HEADER_BLOCKS):
            block = fh.read(FITS_BLOCK)
            if not block:
                break
            for i in range(0, len(block), CARD):
                card = block[i : i + CARD].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    return cards
                if card[8:10] != "= " or not key:
                    continue
                cards[key] = _card_value(card[10:])
    raise ValueError(f"no END card in the first {MAX_HEADER_BLOCKS} header blocks of {path}")


def _card_value(body: str) -> str | float | int:
    """The value part of a FITS card body (after '= '), typed."""
    body = body.strip()
    if body.startswith("'"):
        end = body.find("'", 1)
        while end != -1 and body[end + 1 : end + 2] == "'":  # '' is an escaped quote
            end = body.find("'", end + 2)
        return body[1:end].replace("''", "'").strip() if end != -1 else body[1:].strip()
    value = body.split("/", 1)[0].strip()
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def is_non_science_frame(cards: dict) -> bool:
    """True for a snapshot/preview: by image type, or NINA's LIGHT-with-OBJECT-Snapshot form."""
    return (
        image_type(cards) in NON_SCIENCE_TYPES
        or str(cards.get("OBJECT", "")).strip().lower() in NON_SCIENCE_OBJECTS
    )


def image_type(cards: dict) -> str:
    """The header's image type as the NINA v2 grammar spells it (DARK FLAT → DARKFLAT)."""
    return str(cards.get("IMAGETYP", "")).upper().replace(" ", "").replace("_", "")


def _date_time_tokens(cards: dict) -> tuple[str, str]:
    """('2026-10-20', '22-40-37') from DATE-LOC — the device-local time the names use."""
    stamp = str(cards.get("DATE-LOC", ""))
    if len(stamp) < 19 or stamp[10] != "T":
        raise ValueError(f"DATE-LOC missing or not ISO: {stamp!r}")
    return stamp[:10], stamp[11:19].replace(":", "-")


def rebuilt_name(default_name: str, cards: dict) -> str:
    """The NINA v2 filename for a default-pattern name, from the frame's header.

    Args:
        default_name: a basename matching NINA_DEFAULT.
        cards: the frame's primary header (read_header()).

    Returns:
        The new basename.

    Raises:
        ValueError: when the name is not the default pattern, the header lacks
            a needed card, the header disagrees with the name (a different
            frame?), the type is not a science/calibration type, or the
            rebuilt name does not parse back to the same frame.
    """
    m = NINA_DEFAULT.match(default_name)
    if m is None:
        raise ValueError(f"not NINA's default pattern: {default_name}")
    kind = image_type(cards)
    if is_non_science_frame(cards):
        raise ValueError(f"{default_name}: a snapshot/preview, not a science frame")
    if kind not in SCIENCE_TYPES:
        raise ValueError(f"{default_name}: IMAGETYP {cards.get('IMAGETYP')!r} is not a frame type")
    missing = [
        k for k in ("INSTRUME", "GAIN", "XBINNING", "YBINNING", "CCD-TEMP") if k not in cards
    ]
    exposure = cards.get("EXPOSURE", cards.get("EXPTIME"))
    if exposure is None:
        missing.append("EXPOSURE")
    if missing:
        raise ValueError(f"{default_name}: header lacks {', '.join(missing)}")

    date, time = _date_time_tokens(cards)
    if (date, time) != (m.group("date"), m.group("time")):
        raise ValueError(
            f"{default_name}: header DATE-LOC {date}_{time} differs from the name — not this frame?"
        )
    if abs(float(exposure) - float(m.group("exp"))) > 0.005:
        raise ValueError(f"{default_name}: header exposure {exposure} differs from the name")
    temp = float(cards["CCD-TEMP"])
    if abs(temp - float(m.group("temp"))) > TEMP_TOLERANCE_C:
        raise ValueError(f"{default_name}: header CCD-TEMP {temp} differs from the name")

    rot = cards.get("ROTATOR", cards.get("ROTATANG"))
    rot_token = f"{float(rot):.2f}" if rot not in (None, "") else ""
    filt = str(cards.get("FILTER") or m.group("filter") or NO_FILTER_TOKEN).strip()
    target = str(cards.get("OBJECT", "")).strip()
    new_name = (
        f"{kind}_{target}_{float(exposure):.2f}s_Bin{int(cards['XBINNING'])}x{int(cards['YBINNING'])}_"
        f"{cards['INSTRUME']}_gain{int(cards['GAIN'])}_{date}_{time}_{rot_token}deg_{temp:.2f}C__"
        f"HFR_RMS_{filt}_{m.group('idx')}.{m.group('ext')}"
    )
    _prove_round_trip(default_name, new_name, kind, target, cards, date, time)
    return new_name


def _prove_round_trip(old: str, new: str, kind: str, target: str, cards: dict, date, time) -> None:
    """The rebuilt name must parse as NINA v2 and describe the same frame."""
    check = fits_parser.parse(new)
    if check is None or check.re is not fits_parser.NINA_V2:
        raise ValueError(f"{old}: rebuilt name would not parse as NINA v2: {new}")
    got = (
        check.group("type").upper(),
        check.group("target"),
        check.group("cam"),
        int(check.group("gain")),
        check.group("date"),
        check.group("time"),
    )
    want = (kind, target, str(cards["INSTRUME"]), int(cards["GAIN"]), date, time)
    if got != want:
        raise ValueError(f"{old}: rebuilt name parses to {got}, expected {want}: {new}")


# ==========================================================================
# Decide
# ==========================================================================
def survey(folder: str, only: str | None = None) -> dict:
    """Walk the folder and sort every FITS file into rename / left alone / refused.

    Returns:
        {'renames': [(dir, old, new)], 'left': Counter(label → n),
         'problems': [str], 'targets': Counter(target → n)}
    """
    renames: list[tuple[str, str, str]] = []
    left: collections.Counter = collections.Counter()
    problems: list[str] = []
    targets: collections.Counter = collections.Counter()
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
            if fits_parser.parse(name) is not None:
                left["already named (a grammar parses them)"] += 1
                continue
            if NINA_DEFAULT.match(name) is None:
                left["not NINA's default pattern"] += 1
                continue
            try:
                cards = read_header(os.path.join(dirpath, name))
                if is_non_science_frame(cards):
                    left["snapshots/previews"] += 1
                    continue
                new_name = rebuilt_name(name, cards)
            except (OSError, ValueError) as exc:
                problems.append(str(exc))
                continue
            if os.path.exists(os.path.join(dirpath, new_name)):
                problems.append(f"destination already exists: {os.path.join(dirpath, new_name)}")
                continue
            renames.append((dirpath, name, new_name))
            targets[fits_parser.parse(new_name).group("target")] += 1
    collisions = collections.Counter(os.path.join(d, n) for d, _o, n in renames)
    for path, count in collisions.items():
        if count > 1:
            problems.append(f"{count} files would collide on {path}")
    return {"renames": renames, "left": left, "problems": problems, "targets": targets}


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

    cfg = load_intake_config(args.config)
    staging = resolve_staging(cfg["settings"])
    location = classify_location(folder, cfg, staging, astro_config.load_libraries())
    location["staging_root"] = staging
    info["location"] = location
    if location["kind"] == "library":
        info["refusals"].append(
            "this session is already filed in a library — library frame files are never renamed"
        )
        return info

    sv = survey(folder, only)
    info.update(sv)
    info["refusals"].extend(sv["problems"])
    if not sv["renames"] and not sv["problems"]:
        info["refusals"].append("nothing to rename: no file here carries NINA's default pattern")

    vocab = load_registry_vocab()
    for target, n in sorted(sv["targets"].items()):
        if target == "":
            info["notes"].append(
                f"{n} frame(s) have an empty OBJECT — intake will quarantine them; "
                "plate-solve one and run retarget.py"
            )
            continue
        _dest, hint = registry_check(target, vocab)
        if hint:
            info["notes"].append(f"{hint} (before intake --apply)")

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
# Render / main
# ==========================================================================
def render(info: dict, args: argparse.Namespace) -> None:
    """Print the preview / result block for one folder."""
    print(f"\n{info['folder']}")
    loc = info.get("location")
    if loc:
        print(f"  where      : {loc['label']}")
    if info.get("only"):
        print(f"  only       : {info['only']}")
    renames = info.get("renames", [])
    if renames:
        shown = (
            renames
            if (args.verbose or len(renames) <= PREVIEW_SAMPLE)
            else renames[:PREVIEW_SAMPLE]
        )
        print(f"  rename     : {len(renames)} frame(s) from their headers")
        for dirpath, old, new in shown:
            rel = os.path.relpath(dirpath, info["folder"])
            prefix = "" if rel == "." else rel + "/"
            print(f"    {prefix}{old}")
            print(f"      → {prefix}{new}")
        if len(shown) < len(renames):
            print(f"    … and {len(renames) - len(shown)} more (--verbose lists all)")
        for target, n in sorted(info["targets"].items()):
            print(f"  target     : {target!r} on {n} frame(s)")
    for label, n in sorted(info.get("left", {}).items()):
        print(f"  left alone : {n} {label}")
    rows = info.get("ledger_rows", [])
    if rows:
        print(f"  ledger     : {len(rows)} row(s) already imported — their paths follow the rename")
    for note in info.get("notes", []):
        print(f"  note       : {note}")
    for line in info.get("refusals", []):
        print(f"  REFUSED    : {line}")


def main() -> None:
    """CLI entry point."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "folder", help="a dump folder in the import area, a staged session, or one frame file"
    )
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
    astro_config.log_actions("rename", log_lines)
    print(f"\nrenamed {len(info['renames'])} frame(s). Next: python3 intake.py")


if __name__ == "__main__":
    main()
