# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy"]
# ///
"""field_check.py - track how the star field moves from frame to frame.

Reads every .fit/.fits light frame in one folder (one camera, one night), in
capture order, and measures how far the stars moved and rotated. It only READS
the images. The only file it can write is the CSV you name with --csv.

Run it (whole command, one line):
  uv run --script field_check.py "/Volumes/stream/FOLDER/LIGHT" --csv ~/Desktop/field_check.csv

Columns
  match    0 to 1: how well the stars line up with the previous usable frame
  step     pixels the field moved since the previous usable frame (includes dithers)
  drift    pixels from the first frame of this field, measured at the image center
  rot      degrees rotated from the first frame of this field
  stars    stars matched to the previous usable frame

Flags
  NEW FIELD      no stars in common with the previous usable frame: new target or lost pointing
  FLIP           same field turned about 180 degrees: meridian flip
  JUMP           same field, but it moved further than --jump pixels in one step
  HEADER MOVED   the recorded RA/Dec moved but the stars did not: mount sync or model change
  HEADER STAYED  the stars moved by more than --jump but the recorded RA/Dec did not
  SATURATED      half or more of the image is close to full brightness; frame skipped
  FEW STARS      too few stars to measure (cloud, dew, focus, closed cover); frame skipped
  UNREADABLE     the file could not be read (network drive or damaged file); frame skipped
"""
import argparse
import csv
import math
import os
import sys
from datetime import datetime

import numpy as np

BIN = 4            # average 4x4 pixel blocks before measuring
TILE = 20          # background is measured in tiles of 20x20 binned pixels
MIN_STARS = 12     # fewer matched stars than this is not a measurement
MAX_STARS = 400
DTYPES = {8: ">u1", 16: ">i2", 32: ">i4", -32: ">f4", -64: ">f8"}


def read_fits(path):
    """Return (header dict, 2-D float array) of an uncompressed single-image FITS file."""
    head = {}
    with open(path, "rb") as f:
        done = False
        while not done:
            block = f.read(2880)
            if len(block) < 2880:
                raise ValueError("incomplete FITS header")
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    done = True
                    break
                if card[8:10] == "= ":
                    val = card[10:].strip()
                    val = val[1:].split("'")[0] if val.startswith("'") else val.split("/")[0]
                    head[key] = val.strip()
        if head.get("NAXIS") != "2":
            raise ValueError("not a two-dimensional image")
        w, h = int(head["NAXIS1"]), int(head["NAXIS2"])
        data = np.fromfile(f, DTYPES[int(head["BITPIX"])], w * h)
    if data.size != w * h:
        raise ValueError("file is shorter than its header says")
    data = data.reshape(h, w).astype("f4")
    return head, data * float(head.get("BSCALE", 1)) + float(head.get("BZERO", 0))


def number(head, key):
    try:
        return float(head[key])
    except (KeyError, ValueError):
        return None


def prepare(img):
    """Bin, subtract the local background, and scale to units of noise."""
    step = BIN * TILE
    h, w = img.shape[0] // step * step, img.shape[1] // step * step
    b = img[:h, :w].reshape(h // BIN, BIN, w // BIN, BIN).mean((1, 3))
    tiles = b.reshape(h // step, TILE, w // step, TILE)
    b = b - np.kron(np.median(tiles, axis=(1, 3)), np.ones((TILE, TILE), "f4"))
    noise = 1.4826 * float(np.median(np.abs(b)))
    return b / noise if noise > 0 else np.zeros_like(b)


def find_stars(s):
    """Return star positions (x, y) in full-size pixels from the image center, brightest first."""
    c = s[2:-2, 2:-2]
    peak = c > 6
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                n = s[2 + dy:s.shape[0] - 2 + dy, 2 + dx:s.shape[1] - 2 + dx]
                peak &= (c > n) if (dy, dx) > (0, 0) else (c >= n)
    ys, xs = np.nonzero(peak)
    order = np.argsort(-c[ys, xs])[:MAX_STARS]
    ys, xs = ys[order] + 2, xs[order] + 2
    off = np.arange(-2, 3)
    boxes = np.clip(s[ys[:, None, None] + off[:, None], xs[:, None, None] + off], 0, None)
    total = boxes.sum((1, 2))
    fx = xs + (boxes * off).sum((1, 2)) / total
    fy = ys + (boxes * off[:, None]).sum((1, 2)) / total
    return np.column_stack([fx - (s.shape[1] - 1) / 2, fy - (s.shape[0] - 1) / 2]) * BIN


def correlate(a, b):
    """Return (match score, shift x, shift y) that carries b onto a, in full-size pixels."""
    a, b = np.clip(a - 4, 0, 30), np.clip(b - 4, 0, 30)
    a, b = a - a.mean(), b - b.mean()
    r = np.fft.irfft2(np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)), a.shape)
    y, x = np.unravel_index(int(r.argmax()), r.shape)
    score = float(r.max()) / (math.sqrt(float((a * a).sum() * (b * b).sum())) or 1.0)
    y = y - a.shape[0] if y > a.shape[0] // 2 else y
    x = x - a.shape[1] if x > a.shape[1] // 2 else x
    return score, float(x * BIN), float(y * BIN)


