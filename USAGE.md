# Tracker usage — the short version

The paper explains *why*; this is *how*. Two rules carry everything:

1. **Every script that moves, writes, or deletes previews by default** — run it bare
   to see what would happen, add `--apply` to do it. `--only <substring>` limits most
   of them to matching folders.
2. **All state is derived from files.** You never edit the database; you fix folders
   and filenames, then re-run `refresh.py`.

Run everything from this folder (`_organization/tracker/`) with every capture-library
volume named in `config.toml` mounted.

**Layout:** the tracker root holds only the commands you run (plus `config.toml` and
the generated outputs). `internal/` is the machinery — modules the commands import and
the scripts `refresh.py` chains (scan, the two exports, populate_notes, validate);
you never run those by hand in normal use. `docs/` is reference reading: STYLE.md,
BACKLOG.md, CHECKS.md, queries.sql, and the paper PDF.

---

## Fresh start (bare git clone — new user or new machine)

The repo is self-sufficient: everything personal lives *outside* it, and
`tracker/templates/` holds the blank template for each of those files.

```bash
# 1. Clone so the repo sits at <anywhere>/_organization/tracker/
#    (the scripts find _organization/ by position, one level up)
git clone git@github.com:sstanzel/astrophotography-tracker.git _organization/tracker
cd _organization/tracker

# 2. Stamp out the skeleton — registry directories + one copy of each
#    example toml (idempotent; existing files are never touched):
python3 bootstrap.py                  # --dry-run to preview

# 3. Make it yours:
#    - config.toml            -> your library paths + [mirror] + [test_snapshots] pointer (per-machine, gitignored)
#    - ../locations.toml      -> your imaging sites (coords, Bortle)
#    - ../target_goals.toml   -> lifetime hour goals
#    - ../plans.toml          -> saved ASIAIR/NINA framings
#    - ../calibration_thresholds.toml -> min frames, refresh windows, [coverage] recipe
#    - registry dirs          -> one empty directory per camera/scope/filter/target

# 4. First scan — builds tracker.db, dashboard, xlsx, and mirrors them:
python3 refresh.py
```

The registry (`../filter_values/`, `scope_values/`, `sensor_values/`,
`target folders/`) defines every legal name. Adding a new camera, scope, or target =
creating an empty directory there. Goals live in `../target_goals.toml`; calibration
freshness rules in `../calibration_thresholds.toml`.

`tracker/templates/` is also the canonical home of the per-session
`notes.toml` template (PostHaste stamps it into new session folders) and the
`integration.toml` manifest template — single copies, git-tracked; the
populated files they become live out in the libraries.

## Importing a capture night (intake)

> First time, or back after a month away? Read **`docs/IMPORTING.md`** — the
> narrative manual for the whole import pipeline (the data-flow picture, the
> 4-command routine, and why intake and preflight are separate scripts). This
> section is the terse reference.

CCC clones each capture device into the import area; `intake.py` turns those
device dumps into correctly-named staged session folders. The import area is
**never modified** — intake only reads it; the only writes are verified copies
into staging plus ledger rows. Everything device-specific (`[intake]
import_root` — the one folder the dumps live under, `[[source]]` roots relative
to it, [[rig]] camera→Scope+Sensor mappings with date-ranged swap overrides,
[[ignore]] never-imports) lives in `_organization/intake.toml` (template:
`templates/intake.example.toml`) — none of it in code.

**Two guards on the import area (added 2026-10-18).** If `import_root` does not
exist, every intake command stops with a diagnosis that names the nearest
existing parent folder — the volume being there means the folder was renamed
(fix the one `import_root` line), only `/Volumes` existing means Stream is not
mounted. And every top-level folder under the root that no `[[source]]` path
or `logs` covers is listed as *unconfigured* in the plan and the census; the
plan exits 1 and `--apply` refuses until you add a `[[source]]` for it or name
it in `[intake] ignore_root_folders`. Before clearing the import area by hand,
run `intake.py --show-config`: it prints the root's state and any unconfigured
folders.

```bash
python3 intake.py                     # THE PLAN (read-only): sessions to create, per-folder
                                      #   file counts + sizes, rig resolutions, dedupe against
                                      #   every mounted library, projected preflight verdicts,
                                      #   library dark/bias sets with destinations, quarantine/
                                      #   unmapped/attention, snapshots left at source,
                                      #   and a census equation
                                      #   that accounts for every file (remainder must be 0)
python3 intake.py --apply             # execute it (refused while a configured library is
                                      #   not mounted — dedupe would be blind; --unmounted-ok
                                      #   overrides, on record): copy → hash-verify → atomic rename →
                                      #   ledger row; stamps notes.toml + the .pxiproject
                                      #   template; prints the REAL preflight verdict per session
python3 intake.py --source air2600 --night 2026-07-08   # narrow to a source / night (--since too)
python3 intake.py --census            # classification-only census of the sources
python3 intake.py --audit             # every ledgered copy still exists, sizes match (fast)
python3 intake.py --audit --deep      # ...and re-hash everything against stored digests (slow)
python3 intake.py --reimport          # re-offer copies that vanished (deleted staging by hand)
python3 intake.py --show-config       # parsed sources, rig table, resolved paths
```

