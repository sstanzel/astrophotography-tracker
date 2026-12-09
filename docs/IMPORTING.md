# Importing capture nights

The manual for getting data from the scopes into the library. Written for a
returning user: read it once, then come back after a month away and pick up at
"The routine". (USAGE.md is the terse all-scripts reference; this is the
narrative for the import pipeline specifically.)

## The picture

Your data lives in four places, and it only ever moves left to right:

```
 import area              staging                     library                 dashboard
 Astro_imports/     →     _sessions to organize/  →   M 81 Bodes Galaxy/  →   tracker.db + html/xlsx
 (CCC owns this)          (the review shelf)          (permanent home)        (derived, rebuildable)
```

Three scripts, one per move. Each one advances data exactly one stop and never
touches the stops behind it:

| Move | Script | What it does | What it can never do |
|---|---|---|---|
| import area → staging | `intake.py` | builds correctly-named session folders and **copies** frames in (hash-verified, recorded in a ledger) | modify or delete anything in the import area |
| staging → library | `preflight.py` | validates each staged folder, **moves** the passing ones into their target folder | move a failing session; touch the library otherwise |
| library → dashboard | `refresh.py` | rescans the library and regenerates the database, dashboard, and spreadsheet | change any image file |

## The one rule

**Bare command = preview. `--apply` = do it.** Every mutating script prints
exactly what it *would* do and stops; nothing on disk changes until you add
`--apply`. There is no command in this system you can damage anything by
running bare. When in doubt, run it bare and read.

## The routine (after a capture night, or a month of them)

```bash
# 0  run the CCC tasks first — intake reads the import area on Stream, NOT the devices.
#    A plan that stops weeks before last night means CCC hasn't run, not that intake is broken.
python3 intake.py               # 1  read the plan: what's new, what's already in the library
python3 intake.py --apply       # 2  copy it into staging — ends with a validation verdict per session
python3 preflight.py --apply    # 3  file the passing sessions into the library
python3 refresh.py              # 4  rebuild the dashboard (backfills notes automatically)
```

Each step's output ends by telling you the next command. What to actually read:

- **Step 1, the plan:** the `totals:` line (how much will copy) and the
  `attention` block (anything odd — duplicates, holds, mismatches). The
  closing `plan equation … remainder 0` is the system auditing itself; a
  nonzero remainder means *stop, something's wrong with the tool, not your
  data*.
- **Step 2** prints, for every session it stages, the same
  `[OK]/[WARN]/[FAIL]` verdict preflight will use — so you already know what
  step 3 will file.
- **Step 3** moves `OK` sessions, leaves `WARN`s (add `--force` to file those
  too), and never moves `FAIL`s. Each session shows a `from intake run N`
  line tying it back to step 2; a folder marked `hand-dropped` is something
  *you* put in staging, not intake.
- **Step 4** — no reading needed; open the dashboard.

Skipped a month? Nothing changes. The plan is computed fresh from what's on
disk every time — anything already imported says so and is skipped; only the
new nights copy. There is no state for you to remember between runs; the
ledger and the library *are* the state.

## Why two import scripts and not one?

They answer different questions with different failure domains. `intake.py`
answers *"did every byte get off the device intact?"* — copy, hash-verify,
ledger. `preflight.py` answers *"does this folder deserve to enter the
library?"* — naming grammar, registry membership, collisions. They stay
separate because preflight guards the door for **everything**, including
sessions you build by hand with PostHaste — and because staging in the middle
is your review shelf: data can sit there for a week while you decide.

## Everything else is for a *situation*, not the routine