def apply(t, p):
    ang, x, y = t
    c, s = math.cos(ang), math.sin(ang)
    return np.column_stack([c * p[:, 0] - s * p[:, 1] + x, s * p[:, 0] + c * p[:, 1] + y])


def compose(t2, t1):
    """The transform that does t1 first and then t2."""
    x, y = apply(t2, np.array([[t1[1], t1[2]]]))[0]
    return (t1[0] + t2[0], float(x), float(y))


def fit(src, dst, guess):
    """Match stars near a guessed transform; refine rotation and shift. Returns (t, count)."""
    t, count = guess, 0
    if not len(src) or not len(dst):
        return t, 0
    for radius in (16, 10, 6, 4, 4):
        d = np.linalg.norm(apply(t, src)[:, None] - dst[None], axis=2)
        j = d.argmin(1)
        ok = (d[np.arange(len(src)), j] < radius) & (d.argmin(0)[j] == np.arange(len(src)))
        count = int(ok.sum())
        if count < 3:
            return t, count
        p, q = src[ok], dst[j[ok]]
        pc, qc = p.mean(0), q.mean(0)
        u, v = p - pc, q - qc
        ang = math.atan2(float((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()), float((u * v).sum()))
        c, s = math.cos(ang), math.sin(ang)
        t = (ang, float(qc[0] - c * pc[0] + s * pc[1]), float(qc[1] - s * pc[0] - c * pc[1]))
    return t, count


def sky_distance(a, b):
    """Angle in degrees between two header positions, or None."""
    if None in (*a, *b):
        return None
    r1, d1, r2, d2 = map(math.radians, (*a, *b))
    h = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(h))))


def degrees(rad):
    return (math.degrees(rad) + 180) % 360 - 180