**Where flats go (decided 2026-10-19).** Flats and dark-flats belong to the
same-rig session on their *own civil night* when one exists — whether the
lights came before the flats (next-morning flats) or after them (dusk flats
taken before the session). Otherwise they belong to the **most recent
same-rig session before them**, however far back: next-afternoon flats, flats
a day later, a flat day after a cloudy night — all go to the last session
that rig shot. Flats never attach to a later night. "Same rig" is scope *and*
sensor; flats from another optical train are never offered. Intake looks at
the sessions in the plan first, then at the library (the night's lights may
already be filed). Two things are flagged rather than refused: a host that
already holds flats still takes the set as a second Flat folder (a reshoot
after a dust change is legitimate), and a gap of more than two days between
the prior session and the flats gets an attention line — look before
`--apply`. Several sessions on the host night: the last-ending one hosts, the
others point at it (the same-night convention).

Mechanically, a library host gets a *calibration-only* plan entry named
exactly as that session (`flats for an EXISTING library session`): intake
stages the Flat folder under the host's name, dated by the set's own night
(or reusing the host's hand-named Flat folder for that night), and
`preflight.py --apply` **merges** it into the library session (`MERGED`),
file by file when the folder is already there. The same path catches an
already-filed session whose flats never made it into the library (`… not
filed → offered below`); files already present report `already` and are
never copied. Only sets with no same-rig session on or before their night
stay `unattached`.

When equipment changes (camera moves to another scope, a rig's `adjacent`
role ends): **close out, don't edit** — add `to = <last CIVIL night in the
old configuration>` (the session-date convention: pre-noon frames belong to
the previous evening's date) to the existing [[rig]] entry, then add a new
open-ended entry for the new reality. Historical nights keep resolving correctly
forever. The plan names the rule behind every session (`open-ended rule` /
`dated rule … → date`), so review catches a wrong bound before any copy.

**The ledger and staging are one unit.** A ledger row means "a verified copy
of this file exists" — in staging, or in the library once preflight files it.
Rename, move, or delete staged sessions by hand and the next run **holds**
every affected file (one attention line per session, never re-copying behind
your back — it can't tell "moved on purpose" from "volume corrupted"). Three
ways out, by intent:

```bash
# "I moved it — put it back":   rename/move the folder back; next run skips clean
# "old copies are my backup":   python3 intake.py --apply --reimport   # stage fresh copies
# "virgin test run" (TEST rig only): delete BOTH halves of the scratch state
#   rm -rf <staging folder>  &&  rm _organization/dev/intake_test_ledger.db
```

The production ledger (`_organization/intake_ledger.db`) is never deleted —
it IS the import history. Size is a non-issue at any horizon (one small row
per imported file; years ≈ tens of MB). The thing that ages is the per-run
reconciliation walk (a stat per ledger row); if plan runs ever feel slow
(~100k+ rows), that's the cue to add row archiving — noted in BACKLOG.md.

Safety model: a file is offered until a verified copy of it exists (ledger row
⇔ hash-verified copy); collisions are never overwritten (`held` + attention);
an interrupted run self-heals (`.part` leftovers cleaned, unledgered files
simply re-offer); sessions already in a library are never re-copied (with a
frame-timestamp cross-check); a same-target+night session under a different
name raises a would-duplicate warning instead of copying. Autorun/PHD2 logs
copy to the night's LAST session (`log/`) — one home per night, even when
guiding spanned targets. Long darks/bias are reported as calibration sets, not
staged — the plan prints each set's library destination; copy it by hand (see
"Filing library darks and bias" below). The ledger (`_organization/intake_ledger.db`) is durable primary state
— unlike tracker.db, never delete it casually.

**Night-of dating + the ±1-day dedupe probe.** Session dates follow the
night-of convention: every frame captured between local noon on day D and
local noon on D+1 belongs to the session dated D — a night whose only lights
start after midnight still gets the evening's date. Filename stamps (ASIAir
and NINA alike) are device-local, so no timezone math is involved; the
`[intake] timezone` key only dates mtime-based frames (the `dslr` card-dump
layout). Historical hand-filed sessions sometimes carry the morning's date
instead (`audit.py`'s `NIGHT_OF_DATE` warning lists them); the dedupe probe
therefore also checks the same rig's session name one day either side and
compares frame timestamps — a full match classifies as already-in-library
(with an attention line naming the library's date), a partial overlap holds
the whole session for review, and a disjoint adjacent-night session of the
same target (a normal multi-night campaign) passes untouched.

**Canon R5 / card-dump sources (`layout = "dslr"`).** For raw card dumps
(CR3/NEF/…, nothing parseable in the filenames): the night comes from each
file's mtime through `[intake] timezone`, the meaning from the dump folder's
name — calibration/dark/bias/flat-token folders are reported like other
calibration (not staged); any other folder name is the target name and stages
as a normal session (`M_31 Redcat51 CanonR5 2026-07-13`). Map the rig with
`camera = "*"` (raw names carry no camera token). An R5 shot *through the
ASIAir* needs none of this — those FITS files use the asiair-dslr grammar and
flow through an `asiair` source. Traveling? Set `timezone` to the trip's zone
for that import run and set it back after; the date is baked into folder
names at `--apply`, so a wrong zone is fixable only by rename.

## After every capture night

```bash
python3 intake.py                     # review the plan (see above)
python3 intake.py --apply             # stage the new sessions
python3 preflight.py                  # validate the staged sessions (report only)
python3 preflight.py --apply          # file the passing ones into the library
                                      #   (a calibration-only folder — intake's hosted
                                      #   flats — is MERGED into its existing session)
                                      #   --force also files WARNs; FAILs never move
python3 refresh.py                    # rescan -> DB -> dashboard + xlsx -> mirror
                                      #   (includes the moon/weather notes backfill;
                                      #   --no-notes skips it)
```

Preflight's report links back to intake: every staged session shows a `from`
line naming the intake run(s) that copied it (file count + last-copy date from
the production ledger) or `not in the intake ledger — hand-dropped or
pre-intake`; and when `_organization/intake.toml` stages somewhere OTHER than
the folder preflight is scanning, the header warns and counts the sessions
waiting there. The link reads the production intake setup only
(`_organization/intake.toml` + its ledger) — dev/test configs staging to
scratch are invisible to it — and it degrades silently when neither exists.

`refresh.py --no-scan` re-renders without rescanning (e.g. after editing a
manifest) — the offline mode, so it skips the notes backfill too (`--notes`
forces it); `--no-mirror` skips copying the outputs to the `[mirror]` folder.

## What should I work on?

```bash
python3 worklist.py                   # summary of every queue
python3 worklist.py cull              # or: capture | integrate | restack | edit
python3 worklist.py masters           # calibration sets with raws but no master
                                      #   (bias skipped when the recipe doesn't require it)
python3 worklist.py coverage          # light combos needing calibration: shoot, build, or stale
python3 worklist.py all
```

Same lists as the dashboard's work lists (each on its stage's tab, counts on the Overview) — this is the CLI face.

A **`see notes`** marker on a cull / integrate / edit row means the session has
open to-dos in its `notes.toml` `[future_processing]` list — read them before
working that row (typically "this stack already failed once, here's why"). The
marker clears itself when you delete the todo line from the notes file.

## Blinking a session (culling)

Pull bad frames into the session's `Rejected/` folder — that alone marks the
session culled on the next refresh (integrating also does). The folder name's
case does not matter (PixInsight's default `rejected` counts), and a light
NINA marked `BAD_` counts as rejected wherever it sits; intake files those
into `Rejected/` on import (docs/IMPORTING.md "Frames marked BAD_ in NINA"). The one case the
files can't show is "reviewed, kept every frame, not yet stacked": for that,
open the session's `notes.toml` and flip the pre-seeded top-level flag:

```toml
culled        = false        # -> change to true
```

Nothing ever auto-edits that flag — the tracker only reads it. New sessions
get the line from `tracker/templates/notes.toml` (stamped in by PostHaste);
every existing session's notes.toml was backfilled 2026-07-11.

## Processing a target

```bash
# Once per target+rig: scaffold a living multi-session integration
python3 integration.py new --target "M 81 Bodes Galaxy" \
    --rig "RASA8 ASI2600MCAir" --span all --goal 50 --apply
#   --span '2026' | '2024-2026' | 'all'; omit --rig for a composite across rigs
#   --built: retroactive scaffold — the master already exists and contains exactly
#            today's matches; records them in [built] so the mark step isn't
#            needed. Never pass it before stacking.

# ...stack in WBPP / PI Magic Studio...

# After each stack: record what actually went into the master
python3 integration.py mark "<integration folder>" --apply     # --clear to reset

python3 refresh.py                    # dashboard now shows built/available/stale
```

Single-night sessions need no scaffolding — a session with files in its `Results/`
folder is already "integrated"; the method (PixInsight / PI Magic) is auto-detected
from which working folder was used.

## Library darks and bias (staged by intake, filed by preflight)

Long darks and bias frames are *library* material (reusable across
sessions), so they do not become sessions — but since 2026-10-20 intake
stages them exactly as it stages sessions, and preflight files them. Each
set appears in the plan with the library folder it belongs in, derived
from the same `[[rig]]` table the lights use:

```
calibration sets — library darks/bias, staged under _Calibration Library/ (preflight files them into the library)
  mele1    dark  180.00s  gain125 -20…-19.9C  night 2026-10-15  60 file(s)  3.1 GB
           → _Calibration Library/Dark/PoseidonCPro/-20C/Gain125/180s/Dark 2026-10-15/   copy 60
```

`--apply` copies the set (hash-verified, ledgered) to that same path **under
staging** — `_sessions to organize/_Calibration Library/Dark/…/Dark 2026-10-15/`
— and `preflight.py --apply` moves it into the library's `_Calibration
Library` (`FILED`), or file by file into a set folder that already exists
there (`MERGED`; a file-name clash is an error). Preflight checks that the
camera folder is in `sensor_values/` (WARN otherwise) and that every frame is
a dark/bias of the gain and exposure the path names (ERROR otherwise).

The tree is `Dark/{Camera}/{Temp}/{Gain}/{Exp}/Dark {night}/` and
`Bias/{Camera}/{Gain}/{night}/`. The temperature folder follows the
`[dark_bins]` policy in `_organization/calibration_thresholds.toml`
(`--show-config` prints it): the set's mean rounded to the nearest `step_c`
(5 → `-20C`, `-10C`, `0C`), accepted only when **every** frame is within
`tolerance_c` (3) of that bin. A set that drifts more is never filed
automatically — it stays `reported only` with the range, for you to drop or
file by hand under `…/ambient/` (which coverage treats as matching any light
temperature). A set whose mean sits within `edge_warn_c` (1) of a bin edge
gets an attention line — look before `--apply`. Tighten `tolerance_c` as
cooling gets steadier. A set already in a library (every file present by
name) reports `already in library`; a partly-present one copies the missing
files and merges.

Sets with no derivable destination stay in a `calibration — reported only`
block with the reason: no `[[rig]]` for the camera, an unreadable gain, a
temperature drift past the tolerance, or a millisecond exposure (a dark-flat
whose flats never arrived — not library material; leave it or add an
`[[ignore]]`).

After filing:

```bash
python3 refresh.py                    # coverage flips: to shoot → to build
# stack the set in WBPP, then file the master:
python3 catalog.py --apply
python3 refresh.py                    # to build → ok
```

## Building calibration masters (Bias + Dark)

`worklist.py masters` lists the library sets with raws but no master. Point
WBPP at a set folder and stack it — WBPP drops its output *inside* the set as
`master/master….xisf` + a `logs/` folder, which is not where masters live
(the convention is master-next-to-raws; the scan would see those subfolders as
phantom sets). After any WBPP run(s):

```bash
python3 catalog.py               # preview what would be filed
python3 catalog.py --apply       # file + rename the masters, sweep WBPP scratch
python3 refresh.py                    # tracker picks up the new masters
```

For every Bias/Dark set holding WBPP output it moves the master up next to
the raws, renamed to the convention (every token comes from the set's place
in the tree; ASIAir-named sets with no date in the folder name are dated by
their newest frame):

    masterBias_ASI585MCPro_gain200_2026-02-10.xisf
    masterDark_ASI585MCPro_300s_gain0_-10C_2024-12-19.xisf

then deletes the emptied `master/` and the `logs/` folders (WBPP scratch —
recreatable by re-running the stack). Safe to re-run any time; it also
renames a WBPP-named master sitting loose in a set folder. Batch-friendly:
stack as many sets as you like, then one `catalog.py --apply` files
them all.

## Moving sessions between libraries / removing a session's record

Sessions are keyed by (target, rig, night) — the LIBRARY is not part of the
identity — so **moving a session folder between tracked libraries never breaks
anything**: the next scan that sees the destination re-points the same row.

```bash
# Year-end pull to a new archive drive:
#   1. add the new drive as a [[library]] block in config.toml (role="archive")
#   2. move the session folders onto it (Finder is fine — whole folders)
#   3. mount it once and:
python3 refresh.py                    # rows re-point to the new library
#   4. park the drive offline — its rows persist untouched (unmounted
#      libraries are always skipped; normal when traveling with one library)
```

A session folder that disappears from every scanned library raises a
`SESSION_MISSING` warning on the Data Health panel — never an automatic
deletion, because the scan can't tell "deleted on purpose" from "moved to an
offline library" (the warning self-clears when that library is next scanned).
For a deliberate deletion, YOU remove the record:

```bash
python3 forget.py "SH2_233 Redcat51 ASI585MCPro 2025-12-31"           # preview
python3 forget.py "SH2_233 Redcat51 ASI585MCPro 2025-12-31" --apply   # remove record
python3 forget.py --integration "<integration folder>" --apply        # same for integrations
```

forget refuses if the folder still exists in any mounted library, and warns
about libraries it couldn't check. Every removal is logged to
`_organization/dev/actions.log`.

## Reclaiming space (safe by construction)

```bash
python3 promote.py --apply           # copy keepers (master + .psd) into Results/
python3 sweep.py --apply             # then empty PI Process/ + PI Magic/ scratch
#   sweep refuses any folder whose keeper isn't in Results yet;
#   or use --promote to copy-then-clean in one pass
```

## The action log (what did an --apply actually do?)

Every mutating script — `intake.py`, `preflight.py`, `catalog.py`,
`promote.py`, `sweep.py` — appends what its `--apply` run did
(one line per move / rename / copy / delete, with full paths) to

    _organization/dev/actions.log

Previews and no-op applies write nothing. Append-only plain text, a few
hundred bytes per run — safe to delete whenever; grep it to answer "what
touched my files?" after the terminal scrollback is gone:

```bash
grep masterDark "../dev/actions.log"      # from the tracker folder
```

Note the arrows in printed output and the log are `→` (U+2192), never ASCII
`->` — a pasted `->` line acts as a shell redirection and creates a stray
empty file named like the destination (the 2026-07-12 incident).

## Where are a session's flats? Which bias set matches?

Flats are per-session — always in a session folder, never in a library. The
Sessions table (dashboard + xlsx) has a **Flats** column, recomputed every
scan: `here` (flat frames in the session folder — the convention), `with M_44`
(a shared-flat night; the sibling session named in the cell holds the set — the
xlsx "Flats Location" column has the full folder name), `nearest M_44 (5d prior)`
(no flats shot for this session; the closest same-rig set strictly *before* the
capture date — dust/rotation state must predate the lights), or `none` (the rig
has no flats on or before that date).

Bias is the opposite — reusable and library-hosted — so the **Bias** column
suggests the nearest match from `_Calibration Library/Bias`: the **newest** set
for the session's camera + gain, any date (bias is time-stable; when you restack
today you load the best bias you own now). Values: `master 2026-04-18` (the set
holds a built master), `raws 2026-02-10` (raws on hand, master not built), or
`none` (no matching set — also the answer when the session's gain has no set,
e.g. a Gain80 night against a Gain0/100/200/252 library). The column is
informational and ignores the `require_bias` recipe: it answers "if I want a
bias, which one?" — the coverage panel still decides whether bias is *needed*.

On a shared-flat night, point the flat-less sessions at the holder in each
one's `notes.toml`; the `bias` key pins a session to a specific library set:

```toml
[calibration]
flats = "M_44 Redcat51 ASI585MCPro 2026-02-09"   # session folder holding the set
bias  = "Bias/ASI2600MCAir/Gain100/2026-04-18"   # optional pin; else newest match
```

Without a pointer the tracker still resolves the sibling automatically (same
rig, same night, has flats) — the pointer just makes it explicit and survives
renames of the detection logic.

Both resolved matches are also stamped into each session's `notes.toml` as
`[calibration] flats_match` / `bias_match` by `populate_notes.py` (usually via
a normal `refresh.py`). Those two keys are tracker-owned: refreshed on every run
from the last scan's DB, and inserted when a file predates them. The
`flats`/`bias` pointers are yours; the `*_match` lines are the tracker's answer
— don't hand-edit them.

(The one-time `file_flats.py` pass — run 2026-07-12 — moved the legacy
`_Flat older/` flat library into the session folders and stamped the pointers;
the script was retired afterwards and lives in git history. Likewise the
one-time `fix_rotfirst_names.py` pass — run 2026-07-15 — renamed the 5,294
rot-first frames of the Dec 2025 – Mar 2026 ASIAir epoch to the
timestamp-first grammar so Blink sorts chronologically.)

## Spring cleaning (the deep Data Health audit)

```bash
python3 audit.py                      # summary + every finding
python3 audit.py --summary            # check-by-check counts only
python3 audit.py --no-fs              # skip the cross-library disk pass
```

`internal/scan.py`'s built-in validation runs every refresh and checks *structure*
(naming, dates, registry, manifests). `audit.py` is the occasional physical:
*consistency* anomalies inside well-formed sessions — mixed gain/exposure/
binning, double-counted or scratch-folder frames, cooler runaway, total-loss
nights, nested calibration sets, sessions duplicated across libraries.
Read-only (never writes the DB or touches the libraries); run after a big
filing pass, on the initial scan of a new library, or a couple of times a
season. Every check — both surfaces — is cataloged with severities and
remedies in **docs/CHECKS.md**. Exit code 1 when any error-severity finding exists.

## Fixing a session dated by the morning (redate)

```bash
python3 redate.py                                   # list every NIGHT_OF_DATE session (preview)
python3 redate.py "M_63 HAC125DX ASI585MCPro 2026-06-06"           # preview one
python3 redate.py "M_63 HAC125DX ASI585MCPro 2026-06-06" --sweep --apply   # fix it
python3 redate.py --all --apply                     # fix every one the audit lists
python3 refresh.py                                  # then: re-scan, refill the notes
```

Sessions hand-filed before the civil-night rule (2026-07-24) can carry the
*morning's* date when every light was shot after midnight; the audit flags
them `NIGHT_OF_DATE`. `redate.py` renames one or all of them to the night-of
date: the folder, its notes/Results/.pxiproject and any dated export inside
Results (Flat folders keep their own shoot date), blanks the date-derived
`[sky]`/`[weather]` values so the next refresh recomputes them, rewrites any
other session's hand `flats =` pointer to the old name, and updates the
`tracker.db` row in place (same session_id — no vanished row, no `forget.py`).
The new date is the lights' modal civil night from `tracker.db`, cross-checked
against the frame names on disk. A session is **refused**, untouched, when its
`PI Process/`/`PI Magic/` hold files (their manifests embed the old path — add
`--sweep`, which empties them only once every keeper is in Results), when the
corrected name already exists on disk or in the DB (a hand-made duplicate —
merge by hand first), or when disk and DB disagree. Every `--apply` action
lands in the action log.


## Fixing a target name in the frames (retarget)

```bash
python3 retarget.py "<dump folder>" --target "NGC 4406"                      # preview: blank targets only
python3 retarget.py "<dump folder>" --target "NGC 4406" --apply
python3 retarget.py "<dump folder>" --from "M_12 adjacent" --target "M 12" --apply   # reassign
python3 retarget.py "<dump folder>" --all --target "M 106 adjacent" --apply         # every light
python3 retarget.py "<one frame file>" --target "M 106 adjacent" --apply            # just that frame
python3 intake.py                                                             # then: re-plan
```

The frame files are the truth about what was shot, so a missing target
(NINA's `$$TARGETNAME$$`, a sequence's first exposure — the plan's
`quarantine` block) or a wrong one is fixed in the files, not in config.
`retarget.py` rewrites **only the target token** of light frames under a
folder: default = blank targets, `--from` = lights carrying that name
(spaces/underscores interchangeable), `--all` = every light. Flats, darks,
snapshots and unrecognized names are left alone and counted. The new name is
checked against the registry (refused with the folder to create, or a
did-you-mean) and every renamed file is parsed back to prove nothing but the
target changed. Works on dump folders in the import area and on staged
sessions (the session folder is renamed too); a session already filed in a
library is **refused** (docs/BACKLOG.md). Ledger rows for files already
imported follow the rename, so the next plan still reports them `already`.
Plate-solve workflow for an unknown field: docs/IMPORTING.md "A light with
no target name". Actions go to `_organization/dev/actions.log`.

## Fixing frames NINA named with its default pattern (rename)

```bash
python3 rename.py "<dump folder>"            # preview
python3 rename.py "<dump folder>" --apply
python3 intake.py                            # then: re-plan — the night is now a session
```

The wrong NINA profile writes the stock pattern
(`2026-10-20_22-40-37__-20.00_180.00s_0000.fits`: date, time, empty filter,
sensor temperature, exposure, counter). No grammar recognizes it, so intake
does not see the frames at all — they land in the plan's `ignored` count
beside jpg/json sidecars, the night has no light session, and the night's
flats get hosted on an earlier session. `rename.py` rebuilds each name from
the frame's own FITS header (IMAGETYP, OBJECT, EXPOSURE, binning, INSTRUME,
GAIN, DATE-LOC, ROTATOR, CCD-TEMP) in the rig's NINA v2 form, with HFR and
RMS empty (not in the header) and `None` for a camera without a filter
wheel. The default name's date, time, temperature and exposure must agree
with the header or that file is refused; every rebuilt name is parsed back
to prove it is the same frame. Names a grammar already parses, snapshots
(NINA stamps them LIGHT + OBJECT "Snapshot") and names of any other shape
are left alone and counted, so a second run finds nothing to do. A target
missing from the registry is a note with the folder to create, not a
refusal (the files are the truth; the plan repeats the hint). Filed library
sessions are refused; ledger rows follow the rename; actions go to
`_organization/dev/actions.log`.

## Writing a missing rotator angle into flat names (angle)

NINA leaves the angle token empty (`…_deg_…`) when the rotator is not
connected while the flat wizard runs. The flats are still good if the camera
was not turned after the lights, but the name no longer says so, and the plan
notes it (`flats carry no rotator angle`). `angle.py` fills the token in on
your judgement: it cannot know the camera was not turned.

```
python3 angle.py "<flat folder or session folder>"               # preview, angle from the lights
python3 angle.py "<flat folder or session folder>" --deg 260.66  # preview with a stated angle
python3 angle.py "<flat folder or session folder>" --apply       # rename (not safe to re-run
                                                                 #   blindly: a second run finds
                                                                 #   nothing left and says so)
```

- Only flats with no angle are renamed, and only the angle token changes
  (each new name is parsed back to prove it). Dark-flats are left alone: a
  dark frame does not depend on rotation.
- The angle comes from the lights the flats calibrate when those lights are
  at one orientation (a 180° flip counts as one) **and** were shot the same
  civil night. Otherwise it refuses and prints the `--deg` to use if you
  judge the match holds: two-target nights, flats shot the next afternoon,
  and flats the plan has parked on an older session all land here.
- Works in the import area, in staging, and in a filed library session (the
  one case where a library frame file is renamed). Ledger rows follow. After
  a library rename run `python3 refresh.py`.
- In the import area, clear the files off the capture device first, or CCC
  will copy the old names back beside the new ones.

Verify: run `python3 tools/flat_rotation_check.py --problems`; the set no
longer appears.

## Troubleshooting tools (`tools/`)

Read-only reports kept for the next time the same question comes up. They
change nothing and are safe to re-run; they are not part of any routine.

```
python3 tools/flat_rotation_check.py             # every flat set in the import area:
                                                 #   lights' angle, flats' angle, verdict
python3 tools/flat_rotation_check.py --problems  # only the sets with a finding

python3 tools/where.py "<file>"                  # one file: what its name parses to, what the
                                                 #   plan does with it, its ledger row or origin
python3 tools/where.py "<folder>"                # a folder: file counts grouped by outcome
python3 tools/where.py "<folder>" --verbose      # ...listing the files in each group
```

`where.py` (added 2026-12-11) is the first step for "why is this file or
night not in the plan?" and "is this old folder being checked?". It works on
a path in the import area (plan decision + ledger), in staging or in a
library (session + the import-area file it came from). `NO GRAMMAR MATCHES`
on the name line means intake cannot read the filename at all. It builds a
full plan for the source, so allow the time a plan takes, and do not run it
while an `--apply` is in progress.

`flat_rotation_check.py` (added 2026-12-11) uses intake's own grouping and
flat-hosting rules, so "the lights a flat set goes with" means the same
thing as in a plan. The plan's attention note covers only sets it is about
to copy; this lists every set, including nights already imported.

### How the star field moved during a night (`field_check.py`)

`field_check.py` (added 2026-12-31, prototype) answers "did the target change,
did the mount jump, is the field rotating?" from the stars themselves. Give it
one folder of light frames from one camera and one night. It only reads the
images; the one file it writes is the table named with `--csv`, and it refuses
to overwrite an existing file. It works anywhere a folder of uncompressed
`.fit`/`.fits` lights exists: import area, staging or library.

It needs NumPy, which the tracker's own environment does not have, so run it
with `uv`, which fetches NumPy by itself the first time (one line, from this
folder):

```
uv run --script tools/field_check.py "/Volumes/stream/Pictures Stream/Pictures to Import/Astro_imports/Mele2_data/NINA/Redcat51_minicam8/2026-11-08/LIGHT" --csv ~/Desktop/field_check_2026-11-08.csv
```

Verify: the last line says `Saved N rows`, where N is the number of frames it
could open. Options: `--jump 60` sets how many pixels in one step count as a jump;
`--start "2026-11-08T21:30"` and `--end "2026-11-08T22:30"` (local time) limit
the frames.

| Column | Meaning |
|---|---|
| `match` | 0 to 1, how well the stars line up with the previous usable frame. Unrelated fields score 0.02 to 0.05. A filter change lowers it |
| `step` | pixels moved since the previous usable frame, dithers included |
| `drift` | pixels from the first frame of this field, at the image center |
| `rot` | degrees turned since the first frame of this field |
| `stars` | stars matched to the previous usable frame |

| Flag | What it means | Where to look |
|---|---|---|
| `NEW FIELD` | no stars in common: new target, or pointing lost | the sequence; the frame's `RA`/`DEC` |
| `JUMP` | same field, moved further than `--jump` in one step | recenter, lost guide star, cable snag |
| `FLIP` | same field turned about 180 degrees | normal at a meridian flip |
| `HEADER MOVED` | recorded RA/Dec moved, the stars did not | mount sync or pointing-model change; the images are fine |
| `HEADER STAYED` | the stars moved, recorded RA/Dec did not | slipping clutch, loose saddle, bumped tripod |
| `SATURATED`, `FEW STARS` | frame cannot be measured, skipped | light left on; cloud, dew, focus, cover |
| `UNREADABLE` | the file could not be opened | network drive; open it in Finder |

On the dual rig, run it on both cameras: movement in both points to the mount,
movement in only one points to that scope or camera. The summary's hourly rates
are straight-line fits; read the rotation range too, because rotation is often
not steady.

| Message | Fix |
|---|---|
| `command not found: uv` | `uv` is not installed on this Mac; use mbpm1 |
| `Folder not found` | mount the drive; put the path in double quotes |
| `already exists. Choose a new name` | change the `--csv` file name |

Checked on synthetic frames with known movement and on the 2026-11-08
Redcat51 + minicam8 night (64 of 65 frames). Not yet checked on a real meridian
flip, a color camera's full night, or ASIAir files. It does not identify the
target; it only says whether frames show the same stars. Next steps:
docs/BACKLOG.md, "Track star-field movement frame to frame".

## Recording publishes & prints

No script — append a block to the session's or integration's `notes.toml` /
`integration.toml`, then `refresh.py`:

```toml
[[published]]
kind  = "astrobin"            # astrobin | social | other
url   = "https://astrobin.com/xyz/"
title = "M 81 — 8.5h RASA8"
date  = "2026-05-10"

[[printed]]
title = "Canon Selphy 4x6"
date  = "2026-05-12"
```

---

## Script reference

Commands at the tracker root — the ones you run:

| Script | What it does | Key flags |
|---|---|---|
| `refresh.py` | The one command: scan → dashboard + xlsx → mirror | `--no-scan`, `--no-mirror`, `--notes` |
| `intake.py` | Plan-first importer: device dumps → staged session folders (the step before preflight) | `--apply`, `--show-config`, `--reimport`, `--unmounted-ok` |
| `preflight.py` | Validate staged sessions; file the passing ones (merge entries go to their session in any mounted library; `--apply` refused while a library is unmounted) | `--apply`, `--force`, `--unmounted-ok`, `--staging`, `--library` |
| `worklist.py` | Print the Work Queue | `summary` (default) \| `capture coverage masters cull integrate restack edit all` |
| `integration.py` | Living multi-session integrations: `new` scaffolds, `mark` records what you stacked | `new --target/--rig/--span/--goal/--built/--apply` · `mark <dir> --apply/--clear` |
| `catalog.py` | File WBPP-built Bias/Dark masters next to their raws (rename to convention, sweep `master/`+`logs/`) | `--apply` |
| `promote.py` | Copy keepers into `Results/` | `--apply`, `--only` |
| `sweep.py` | Empty PI scratch folders (keeper-safe) | `--apply`, `--only`, `--promote` |
| `audit.py` | Deep Data Health audit (consistency anomalies; see docs/CHECKS.md) | `--summary`, `--no-fs`, `--db` |
| `redate.py` | Rename morning-dated sessions (audit `NIGHT_OF_DATE`) to their night-of date; fixes notes, pointers and the DB row | `--all`, `--sweep`, `--apply`, `--db` |
| `retarget.py` | Write a target name into light frames (blank `$$TARGETNAME$$` lights, or reassign a wrong name); registry-checked, ledger follows | `--target`, `--from`, `--all`, `--apply` |
| `rename.py` | Rebuild NINA default-pattern filenames (wrong profile) from the FITS headers; ledger follows | `--apply`, `--verbose` |
| `bootstrap.py` | Fresh start: stamp out the `_organization/` skeleton | `--dry-run` |

Machinery in `internal/` — chained by refresh or imported; run directly only when debugging:

| Script | What it does | Key flags |
|---|---|---|
| `internal/scan.py` | Scan → parse → SQLite only (no exports/mirror) | `--config`, `--no-validate`, `--quiet` |
| `internal/export_html.py` / `internal/export_xlsx.py` | Regenerate one output from the DB | `--db`, `--out` |
| `internal/populate_notes.py` | Back-fill moon/weather + stamp flats/bias matches into notes.toml (runs on every normal `refresh.py`) | `--dry-run`, `--no-weather`, `--only`, `--db` |
| `internal/validate.py` | Re-run the validation pass against the existing DB | `--db` |

The nine mutating scripts (`intake`, `preflight`, `catalog`, `promote`,
`sweep`, `redate`, `retarget`, `rename`, `angle`) log every `--apply` action to `_organization/dev/actions.log`
(see "The action log" above).