| Something happened | Run |
|---|---|
| "Did every past import survive? (bit-rot / deleted-by-hand check)" | `intake.py --audit` (add `--deep` to re-hash every byte) |
| "I deleted/renamed staged stuff by hand and the plan is holding files" | put it back, or `intake.py --apply --reimport` for fresh copies |
| "What's on the devices, without planning anything?" | `intake.py --census` |
| "The plan listed a `calibration — reported only` set" | nothing to copy: the reason is on the line (usually a millisecond dark-flat whose flats never came) — leave it or add an `[[ignore]]` |
| "A `calibration sets` line says the temperature bin is near an edge" | read the range; if the set belongs in the neighbouring bin, let it file and move the one folder by hand, then `refresh.py` |
| "Peak is at home, I'm away, and I want to import anyway" | both scripts refuse `--apply` while a configured library is unmounted, because a night already filed there would be copied and filed again as new; `--unmounted-ok` overrides for nights you know are new (logged) |
| "Just this one night / one rig" | `intake.py --night 2026-07-14` / `--source air2600` |
| "The plan listed `quarantine … light frame with no target token`" | plate-solve one frame, then `retarget.py "<folder>" --target "NGC 4406" --apply` — "A light with no target name" below |
| "It's a test, not data (filter trial, daytime frames, a camera tried once)" | move it by hand into the Test Snapshot Library — "Parking what is not data" below |
| "The plan listed `non-science left at source`" | nothing to do — snapshots/previews are never copied; move any you want to keep into the Test Snapshot Library, the rest go when you clear the import area |
| "NINA ran with the wrong profile — the names are `2026-10-20_22-40-37__-20.00_180.00s_0000.fits` and the plan does not list the night" | `rename.py "<folder>" --apply` — "A night NINA named with its default pattern" below |
| "The capture software wrote the wrong target name" | `retarget.py "<folder>" --from "M_12 adjacent" --target "M 12" --apply` |
| "Which config, sources, rigs am I actually using?" | `intake.py --show-config` |
| "A session sits in staging with a FAIL" | fix what the ERROR line says (usually the folder name), rerun step 3 |
| "Quick dashboard re-render after editing a manifest, nothing mounted" | `refresh.py --no-scan` (skips the notes backfill too; `--notes` forces it) |

## Where flats go

Flats are per-session, and every flat set has exactly one session it
calibrates. The rule intake applies, decided 2026-10-19:

1. **Same civil night first.** If the same rig (scope *and* sensor) shot
   lights on the flats' own civil night — noon to noon, dated by the evening —
   the flats belong to that session. It does not matter whether the flats
   came before the lights (dusk flats) or after them (next-morning flats).
2. **Otherwise, the most recent prior session.** Flats shot the next
   afternoon, a day later, or after a cloudy night go to the last session
   that rig shot, however far back that is.
3. **Never forward.** Flats are never attached to a session that comes later,
   except through rule 1 (same night).

Why: flats record the dust and rotation state of the optical train *as it was
when the lights were shot*, and that state is only known to match the session
immediately before. A session that follows will get its own flats.

What you see in the plan: a hosted set prints as `hosts N flats/dark-flats
shot <date> (same night | N day(s) after the prior session)`. Two situations
are flagged, not refused: the host already has flats (the set is filed beside
them as a second Flat folder — a reshoot after a dust change is normal), and
a gap over two days (an attention line asks you to confirm before `--apply`).
A set whose rig has no session on or before its night stays `unattached`.
When the host session is already in a library — the working one or the
archive, intake searches every mounted library — intake stages the Flat
folder under that session's name and `preflight.py --apply` merges it into
the session wherever it lives (`MERGED → …`, with the library named when it
is not the one preflight files new sessions into).

## A light with no target name

NINA writes `$$TARGETNAME$$` as the folder and an empty token in the
filename (`LIGHT__300.00s_…`) when a sequence runs with no target set, and a
sequence's first exposure can carry no name for the same reason. Intake
cannot file a frame it cannot name, so the plan lists them under
`quarantine — nothing copied; fix at the source or ignore` and leaves them
where they are. Fixing them is a three-step errand:

1. **Find out what the frame shows.** Upload one frame to
   https://nova.astrometry.net/upload (the results collect at
   https://nova.astrometry.net/dashboard/; a free account keeps them). The
   solution names the field's centre and the catalogued objects in it —
   that is the target. One frame is enough: the whole folder was one
   pointing. A *daytime* timestamp in the name (10:31, 12:00) means the
   frames were a filter or flat test, not sky data — there is nothing to
   solve; delete them, or park them in the Test Snapshot Library (below).
2. **Make sure the target is in the registry** (`_organization/target
   folders/`), creating `<catalog> <number> <common name>` if it is new.
   `retarget.py` refuses a name the registry does not know and prints the
   folder to create.
3. **Write the name into the files:**

```bash
python3 retarget.py "<the folder the plan named>" --target "NGC 4406"           # preview
python3 retarget.py "<the folder the plan named>" --target "NGC 4406" --apply
python3 intake.py                                 # the frames now plan as an ordinary session
```