def main():
    ap = argparse.ArgumentParser(description="Track star-field movement from frame to frame (reads only).")
    ap.add_argument("folder", help="folder of light frames from one camera and one night")
    ap.add_argument("--csv", metavar="FILE", help="also save the table to this new CSV file")
    ap.add_argument("--jump", type=float, default=60, help="pixels in one step that count as a jump (default 60)")
    ap.add_argument("--start", default="", help='skip frames before this local time, like "2026-11-08T21:30"')
    ap.add_argument("--end", default="9999", help='skip frames after this local time, like "2026-11-08T22:30"')
    args = ap.parse_args()
    folder = os.path.expanduser(args.folder)
    if not os.path.isdir(folder):
        sys.exit(f"Folder not found: {folder}\nIs the drive mounted, and is the path in double quotes?")
    out = os.path.expanduser(args.csv) if args.csv else None
    if out and os.path.exists(out):
        sys.exit(f"{out} already exists. Choose a new name so nothing is overwritten.")

    files = []
    for n in sorted(os.listdir(folder)):
        if n.startswith(".") or not n.lower().endswith((".fit", ".fits")):
            continue
        try:
            with open(os.path.join(folder, n), "rb") as f:
                raw = f.read(2880 * 4).decode("ascii", "replace")
        except OSError as e:
            print(f"UNREADABLE, skipped: {n}\n  {e.strerror}. Try opening it in Finder, or reconnect the drive.")
            continue
        stamp = {raw[i:i + 8].strip(): raw[i + 10:i + 80].split("'")[1].strip()
                 for i in range(0, len(raw) - 79, 80)
                 if raw[i:i + 8].strip() in ("DATE-LOC", "DATE-OBS") and "'" in raw[i + 10:i + 80]}
        when = stamp.get("DATE-LOC") or stamp.get("DATE-OBS") or ""
        if args.start <= when <= args.end:
            files.append((when, n))
    files.sort()
    if not files:
        sys.exit("No .fit or .fits frames found for that folder and time range.")

    print(f"{'time':19} {'filter':7}{'match':>6}{'step':>7}{'drift':>7}{'rot':>8}{'stars':>6}  flags")
    rows, fields, prev = [], [], None
    for when, name in files:
        row = dict(time=when[:19], file=name, filter="", field="", match="", step_px="", drift_x_px="",
                   drift_y_px="", drift_px="", rotation_deg="", stars="", header_move_deg="", flags="")
        flags = []
        try:
            head, img = read_fits(os.path.join(folder, name))
        except (ValueError, KeyError, OSError) as e:
            row["flags"] = f"UNREADABLE: {e}"
            rows.append(row)
            print(f"{row['time']:19} {row['flags']}", flush=True)
            continue
        row["filter"] = head.get("FILTER", "")
        full = 65535 if head.get("BITPIX") == "16" else float(img.max())
        s = prepare(img)
        stars = find_stars(s)
        if head.get("BITPIX") == "16" and np.median(img[::4, ::4]) > 0.85 * full:
            flags.append("SATURATED")
        elif len(stars) < MIN_STARS:
            flags.append("FEW STARS")
        else:
            pos = (number(head, "RA"), number(head, "DEC"))
            cur = dict(s=s, stars=stars, pos=pos, shape=s.shape)
            new = prev is None
            if prev is not None and prev["shape"] != s.shape:
                flags.append("NEW FIELD")
                new = True
            elif prev is not None:
                score, x, y = correlate(prev["s"], s)
                t, n = fit(stars, prev["stars"], (0.0, x, y))
                if n < MIN_STARS or score < 0.08:
                    s2, x2, y2 = correlate(prev["s"], s[::-1, ::-1])
                    t2, n2 = fit(stars, prev["stars"], (math.pi, x2, y2))
                    if n2 >= MIN_STARS and s2 >= 0.08:
                        score, t, n = s2, t2, n2
                        flags.append("FLIP")
                row["match"], row["stars"] = round(score, 3), n
                moved = sky_distance(prev["pos"], pos)
                row["header_move_deg"] = "" if moved is None else round(moved, 4)
                if n < MIN_STARS or score < 0.08:
                    flags.append("NEW FIELD")
                    new = True
                else:
                    step = math.hypot(t[1], t[2])
                    row["step_px"] = round(step, 1)
                    flip = "FLIP" in flags
                    if step > args.jump and not flip:
                        flags.append("JUMP")
                    focal, pix = number(head, "FOCALLEN"), number(head, "XPIXSZ")
                    if moved is not None and focal and pix and not flip:
                        expect = moved * 3600 / (206.265 * pix / focal)
                        if expect > 5 * args.jump and step < expect / 5:
                            flags.append("HEADER MOVED")
                        elif step > args.jump and expect < step / 5:
                            flags.append("HEADER STAYED")
                    total, n0 = fit(stars, prev["anchor"], compose(prev["total"], t))
                    # Too few stars left in common with the first frame: add up the steps instead.
                    cur["total"] = total if n0 >= MIN_STARS else compose(prev["total"], t)
                    cur["anchor"] = prev["anchor"]
            if new:
                cur["total"], cur["anchor"] = (0.0, 0.0, 0.0), stars
                fields.append([])
            ang, x, y = cur["total"]
            # Report how the stars moved, which is the opposite of what maps them back.
            bx = -(math.cos(ang) * x + math.sin(ang) * y)
            by = -(-math.sin(ang) * x + math.cos(ang) * y)
            row.update(field=len(fields), drift_x_px=round(bx, 1), drift_y_px=round(by, 1),
                       drift_px=round(math.hypot(bx, by), 1), rotation_deg=round(degrees(-ang), 3))
            fields[-1].append(row)
            prev = cur
        row["flags"] = "; ".join(flags)
        rows.append(row)
        print(f"{row['time']:19} {row['filter'][:6]:7}{row['match']!s:>6}{row['step_px']!s:>7}"
              f"{row['drift_px']!s:>7}{row['rotation_deg']!s:>8}{row['stars']!s:>6}  {row['flags']}", flush=True)

    print("\nSummary (rates are straight-line fits, so random dithers mostly average out)")
    for k, seg in enumerate(fields, 1):
        line = f"  Field {k}: {len(seg)} frames, {seg[0]['time']} to {seg[-1]['time']}"
        clean = not any(f in r["flags"] for r in seg for f in ("FLIP", "JUMP"))
        if len(seg) >= 4 and clean:
            t0 = datetime.fromisoformat(seg[0]["time"])
            hrs = [(datetime.fromisoformat(r["time"]) - t0).total_seconds() / 3600 for r in seg]
            if hrs[-1] > 0:
                rate = [np.polyfit(hrs, [r[c] for r in seg], 1)[0]
                        for c in ("drift_x_px", "drift_y_px", "rotation_deg")]
                line += f"; drift {math.hypot(rate[0], rate[1]):.1f} px/hour, rotation {rate[2]:+.3f} deg/hour"
        elif not clean:
            line += "; no rate given because it contains a jump or flip"
        print(line)
        if len(seg) > 1:
            rot = [r["rotation_deg"] for r in seg]
            print(f"    most drift {max(r['drift_px'] for r in seg):.0f} px; "
                  f"rotation ranged from {min(rot):+.2f} to {max(rot):+.2f} deg")
    if out:
        with open(out, "x", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nSaved {len(rows)} rows to {out}")


if __name__ == "__main__":
    main()
