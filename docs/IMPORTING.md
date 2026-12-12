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
| "Why is this file / folder / night not in the plan?" or "is this old folder being checked?" | `python3 tools/where.py "<file or folder>"`: it says what the filename parses to (or that no grammar matches), what the plan does with it and why, and whether it was ever imported |
| "Did every past import survive? (bit-rot / deleted-by-hand check)" | `intake.py --audit` (add `--deep` to re-hash every byte) |
| "I deleted/renamed staged stuff by hand and the plan is holding files" | put it back, or `intake.py --apply --reimport` for fresh copies |
| "What's on the devices, without planning anything?" | `intake.py --census` |
| "The plan listed a `calibration — reported only` set" | nothing to copy: the reason is on the line (usually a millisecond dark-flat whose flats never came) — leave it or add an `[[ignore]]` |
| "Attention says darks `look like dark-flats shot at the wrong exposure`" | the ASIAir dark-flat exposure was not set to the flat exposure (NINA's flat wizard matches them for you). The darks are held out of the dark library and the flats still file with the session. Reshoot the dark-flats at the flat exposure if the rig is untouched, or calibrate those flats with the camera's master bias; then delete the darks from the dump or add an `[[ignore]]` |
| "Attention says a flat set's `counts differ`" | the set has a different number of flats and dark-flats (the ASIAir Autorun dark-flat count was left at an old value, or the dark-flats never ran). A note only: nothing is held and the set files as it is. If the rig is unchanged, shoot the missing dark-flats at the flat exposure |
| "Attention says flats `carry no rotator angle` or `are at N° but no light they calibrate is`" | the flat names' rotator angle is empty, or differs from every light of that rig and night by more than 2° (a 180° meridian flip counts as the same angle). A note only: the set files as it is. An empty angle usually means the rotator was not connected when the flats ran; the flats are still good if the camera has not been turned, and `angle.py` writes the angle into the names on your judgement (USAGE.md). A different angle means the camera was rotated between lights and flats: reshoot at the lights' angle if you can |
| "Attention says `lights at N° … have no flats at that angle`" | a two-target night with the camera turned between targets, and flats shot at only one of the angles. A note only. If the rig is still at the other angle, shoot a second flat set there; dark-flats need no second set, since a dark frame does not depend on rotation |
| "A `calibration sets` line says the temperature bin is near an edge" | read the range; if the set belongs in the neighbouring bin, let it file and move the one folder by hand, then `refresh.py` |
| "Peak is at home, I'm away, and I want to import anyway" | both scripts refuse `--apply` while a configured library is unmounted, because a night already filed there would be copied and filed again as new; `--unmounted-ok` overrides for nights you know are new (logged) |
| "Just this one night / one rig" | `intake.py --night 2026-07-14` / `--source air2600` |
| "The plan listed `quarantine … light frame with no target token`" | plate-solve one frame, then `retarget.py "<folder>" --target "NGC 4406" --apply` — "A light with no target name" below |
| "It's a test, not data (filter trial, daytime frames, a camera tried once)" | move it by hand into the Test Snapshot Library — "Parking what is not data" below |
| "The plan listed `non-science left at source`" | nothing to do — snapshots/previews are never copied; move any you want to keep into the Test Snapshot Library, the rest go when you clear the import area |
| "NINA ran with the wrong profile — the names are `2026-10-20_22-40-37__-20.00_180.00s_0000.fits` and the plan does not list the night" | `rename.py "<folder>" --apply` — "A night NINA named with its default pattern" below |
| "The capture software wrote the wrong target name" | `retarget.py "<folder>" --from "M_12 adjacent" --target "M 12" --apply` |
| "The plan says `target 'IC_5146_Cocoon_Nebula' is not in the registry, but 'IC_5146' … is`" | the session's target token carries extra words, a different case or a Caldwell spelling of a registry target; the next line under the session is the `retarget.py … --from … --target …` preview command for its LIGHT folder. Run it, add `--apply`, re-plan. A genuinely new target: create the registry folder instead. Different catalog numbers (M 5 vs M 52) are never suggested (2026-12-11) |
| "Which config, sources, rigs am I actually using?" | `intake.py --show-config` |
| "A session sits in staging with a FAIL" | fix what the ERROR line says (usually the folder name), rerun step 3 |
| "Quick dashboard re-render after editing a manifest, nothing mounted" | `refresh.py --no-scan` (skips the notes backfill too; `--notes` forces it) |

## How intake reads a dump

Four facts explain most of what a plan prints (written down 2026-12-11).

- **The filename decides, not the folder.** Intake walks the whole source
  folder and classifies every file by the grammar of its name. An ASIAir's
  `Autorun/Light/` and `Plan/Light/` are read the same way, so a change of
  capture habit needs no config change; the folder only appears in the plan
  as the "from" path.
- **"Already in library" is decided by capture times.** A session's lights
  are compared with the library by the set of timestamps in their names,
  not by file or folder names. A night hand-filed before intake existed is
  still recognised, and old frames that CCC keeps copying into the import
  area report `already in library` on every plan until they are cleared off
  the device.
- **The exposure unit is the capture program's choice.** ASIAir writes
  `250.0ms` under one second and `2.5s` from one second up; NINA always
  writes seconds (`0.25s`). A flat of any length is fine. The unit only
  matters for a leftover dark: one in milliseconds can never be a library
  dark, because no deep-sky light is that short.
- **A dark-flat is recognised by its exposure.** ASIAir names dark-flats as
  plain `Dark_*` files, so a dark is a dark-flat exactly when its exposure
  equals a flat exposure of the same camera and civil night. Any other dark
  is treated as library material, which is why a dark-flat run left at the
  wrong exposure does not attach to the session (see the troubleshooting
  table: "dark-flats shot at the wrong exposure" and "counts differ").
- **Dark-flats reshot on a later night go back to their flats** (decided
  2026-12-11). A dark-flat set belongs to one flat set. A short dark (under
  30 s) shot on a night with no flats of its own joins the most recent
  earlier flat set of that camera, and only when its exposure equals that
  set's exposure. It never skips back past a flat set to an older one, and
  never joins a later one. Example: flats at 391.7 ms on the morning of
  12-11 (civil night 12-10), dark-flats reshot at 391.7 ms after noon (civil
  night 12-11): they are filed in the 12-10 Flat folder, `--night 2026-12-10`
  includes them, and the plan's Attention says `35 dark-flat(s) shot on
  2026-12-11 joined the 2026-12-10 flat set`. A dark at any other exposure
  stays `reported only`.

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

## Frames marked BAD_ in NINA

NINA's Image History panel has a thumbs-down control: one click renames the
file to `BAD_` + its name, a second click renames it back. The tracker reads
the prefix as "this frame is rejected" (added 2026-12-12):

| Where it is | What happens |
|---|---|
| Import area, at planning | A marked **light** is planned like any other light of its night, but into the session's `Rejected/` folder (the plan shows a `rejected lights (BAD_)` line). The name is kept as written. A marked **flat or dark** goes to quarantine: delete it, or click the thumb again in NINA (or remove `BAD_` by hand) to keep it. A marked snapshot is still a snapshot. |
| A staged session | Preflight counts it as rejected. If it sits outside `Rejected/` (dropped in by hand) preflight warns: a stack would still load it from `Light/`. Move it, or `--force`. |
| A library session, at scan | Counted as captured and rejected wherever it sits, never toward kept hours. |

Un-marking a frame in NINA after it was imported leaves the `BAD_` copy in
`Rejected/` and puts the renamed file in front of the next plan as a new
light. Decide in NINA before importing, or move the file by hand afterwards.

The reject folder's name is compared without regard to case: PixInsight's
Blink and ImageAnalysis default to lowercase `rejected`, and frames moved
there count as rejected the same as in `Rejected/`.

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
(a dark-flat whose flats never arrived), a short dark shot the same night
as flats that have no dark-flats (dark-flats at the wrong exposure, added
2026-12-11: "short" is under 30 s, the shortest dark the library holds; a
flat exposure of any length, sub-second included, is fine), or frames that drift past the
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