The same script changes a name that is wrong rather than missing
(`--from "M_12 adjacent" --target "M 12"`; spaces and underscores count as
the same), every light under a folder (`--all`), or one frame when the
argument is a file path instead of a folder. It rewrites only the
target token — the timestamp and every other token stay as the camera
wrote them, so a frame already in the library is still recognized as such,
and a source file already imported keeps its ledger row. Flats, darks,
snapshots and already-filed library sessions are never touched (a filed
session is refused; see docs/BACKLOG.md). A staged session's folder is
renamed along with its frames.

A frame recovered after its session was filed — the usual case, a
retargeted stray — is picked up by the next plan: the session reports
`already in library · 1 light(s) not filed → offered below`, the frame is
staged under the session's name and `preflight.py --apply` merges it in,
matched by capture time so a duplicate under another name is refused. The
same path carries flats a hand-filed session lacked.

One thing the frames do *not* control: the `_adjacent` suffix on a session
name comes from the rig's `adjacent = true` in intake.toml. Renaming
`M_12 adjacent` to `M 12` on that rig changes the frames' label, not the
session name; the preview says so. If the adjacent scope is ever aligned
well enough to count as the main field, that is a dated change to the rig
entry.

## A night NINA named with its default pattern

Pick the wrong profile in NINA and the frames come out as
`2026-10-20_22-40-37__-20.00_180.00s_0000.fits` — date, time, an empty
filter token (the `__`), sensor temperature, exposure, counter. Nothing in
that name says what was shot, with which camera, or at what gain, so no
grammar matches it and intake does not see the frames at all: they sit in
the census's `ignored` count with the jpg and json sidecars, the plan has no
light session for the night, and the night's flats (which the Flat Wizard
names correctly, since it runs from the rig profile) are hosted on the
previous session of that rig with an attention line. Running `--apply` in
that state would file the flats under the wrong night.

The fix is mechanical because every token the agreed pattern wants is a
card in the frame's own FITS header:

```bash
python3 rename.py "<the night's LIGHT folder, or the whole night folder>"          # preview
python3 rename.py "<…>" --apply
python3 intake.py                               # the night now plans as an ordinary session
```

`rename.py` touches only names of the default shape; frames a grammar
already parses (the flats, an earlier properly-named run) and snapshots
are left alone and counted. It checks the default name's own date, time,
temperature and exposure against the header before trusting it, and
parses every rebuilt name back to prove it names the same frame. HFR and
guiding RMS are not in the header and stay empty; the grammar allows that.

One more thing to look at after a wrong-profile night: the *settings* were
the wrong profile's too. Compare the rebuilt names' gain with the rig's
usual one — the 2026-10-20 NGC 7380 night ran at gain 100 while the
Pleiades111/Poseidon profile and that morning's flats use gain 125 — and
decide whether the darks you own cover it (the coverage panel will say).

## Parking what is not data

Some of what the plan reports under `quarantine` or `unattached` is not a
session with a naming problem — it is a filter trial, a set of daytime
"lights" shot to see what a new filter does, a single frame from a camera
tried once. Those have no place in the library (its totals should mean
something), but you may want to look at them again. They go in the **Test
Snapshot Library**, decided 2026-10-20:

- **Where:** `_Test Snapshot Library`, a `_`-prefixed folder *inside* the
  working library (path recorded in `tracker/config.toml` `[test_snapshots]`,
  which nothing reads — it is a pointer for people). The underscore is the
  whole mechanism: the scan skips `_`/`.` top-level folders, so nothing here
  reaches the database, the dashboard or any total.
- **Nothing checks against it.** Intake's quarantine, unattached and
  already-in-library logic look only at the libraries. A set you parked and
  also left in the import area will keep showing in the plan until you
  clear the import area; that is intended — the import area is cleared by
  hand after `--show-config` shows nothing unconfigured.
- **No conventions apply inside it.** Name subfolders `<date> <what>` and
  leave the files as the camera wrote them.
- **In and out are hand moves.** In: Finder/`mv` from the import area or
  staging. Out, if something turns out to be data after all: move it into
  `_sessions to organize`, make it conform (`retarget.py` for the name),
  `preflight.py --apply`.
- **Delete freely.** A subfolder that has stopped being interesting is just
  gone; nothing records it.

## Snapshots and previews

One rule: a FITS file whose name starts with `SNAPSHOT_` (NINA's snapshot
button) or `Preview_` (ASIAir preview mode) is **non-science**, and every
stage treats it the same way — it is not a frame, and nothing is ever said
about it being unparsed:

| Where it is | What happens |
|---|---|
| Import area, at planning | Counted in the census equation, never copied — not with its night's session, not on its own. The plan lists them under `non-science left at source` (per source and folder) so you see them before clearing the import area. |
| A staged session (hand-dropped) | Preflight skips it: not a frame, no warning. It rides into the library with the folder. |
| A library session, at scan | Skipped: not a frame, no Data Health finding, no total. It just takes disk. |

So snapshots reach a library only by hand. A keeper goes into the Test
Snapshot Library; the rest go when you clear the import area.

## Logs

Guide and sequence logs are copied with the night, not reported separately.
Per `[[source]]`: an ASIAir keeps them in its own `log/` folder; a NINA PC
writes PHD2's logs elsewhere, so the source names that folder with
`logs = "Mele2_data/PHD2"` (relative to the import root; `--show-config`
shows it and says `NOT FOUND` when it is missing). What counts as a log is
the filename: `Autorun_Log_*`, `Plan_Log_*`, `PHD2_GuideLog_*`. PHD2's
`DebugLog` files (tens of MB, for troubleshooting PHD2 itself) are deliberately
not logs — they show in the census as *ignored* and stay behind.

A log attaches to **that night's last session from the same source**, any
camera — one home per night even when guiding spanned targets — and lands in
the session's `log/` folder. A log on a night with no light session (a
calibration-only or snapshots-only evening) is listed under `unattached` and
stays in the import area; there is no log library. Analysis of the logs is
not built; the `log/` folder per session is where a tool would read them
from.

## Where darks and bias go

Long darks and bias are library material: one set serves every session of
that camera at that gain, exposure and temperature. They never become a
session. Since 2026-10-20 they travel the same road as sessions anyway:

1. **The plan names the library folder** for each set —
   `_Calibration Library/Dark/<Camera>/<Temp>/<Gain>/<Exp>/Dark <night>/` or
   `_Calibration Library/Bias/<Camera>/<Gain>/<night>/` — with the camera
   resolved through the rig table and the temperature bin from the frames'
   mean (`-20C`, `-10C`, `0C`), accepted only when every frame is within the
   tolerance set in `calibration_thresholds.toml` `[dark_bins]` (±3 °C).
2. **`--apply` stages the set at that same path under staging** (hash-verified,
   in the ledger). Intake still never writes into a library.
3. **Preflight files it** (`FILED`), or merges it into a set folder the
   library already has (`MERGED`), after checking the camera is a registry
   sensor and every frame really is a dark/bias of the gain and exposure the
   path says. A clash on a file name is refused.
4. **Refresh, stack, catalog.** Coverage flips `to shoot → to build`; after
   WBPP, `catalog.py --apply` files the master next to the raws.

A set already in the library reports `already in library` and copies
nothing; a set whose mean temperature sits within a degree of a bin edge
gets an attention line, because a degree of drift would have filed it next
door. A set with no derivable destination stays `reported only` with that
reason: a camera with no rig, an unreadable gain, a millisecond exposure
(a dark-flat whose flats never arrived), or frames that drift past the
tolerance — unstable cooling, which you drop or file by hand under
`…/ambient/`; the tracker never guesses `ambient` for you.

## Where the knobs live

One config file per concern, all under `_organization/`:

- `intake.toml` — the devices: `[intake] import_root` (the one folder all
  the dumps live under; declared once so a rename is a one-line edit),
  `[[source]]` dump folders relative to it, `[[rig]]` camera→scope+sensor
  mappings (with dated history for equipment swaps), `[[ignore]]`
  never-imports, and the other `[intake]` settings (staging, ledger,
  timezone — only card-dump mtimes use the timezone; filename stamps are
  device-local everywhere). A top-level folder under the root that no
  source covers (a new device's dump, say) is reported as *unconfigured*
  and blocks `--apply` until you add a `[[source]]` or list it in
  `ignore_root_folders` — intake never scans it, so it would otherwise be
  silently at risk when you clear the import area by hand.
- `tracker/config.toml` — the libraries: where Stream and Peak are mounted,
  plus the mirror folder and the `[test_snapshots]` pointer (below).
- The registry folders (`target folders/`, `scope_values/`, …) — the
  controlled vocabularies preflight validates against.

The routine never touches these; they change when *equipment or storage*
changes.
