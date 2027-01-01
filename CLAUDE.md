# Astrophotography Data-Organization Project

A folder-and-naming convention + a **built, working tracker** that makes a multi-year
deep-sky imaging library structurally queryable ("how many hours on M 81 this year and
lifetime?") without opening FITS headers. Migrated from Claude Cowork to Claude Code on
2026-06-25; the full system was consolidated into this folder on 2026-07-05.

## What lives where

- **This folder (`~/Projects/Astrophotography/` — settled 2026-10-18; the root
  `CLAUDE.md` one level above `_organization/` is the topic map for all AI tools and lists
  the retired paths — `~/ClaudeCode/Astrophotography`, `~/projects/astrophotography`,
  `~/Claude Cowork Projects/astrophotography` — none of which exist now)** = the *code,
  registry, DB, and outputs* — the whole
  management layer. It does **NOT** contain the image data.
  - `_organization/tracker/` — the Python pipeline + SQLite DB + generated outputs
    (see "The tracker" below). This is the **code home** — run the scripts from here.
  - `_organization/` (registry) — controlled vocabularies as *empty directories whose
    names are the data*: `filter_values/`, `scope_values/`, `sensor_values/`,
    `scope+sensor_values/`, `target folders/`; plus `locations.toml`, `plans.toml`,
    `target_goals.toml`, `calibration_thresholds.toml` (added 2026-07-10:
    [[threshold]] blocks — class/min_frames/refresh_days + optional camera/temp/gain/exp
    overrides; loaded each ingest, replaces the DB table; source of truth for
    below-threshold/stale-age classification. Plus, since 2026-07-11, the `[coverage]`
    recipe section — `require_bias = false`).
  - `_organization/tracker/templates/` (added 2026-07-11, git-tracked) — the **single
    canonical home for templates + fresh-start examples**: `notes.toml` (per-session
    notes skeleton; PostHaste stamps it into new session folders), `integration.toml`
    (manifest template), and `*.example.toml` starters for config/locations/goals/
    plans/thresholds. `bootstrap.py` stamps a fresh `_organization/` skeleton from
    them (registry dirs + one copy of each example; idempotent) — see USAGE.md
    "Fresh start". `config.toml` is now gitignored (per-machine); the repo is
    self-sufficient for a bare clone.
  - `_organization/reports/` — `Astrophotography_v2_organization_paper.docx` (the spec /
    peer-review draft, May 2026). Source of truth for conventions; read it for full detail.
  - `_organization/dev/` — intermediate working outputs (`session_inventory.csv`,
    `target_rollup.csv`).
- **Capture libraries** (the actual light frames, ~668 GB — NOT in this folder) live on
  external volumes, referenced by absolute path in `_organization/tracker/config.toml`:
  - Current year: Stream SSD — `/Volumes/stream/Pictures Stream/2026/_photography projects 2026-stream/As_Astrophotography 2026-Stream/`
  - Lifetime archive: Peak on Massif NAS — `/Volumes/peak/Pictures/Astrophotography/Astrophotography Library/`
  - Both must be **mounted** for the scan (`refresh.py` / `internal/scan.py`) to see real frames.

> There is no longer an `_organization` snapshot inside the Stream library (the
> `_`-prefixed copy was gone by 2026-10-16). The scan still auto-skips any top-level
> folder starting with `_` or `.`, so one could be re-created harmlessly if ever wanted.

> **`_Test Snapshot Library`** (Stream only, inside the working library; pointer in
> `config.toml` `[test_snapshots]`, decided 2026-10-20, documentation only) is the
> parking lot for outliers that are not data — filter/flat tests, daytime "lights",
> a stray frame, a camera tried once. The `_` prefix keeps it out of the scan, so it
> never reaches the DB, dashboard or totals; intake's quarantine/unattached/dedupe
> never look at it; nothing inside needs to conform. In and out are hand moves (out
> = via staging + preflight). Today it holds the 2026-04-23 M 95 585MC single frame,
> the two 2026-07-12/13 minicam8 daytime sets (100 blank-target "lights", formerly
> the plan's quarantine), and two `test minicam8` folders.

## Core conventions (summary — paper §5 has the authority)

- **Registry** `_organization/` holds controlled vocabularies as *empty directories whose names are the data*: `filter_values/`, `scope_values/`, `sensor_values/`, `scope+sensor_values/`, `target folders/`.
- **One truth for target names (decided 2026-07-10):** the registry `target folders/` is
  the single source of truth; **libraries carry NO empty target folders** (59 empty shells
  deleted from Stream+Peak 2026-07-10). A folder appears in a library only when
  `preflight.py --apply` files a session into it. Planned targets still show on the
  dashboard — ingest seeds them from the registry.
- **Target folder name:** `<catalog> <number> <common name>` e.g. `M 81 Bodes Galaxy`, `SH2 277 Flame Nebula` (single space after catalog; **Sharpless = `SH2 ###`** — decided 2026-07-08: all 16 Sharpless targets, both libraries, the registry, and ingest's catalog regex uniformly use `SH2`, which also matches the literature form Sh2-###. The rev-2 paper (2026-07-10) states `SH2` correctly. Do NOT rename folders to `SH 2 ###`; the catalog parser doesn't accept bare `SH`).
- **Session folder name (4 whitespace tokens):** `<Target_id_underscored> <Scope> <Sensor> <YYYY-MM-DD>` e.g. `M_81 RASA8 ASI2600MCAir 2026-04-19`. Date = the **night-of (civil night)** date, decided 2026-07-24: every frame captured between local noon on day D and local noon on D+1 belongs to the session dated D — a night whose only lights start after midnight still gets the evening's date, and all rigs of one observing night share one date. Filename stamps (ASIAir **and** NINA) are device-local — verified 2026-07-24 against library evening sessions; there is no UTC conversion anywhere (`frames.captured_at_utc` is misnamed — it holds local time; see BACKLOG). Only mtime-dated dslr card dumps need a zone (`[intake] timezone`, default America/Denver). ~19 historical hand-filed sessions carry the morning's date instead (audit's `NIGHT_OF_DATE` lists them); intake's ±1-day dedupe probe makes them safe against re-import.
- **Light-frame grammar (ASIAir):** `Light_{target}_{exp}s_Bin{N}_{cam}_gain{G}_{YYYYMMDD-HHMMSS}_[{rot}deg_]{temp}C_{counter}.fit`. Regex in paper Appendix B. Only `s`-unit (not `ms`) frames count toward integration. (History: a ZWO firmware epoch **2025-12-30 → 2026-03-05** wrote the angle *rot-first* — right after the target, before the timestamp — which broke Blink's alphabetical-by-name chronology because the plate-solved angle jitters ±1–2°. The one-time `fix_rotfirst_names.py` pass — PR #11, run 2026-07-15, retired to git history per the file_flats precedent — renamed all 5,294 such frames, incl. the epoch's `_Calibration Library` bias/dark sets, to the grammar above; `fits_parser` keeps the rot-first grammars 8/9 as a permanent safety net. Angle values were kept byte-identical: 180° jumps are real meridian-flip information.)
- **Calibration placement:** flats + dark-flats live *per session* (depend on focuser/dust/rotation); master darks + bias live in *camera-level libraries* elsewhere.

## Pipeline stages (reworked 2026-07-09)

**Planned(0) → Captured(1) → Culled(2) → Integrated(3) → Edited(4) → Published(5) → Printed(6).**
- **Culled** (was "Blink/Reject") = bad frames pulled to `Rejected/`; auto-set when a session
  has any rejected frames. No separate **Calibrate** stage — WBPP / PI Magic Studio roll flats +
  dark-flats in at integration time.
- **Integrated** = the session's/integration's `Results/` has files. The stacking **method**
  (PixInsight / PI Magic / other) is auto-detected from which working folder holds files and
  persists after cleanup. (Machine/PC is NOT tracked — deliberately removed.)
- Stage per session (viewed as a single-session integration) and per multi-session integration;
  a target's stage = the furthest any of its sessions/integrations reached. The dashboard's
  "Target/Session Image Processing" tables count each in every stage.

## Display style guide

**`_organization/tracker/docs/STYLE.md`** (git-tracked) governs how every tracker face
(dashboard, `worklist.py`, xlsx, future reports) shows data. Key rules: **Target ID**
(`M_81`) vs **Name** ("Bodes Galaxy") — a lone target column shows the ID labeled
"Target", tables with both label them "Target ID"/"Name"; **full words in column
headers** (Rejected/Library/Hours/Exposure — abbreviate only when space truly demands);
**no ALL CAPS or red** except act-now urgency (statuses are lowercase: `ok`, `to build`,
`to shoot`, `no master`, `stale (…)`); **exposures drop trailing .0**; **hours** round to
the nearest whole hour in summaries/totals and show `2h 30m` for per-item breakdowns;
**detail sections follow the pipeline flow** (planning + calibration actions first →
captured → … → printed), summaries up top, calibration/health panels at the end. Read
STYLE.md before adding any display surface.

## The tracker (BUILT — lives in `_organization/tracker/`)

One scan walks each configured capture library, regex-parses session + frame names, sums
by frame type, and upserts into SQLite. Three faces: **SQLite** (`tracker.db`, source of
truth) → **`.xlsx` export** → **HTML dashboard**. Schema in paper §8; sample queries in
Appendix C (`docs/queries.sql`).

**`_organization/tracker/USAGE.md`** (git-tracked, added 2026-07-11) is the operator
runbook — every script, its flags, and the setup / nightly / processing / cleanup
workflows in code boxes. Update it whenever a script's CLI changes.

**Layout (reorganized 2026-07-13, PR #9):** the tracker root holds only the user-run
commands plus config/outputs/templates/tests; **`internal/`** holds everything chained or
imported (astro_config, fits_parser, scan + schema.sql, the two exports, populate_notes,
validate, intake_scan, intake_ledger, build_paper.js); **`docs/`** holds the reference
reading (STYLE.md, BACKLOG.md, CHECKS.md, queries.sql, the paper PDF, figures/). Part 2
— **one-word verbs, PR #10, merged 2026-07-15**: `ingest.py`→`internal/scan.py`,
`file_masters.py`→`catalog.py`, `promote_masters.py`→`promote.py`,
`clean_processing.py`→`sweep.py`, `scrub.py`→`audit.py`, and
`new_integration.py`+`mark_integrated.py` merged into `integration.py` (subcommands
`new` / `mark`); `refresh.py`'s re-render flag is now `--no-scan` (was `--no-ingest`).

Key files in `_organization/tracker/`:
- `internal/astro_config.py` + `config.toml` (tracker root) — configuration. `config.toml`
  is the only thing that changes between machines: one `[[library]]` block per capture
  library (absolute path, role `working`/`archive`). astro_config finds the tracker root
  as its parent and `_organization` as its grandparent, so the folder can be moved freely.
- `internal/fits_parser.py` — reads FITS headers; single source of truth for the nine
  filename grammars (incl. the retired rot-first epoch's 8/9, kept as a safety net).
- `internal/scan.py` (was `ingest.py`) — the main scan → parse → upsert into SQLite.
  Skips top-level folders starting with `_`/`.` and the names in `SKIP_TOPLEVEL`.
- `intake.py` (**IN PRODUCTION — M6 cutover done 2026-07-25**; first production run:
  15 sessions / 2,252 files / 80.4 GB imported, filed, dashboard refreshed) —
  plan-first importer: CCC device dumps → staged session folders, the step *before*
  preflight. Plan is read-only and default; `--apply` = copy → sha256-verify →
  atomic rename → ledger row (row exists ⇔ verified copy exists); also `--census`,
  `--audit [--deep]`, `--reimport`, `[[ignore]]` blocks, and a census/plan equation
  that must balance (remainder 0 or exit 1). Library dedupe is by
  **frame-timestamp signature** with a **±1-day probe** (2026-07-24: catches
  night-of vs hand-named off-by-one dates — the M 63 near-miss; full match
  auto-skips, partial overlap holds, consecutive-night campaigns pass). Source
  layouts: `asiair`, `nina`, and `dslr` (bare card dumps, e.g. Canon R5 CR3s —
  night from mtime via `[intake] timezone`, semantics from the dump folder name;
  R5-through-ASIAir is just an asiair source). Preflight links back: per-session
  `from intake run N` provenance + a warning when intake's staging isn't the folder
  preflight scans. Imports `internal/intake_scan.py` + `internal/intake_ledger.py`.
  **The ledger (`_organization/intake_ledger.db`) is durable primary state — never
  delete casually (unlike tracker.db).** Config: `_organization/intake.toml` (prod,
  live since 2026-07-25: 5 sources incl. `r5card`, staging/ledger at defaults; the
  `intake.test*.toml` snapshot configs remain for dev). **Import root
  (2026-10-18):** `[intake] import_root` names the one folder the dumps live
  under and `[[source]]` paths are relative to it; a missing root stops every
  command with a renamed-vs-unmounted diagnosis, and any top-level folder there
  that no source covers is listed as *unconfigured* and blocks `--apply`
  (opt out per folder via `ignore_root_folders`). **Where flats go
  (decided 2026-10-19):** a flat set belongs to the same-rig (scope AND
  sensor) session on its own civil night if one exists, else to the most
  recent prior same-rig session however far back; never a later night. Plan
  first, then library. A host that already has flats still takes the set
  (flagged); a gap > 2 days gets an attention line. A library host becomes a
  calibration-only plan entry staged under the host's name and merged by
  `preflight.py --apply` (`MERGED`, file by file into an existing Flat
  folder). Unfiled flats of `already in library` sessions take the same path;
  present files report `already`. Plain-English version: docs/IMPORTING.md
  "Where flats go". Template:
  **Library darks/bias (2026-10-20):** a set with a derivable destination is
  staged at its library-relative path under staging
  (`_sessions to organize/_Calibration Library/Dark/…/Dark <night>/`),
  ledgered, deduped against every mounted library's set folder (`already`
  per file; partial sets merge), and filed by preflight (`FILED`/`MERGED`;
  camera checked against sensor_values, frames against the path's
  gain/exposure). Temperature bins follow `calibration_thresholds.toml`
  `[dark_bins]` (step 5, tolerance ±3, edge warning 1 — decided 2026-10-20):
  a set drifting past the tolerance is reported, never auto-filed as
  `ambient`; millisecond darks and unmapped cameras stay `reported only`
  with the reason. **Recovered frames of a filed session** (a retargeted
  stray; lights matched by capture time, flats by name) become a merge entry
  under the session's name — stamp-less Light/Flat folders — that preflight
  merges (`MERGED`; a same-capture-time duplicate is refused). Preflight
  looks for the session in EVERY mounted library (2026-10-21): a merge goes
  to the archive when that is where the session is, and a stamped folder
  whose name exists in any library is a collision. New sessions still file
  into `--library` (the working one). **Unmounted-library guard (2026-10-21):**
  both `intake.py --apply` and `preflight.py --apply` refuse while any
  configured library is not mounted (dedupe and the session search would be
  blind: a night filed on Peak would be copied and filed again on Stream);
  `--unmounted-ok` overrides and is written to the action log. Tests in
  `tracker/tests/` (pytest, 218).
  Runbooks: docs/IMPORTING.md (narrative manual), USAGE.md (reference).
- `integration.py` — living multi-session integrations: `new` scaffolds one,
  `mark` records what you stacked into its master (see below; absorbed the former
  `new_integration.py` + `mark_integrated.py`).
- `catalog.py` (was `file_masters.py`, added 2026-07-12) — file WBPP-built **calibration** masters: after
  a WBPP run on a Bias/Dark set, moves the `master/master….xisf` output up next to the
  raws renamed to the convention (`masterBias_{Camera}_{gain###|ISO####}_{date}.xisf` /
  `masterDark_{Camera}_{exp}_{gain###|ISO####}_{temp}_{date}.xisf` — tokens from the
  tree position; ASIAir-named sets dated by their newest frame) and sweeps the WBPP
  `master/`+`logs/` scratch that ingest would otherwise see as phantom sets. Preview
  default, `--apply`; idempotent/batch-friendly — stack N sets, run once.
- `promote.py` (was `promote_masters.py`) — copy keepers (the integrated master **and**
  any `.psd` edit) out of the working folders into `Results/` (see the folder model
  below); run before `sweep.py`.
- `preflight.py` — validate staged sessions in `_sessions to organize` (and, since
  2026-10-20, the staged `_Calibration Library` tree of dark/bias sets); **`--apply` files the
  passing ones** (creates the target folder from the registry when the library lacks it;
  `--force` includes WARN sessions; FAILs never move).
- `internal/populate_notes.py`, `sweep.py` (was `clean_processing.py`),
  `internal/validate.py`, `audit.py` (was `scrub.py`) — notes / cleanup / validation /
  deep Data Health audit.
- `redate.py` (added 2026-10-19) — renames a session the audit flags
  `NIGHT_OF_DATE` (hand-filed with the morning's date) to its night-of date:
  folder + notes/Results/.pxiproject/dated exports, blanks `[sky]`/`[weather]`
  for refresh to refill, rewrites other sessions' hand `flats =` pointers,
  updates the `tracker.db` row in place. Preview default, `--apply`, `--all`,
  `--sweep` (empties PI scratch first; refused while a keeper isn't in Results).
  Refuses when the corrected name already exists (a hand duplicate — e.g. the
  two M 36 2026-02-06/07 folders hold the same 55 frames with different culls).
- `retarget.py` (added 2026-10-20) — writes a target name into light-frame
  files: the blank-target lights the plan quarantines (NINA `$$TARGETNAME$$`,
  a sequence's first exposure) or a wrong name (`--from "M_12 adjacent"
  --target "M 12"`; `--all` for every light; a file path = that one frame).
  Rewrites ONLY the target token
  (round-trip parsed to prove it), registry-checks the new name (refuses
  with the folder to create / did-you-mean), leaves flats/darks/snapshots
  alone, renames a staged session folder along with its frames, re-paths
  ledger rows of already-imported files, and refuses a filed library session
  (BACKLOG). The one deliberate exception to "frame files are never
  renamed": a user-run rewrite of the target token, nothing else. Preview
  default, `--apply`. Plate-solve workflow (nova.astrometry.net) in
  docs/IMPORTING.md "A light with no target name".
- `rename.py` (added 2026-10-21) — rebuilds filenames NINA wrote in its
  stock pattern (wrong profile picked: `2026-10-20_22-40-37__-20.00_180.00s_0000.fits`)
  from the frames' FITS headers, in the rig's NINA v2 form. Those names match
  no grammar, so intake never sees the lights (plan `ignored`, no session for
  the night, the night's flats hosted on an earlier session). Only default-shape
  names are touched; name-vs-header cross-checks and a round-trip parse guard
  each rename; snapshots (NINA: IMAGETYP LIGHT + OBJECT "Snapshot") and
  already-parsable names are left alone; filed library sessions refused; the
  ledger follows (shares `retarget`'s apply path). Preview default, `--apply`.
  First case: the 2026-10-20 NGC 7380 Mele1 night (124 lights, gain 100 vs
  the profile's 125).
- `angle.py` (added 2026-12-11) — writes a rotator angle into flat names that
  carry none (NINA's empty `_deg_` when the rotator was not connected for the
  flat wizard). Angle from the lights when they are at one orientation and the
  same civil night, else `--deg` (the operator's judgement call; the preview
  says so). Flats only; dark-flats need no angle. Works in the import area,
  staging and a filed library session — the one library frame rename allowed.
  Shares `retarget`'s apply path; ledger follows. Preview default, `--apply`.
- **Dark-flats shot on a later night (decided 2026-12-11):** a dark under
  30 s on a night with no flats of its own joins the most recent earlier flat
  set of that camera when the exposure is equal; no skipping back past a flat
  set, never a later one. The record takes the flats' night (`shot_night`
  keeps its own) and the plan notes it (`adopt_late_dark_flats`).
- **Flat notes in the plan (added 2026-12-11, notes only, never a block; for
  sets the run copies):** dark-flats at the wrong exposure (a dark under 30 s,
  `SHORTEST_LIBRARY_DARK_S`, beside flats with no dark-flats is held out of
  the dark library); flat vs dark-flat counts differ; flat rotator angles
  empty, at an angle no light used, or a light angle with no flats (2°
  tolerance, 180° flip allowed, compared across the rig's sessions that
  night). `tools/flat_rotation_check.py` reports the angle check for every set
  in the import area. `tools/` (new) holds read-only troubleshooting reports; `tools/where.py
  <file|folder>` says what the name parses to, the plan's decision and the
  ledger row or origin — the first step for "why is this not in the plan?".
  `tools/field_check.py` (2026-12-31, prototype; needs NumPy, so run with
  `uv run --script`) measures star-field jumps, drift and rotation across one
  night's lights; next steps in BACKLOG "Track star-field movement".
- **Rejects: NINA's `BAD_` marker and the folder's case (2026-12-12).** Every
  grammar accepts an optional leading `BAD_` (group `marked`; NINA's Image
  History thumbs-down). A marked light is rejected wherever it sits; intake
  stages it into the session's `Rejected/` (name unchanged), a marked flat/dark
  is quarantined, preflight warns when a marked frame sits outside `Rejected/`.
  The reject folder is matched by whole path component, case ignored
  (`fits_parser.in_rejected_dir`; PixInsight writes `rejected`). Tests:
  `tests/test_reject_marker.py`, built on the nine real November frames.
- **NINA v2 grammar: the `_HFR{}_RMS{}` block is optional (2026-12-11)** so a
  per-type FLAT/DARK/BIAS pattern in NINA can end `…deg_{temp}C_{filter}_{idx}`.
  Existing library names are untouched; both forms parse.
- **Action log (added 2026-07-12):** the nine mutating scripts (`intake`, `preflight`,
  `catalog`, `promote`, `sweep`, `redate`, `retarget`, `rename`, `angle`) append every `--apply`
  action (move/rename/copy/delete, full paths) to `_organization/dev/actions.log`
  via `astro_config.log_actions()` — append-only, tiny, previews write nothing.
  Printed output uses `→` (never ASCII `->`, which sheds stray empty files if a
  report line is ever pasted into a shell — the 2026-07-12 0-byte-strays incident).
- `internal/schema.sql` — SQLite schema (`targets`, `sessions`, `frames`, …); read at
  scan runtime, so it lives beside `internal/scan.py`.
- `internal/export_xlsx.py` → `Astrophotography tracker (generated).xlsx` (at tracker root).
- `internal/export_html.py` → `tracker_dashboard.html` (at tracker root).
- `internal/build_paper.js` — regenerates the spec docx (into `_organization/reports/`).
- `tracker.db` — the populated database, at the tracker root. **Last full run: 2026-07-25.**

**To run — one command:** `cd "~/Projects/Astrophotography/_organization/tracker"` with
Stream + Peak mounted, then `python3 refresh.py` — it chains `internal/scan.py` (rescan → DB) →
`export_html.py` + `export_xlsx.py` (regenerate dashboard + xlsx) → copy both to the
`[mirror]` folder in `config.toml` (OneDrive). Flags: `--no-scan` (only re-render, e.g.
after editing a manifest) and `--no-mirror`. The chained scripts still run standalone
(`python3 internal/scan.py` etc.); the scan alone only updates the DB (exports/mirror are
the separate steps refresh bundles).

**Offline copy:** `~/Library/CloudStorage/OneDrive-Personal/Hobbies/Astrophotography/` holds
the two viewable outputs (`tracker_dashboard.html` + generated `.xlsx`) plus the
hand-maintained master `Astrophotography processing tracker.xlsx`, for when Stream/Peak are
dismounted. Re-copy those two after any pipeline re-run to keep the mirror current.

## Processing method + target goals (auto / file-based)

- **How something was stacked** (PixInsight / PI Magic / other) is **auto-detected** from
  which working folder holds files — no manual flag, no machine tracking. Shown as the
  "Method" column on the Sessions and Integration tables. Persists after cleanup.
- **Target goals** live in **`_organization/target_goals.toml`** (`[[goal]]` blocks:
  `target` = folder name, `hours`, optional `priority`). Loaded each ingest into
  `target_goals`; drives the Target goal progress bars and the Targets-table % column. A
  target's goal is a *planning* decision, so it belongs here rather than in a capture folder.
- **Planned targets** (registry `target folders/` entries with no sessions yet) show up in
  the Targets table at the "Planned" stage.

## Work Queue — decision support (what to do next)

The dashboard's work lists (and the **`worklist.py`** CLI) turn the pipeline into
next-actions, all derived from the files — no separate to-do list to maintain. Since
2027-01-01 the dashboard is **tabs by pipeline stage** (Overview → Plan & capture → Cull →
Integrate → Edit & publish → Calibration → Sessions → Data health; one self-contained file,
Chart.js built in from `internal/vendor/`, tab name in the address such as `#cull`). Each
list below is a sortable, filterable panel on its stage's tab; the Overview shows every
list's count as a link:

- **To cull** — captured sessions not yet culled. *Culled is automatic:* a session counts as
  culled once it has rejected frames OR has been integrated (WBPP/PI Magic cull at stack time).
  Only the rare "reviewed, kept every frame, not yet stacked" night needs a hand edit: every
  session `notes.toml` carries a pre-seeded top-level `culled = false` — flip it to `true`
  (backfilled into all 222 sessions 2026-07-11; new sessions inherit the line from
  `_organization/tracker/templates/notes.toml`, which PostHaste stamps into new session folders).
  The tracker only reads the flag, never writes it.
- **To integrate** — culled sessions not yet stacked.
- **To edit** — finished images (sessions or integrations) integrated but not edited.
- **Restack** — integrations flagged stale (captured data newer than the built master).
- **Capture more** — targets under their goal hours, or planned targets with no sessions.
- **Build masters** — Dark (and, if the recipe requires bias, Bias) calibration sets that
  have raws but no master file yet.
- **Coverage** — light combos (camera/gain/exp) needing calibration attention (shoot,
  build, or stale) — from `v_light_calibration_coverage`.
- **`see notes` marker (added 2026-07-11):** any session row in To cull / To integrate /
  To edit with open `[future_processing]` todos in its notes.toml shows `see notes`
  (dashboard pill + worklist.py column). Built after PI Magic Studio failed stacks
  (M 82, M 101) that left no file trace in the session folder (scratch was on the
  Alienware) — the note is the only durable failure record, so the queue surfaces it
  where the re-run decision happens. Clears when the todo line is deleted.

CLI: `python3 worklist.py` (summary) · `worklist.py cull` · `worklist.py masters` ·
`worklist.py coverage` · `... all`.

## Publish / print ledger (a record, not a worklist)

Publishing and printing are **records of what you've done, with links** — not pipeline gates,
and you do them selectively. Any **finished image** (a single session OR an integration) can
have **multiple** publish/print entries over time. They live in the toml as repeatable blocks
and ingest reads them into the `publications` table:

    [[published]]
    kind  = "astrobin"        # astrobin | social | other
    url   = "https://astrobin.com/…/"
    title = "M 81 — 8.5h RASA8"
    date  = "2026-05-10"

    [[published]]
    kind  = "social"
    title = "DAS ASIG monthly meeting"   # url optional
    date  = "2026-08-05"

    [[printed]]
    title = "Canon Selphy 4×6"           # free text; a later metal print is another block
    date  = "2026-05-12"

The dashboard shows a **Published** and a **Printed** ledger (flat, sortable, with clickable
links). The `published`/`printed` stage flags are *derived* from "has ≥1 entry" — never set by
hand. A single night you publish is represented as a **1-session integration** so there's one
ledger.

## Calibration (organize by reusability)

- **The `_Calibration Library` holds ONLY Bias + Dark.** (History: the 169 GB legacy
  `Flat/` tree moved to `_Flat older/` 2026-07-10; on **2026-07-12** the one-time
  `file_flats.py` pass — retired after running, in git history — filed those sets
  into their sessions: 83 sets ~166 GB moved by rig+date with ±1 day for next-morning
  flats, 53 shared-night sibling pointers stamped, 2 MD5-verified duplicates deleted,
  and the 2 orphan sets + `_Flat older/` itself deleted. There is no flat library and
  no tracker code that scans for one. The two empty `_Calibration Library` marker
  folders — `Flat Dark Flat with session`, `Light with session` — are convention
  documentation, not data. `calibration_masters` rebuilds per library each ingest so
  moved sets can't linger.) **Bias + Dark** are reusable across sessions (per
  camera/gain/temp/exp) → live in `_Calibration Library` and are worth **pre-producing into masters once**. Drop the produced
  `master*.xisf` **into the same set folder** (human-readable — raws + master together).
  "Has a master" is detected **from that file's presence**, not the path. The **Build masters**
  worklist lists every Bias/Dark set still lacking one.
- **Flat + Dark-Flat** are session-specific (dust/focus/rotation) → stay **with the session**;
  don't library-ize them (paper §11's flats question: **decided 2026-07-12, per-session**).
  For a multi-target night sharing one flat set, ONE host session holds the set and the
  others point at it in `notes.toml`: `[calibration] flats = "<host session folder>"`
  (section added to the notes template 2026-07-12).
- **Flats column (added 2026-07-12; closest-flat logic same day, PR #3):**
  `resolve_flats()` in ingest derives, for every session, where its flats live — `here`
  (in the folder) → `with sibling` (notes pointer, or auto: same-rig session holding
  flats on the same date **or the day after** — the next-morning-flats ±1-day
  convention; shown as `with M_44`) → `nearest` (no flats shot for this session;
  flats_ref names the most recent same-rig flat set strictly *before* the capture date —
  later sets never match, dust/rotation state must predate the lights; shown as
  `nearest M_44 (5d prior)` with the day gap) → `none` (the rig has no flats on/before
  that date). Faces: Sessions table on the dashboard (searchable, since the sessions
  filter now matches ALL columns — that same fix made dates like `2024-06-01`
  filterable) and the xlsx Sessions sheet (Flats Source + Flats Location columns).
- **Bias match column (added 2026-07-12, PR #5 — bias parity with the Flats column):**
  `resolve_bias()` in ingest derives, for every session, the nearest matching bias set —
  `here` (bias frames in the session folder, rare) → notes pointer (`[calibration]
  bias = "<library set>"` pins a specific set; trailing-path form OK, a stale pointer
  falls through to auto) → `master` (newest `_Calibration Library/Bias` set for the
  session's camera+gain holding a built master; shown as `master 2026-04-18`) → `raws`
  (matching raws, master not built) → `none`. **Newest set wins regardless of date**
  (deliberate difference from flats' strictly-before rule: bias is time-stable — no
  dust/rotation constraint — and a restack today loads the best bias owned now; decided
  2026-07-12). Gain = the session's most-common kept-light gain. Informational
  regardless of `require_bias` — the column answers "if I want a bias, which one?",
  the coverage panel still answers "must I have one?". Faces: Sessions table Bias
  column (dashboard), xlsx Bias Source + Bias Location, and — new for flats too —
  `populate_notes.py` (part of every normal `refresh.py` run since 2026-07-25;
  `--no-notes` skips) stamps tracker-owned
  `flats_match`/`bias_match` keys into every session's `[calibration]` (refreshed
  every run from the last ingest, inserted when a file predates them; the hand
  pointers `flats`/`bias` are never touched). First run 2026-07-12: 206 `master` /
  16 `none`; all 222 session notes stamped.
- **Light↔calibration coverage report (built 2026-07-10, reworked 2026-07-11):**
  `v_light_calibration_coverage` answers "does the data I actually captured have matching
  bias/dark masters?" For every (camera, gain, exposure) combo the kept lights use, it
  matches library darks (same camera/gain/exp, set temp within **±5 °C** of the light's
  sensor temp; a set with no temp folder — e.g. uncooled DSLR — matches any) and bias
  (same camera **+ gain** — bias is gain/ISO-dependent; since the 2026-07-11 reorg the
  bias library is gain-foldered — `Bias/{Camera}/{Gain###|ISO###}/{YYYY-MM-DD}`, per the
  `!Camera` template — and ingest reads gain from the folder; old-style flat sets still
  parse via `detect_set_gain()` frame-name tokens, and a set with no readable gain
  matches any). The camera key is the session's **sensor** —
  the registry name, which also names the calibration camera folders. Statuses (lowercase):
  `ok` (a fresh master covers every sub) / `to build` (raws on hand, master not built) /
  `to shoot` (some subs have no matching data) / `stale (new raw|age)` (mastered but
  superseded or aged, per `v_calibration_needs`) / `n/a` (bias not in the recipe), plus
  `dark_low`/`bias_low` flags for matched raw sets under min_frames. **This is the single
  calibration surface** — the old supply-side "Calibration status" dashboard panel was
  merged into it 2026-07-11 (CAL_* findings now render as the coverage panel's footer;
  `v_calibration_needs` still exists, feeding staleness, the xlsx Calibration sheet, and
  the KPI). Faces: dashboard "Light ↔ calibration coverage" panel, xlsx "Light Coverage"
  sheet, `worklist.py coverage`. Flats deliberately unmatched (per-session).
- **Calibration recipe switch (2026-07-11):** the `[coverage]` section of
  `calibration_thresholds.toml` declares the workflow. `require_bias = false` (Steve's
  setting — matched darks + dark-flats, no bias) makes coverage show bias as `n/a` and
  drops bias sets from the Build-masters queue; flip to true to demand bias per
  camera+gain again. Loaded each ingest into the 1-row `coverage_settings` table.
- **Calibration folders are registry-validated (2026-07-10):** `validate()` checks each
  Bias/Dark camera folder and each Flat `{Scope}_{Sensor}` combo against
  `sensor_values`/`scope_values` (`CAL_UNKNOWN_CAMERA`/`CAL_UNKNOWN_SCOPE` warnings). All
  CAL_* findings display in the dashboard's Light↔calibration coverage panel (they're
  filtered out of Data Health by design).
- **Dark-library parsing gotcha (fixed 2026-07-10):** dark sets that carry params in the
  ASIAir-style leaf name (`Dark_300.0s_Bin1_2600MC_gain100_-20.0C` in the "DARK library"
  folders) parse gain/temp/exp from the name when the `{Temp}/{Gain}/{Exp}` tree doesn't
  provide them. Also: the `calibration_masters` upsert now refreshes ALL filesystem-derived
  fields on re-ingest — before this, a `master*.xisf` dropped into an already-known set
  folder never flipped `is_generated_master`.

> These decisions were folded into the rev-2 paper (2026-07-10); CLAUDE.md and the paper
> now agree.

## Folder model inside a session or integration

- **Raw data** lives in `Light/` + the calibration folders (never touched).
- **`{name} Results/`** holds the keepers: the integrated **master** file *and* the
  flat exports (PNG/TIFF/JPEG, edit variations) — things other programs can open.
- **`PI Process/` + `PI Magic/`** are recreatable **scratch** — PixInsight/PI Magic
  Studio intermediates. `sweep.py` empties these to reclaim space.

The one rule tying it together: the **keepers** (the integrated master and any `.psd`
edit) must reach `Results/` before the working folders are swept. `promote.py`
does that copy (finds keepers in the working folders and copies them to `Results/`);
`sweep.py` **won't empty** a container whose keeper isn't in `Results` yet
(it skips + reports, or `--promote` copies first). So a cleanup can never lose a master
or an edit. (You can have PI Magic Studio emit the `.psd` with the run so it promotes
alongside the master.)

## Multi-session integrations (living, rule-based)

A multi-session (or composite) integration is a folder under
`{Target}/integrations/{target_id} {rig|composite} {span}/` with its PixInsight
project, a `{name} Results/` master, and an `integration.toml`. One **living**
folder per rig+span — you re-stack it in place as nights are added; no version churn
(reserve `… v1` folders for frozen published snapshots).

The manifest has two halves:
- **`[membership]`** — the rule the tracker resolves every ingest. `mode="auto"`
  (default) picks members by `rig` (scope+sensor; omit for a composite) + `span`
  (`2026` | `2024-2026` | `all`), minus `exclude`. Optional `goal_hours`. This is
  **available** — grows automatically, nothing to maintain.
- **`[built]`** — `sessions = [...]` you actually stacked into the current master +
  `built_machine`. This is **built** (truthful, since you recorded it).

The tracker derives, per integration: **available hours** (rule-matched kept lights),
**built hours** (`[built]` kept lights), **data_through** (newest built night's capture
date), and **stale** (sessions captured but not yet stacked). All shown in the dashboard
+ xlsx Integrations tables. Hours exclude `Rejected/` subs (same as sessions), and reflect
*your* reject decisions, not PixInsight's internal integration-time rejection.

Workflow:

    # once — scaffold the living integration (previews matches; --apply creates it;
    # --built for a retroactive scaffold around an existing master: also records
    # today's matches in [built], replacing the mark step. Never --built
    # before stacking — a prefilled [built] silences the Restack signal.)
    python3 integration.py new --target "M 81 Bodes Galaxy" \
        --rig "RASA8 ASI2600MCAir" --span all --goal 50 --apply
    # after each PixInsight/PI Magic stack — record what went in (stamps this PC)
    python3 integration.py mark "<integration folder>" --apply
    # then re-ingest; dashboard shows built/available/goal/stale

On a machine without the scripts, hand-edit the manifest's `[built]` section. Template:
`_organization/tracker/templates/integration.toml`.

## Current state (last full run: 2026-07-25, Stream + Peak)

236 session folders · **~706 hrs kept deep-sky integration** (10,529 kept lights) ·
1 multi-session integration · validation clean · health findings 0.
**2026-07-25 — M6 production cutover:** first production intake run imported the
15 backlogged sessions (nights 2026-07-10 → 07-14: M 5 RASA8 ×5, M 13 Pleiades111
×4, M 12 HAC125DX ×4, M 12_adjacent minicam8 ×2; 2,252 files, 80.4 GB,
hash-verified, intake ledger run 1), preflight filed all 15, full refresh + mirror
clean. Kept hours down from 725.0 despite +43 h imported — Steve's ongoing culling
(same pattern as the 751→725 drop). Three hand-dropped folders remain in
`_sessions to organize` as expected FAILs (`2600 darks bias too hot`,
`test minicam8` ×2) — Steve to file/delete by hand. Earlier state (2026-07-15 run:
222 sessions / 10,351 kept / 725.0 h): the rot-first rename pass ran (PR #11 — see the
light-frame-grammar note in Core conventions: 5,294 files, 0 rot-first names remain,
total light count unchanged) and the script was retired (PR #12); the kept-hours drop
from 751.25 is Steve's culling of ~372 frames (~26 h) into `Rejected/`, not the rename.
The one-word-verbs cleanup (PR #10) also merged 2026-07-15 — see Layout for the
rename map. Earlier state (2026-07-12 run: 10,723 kept / 751.25 h):
2026-07-12 flats filed into sessions (see
Calibration section): Flats column reads `here` 117 / `with sibling` 58 / `none` 47;
`_Flat older/` deleted (2 orphan sets discarded). With the closest-flat logic (PR #3,
2026-07-12, verified in-branch against Stream+Peak) that becomes `here` 117 /
`with sibling` 68 (+10 day-after matches) / `nearest` 32 / `none` 5 (spotting scope,
Borealis, 6se R5, the Tsuchinshan-ATLAS one-off, and one 2024 CanonR5 night whose only
flats came 9 days later). Sessions-table filter now searches every column, so dates
(`2024-06-01`, `06-01`, `2024`) filter. First two **dark masters** built (WBPP,
2026-07-11) and filed by `file_masters.py` (now `catalog.py`) 2026-07-12: ASI585MCPro -10C
300s at Gain0 + Gain252 (their WBPP `master/`+`logs/` phantom subfolders swept, plus
3 leftover bias `logs/` folders); calibration sets 78 (9 bias + 69 dark).
2026-07-11 bias overhaul, complete: bias library
culled to newest set per (camera, gain/ISO) — 9 sets kept, 52 deleted (~109 GB
reclaimed incl. the 59 GB 2021 R5 pile) — then **all 9 sets mastered** (WBPP), each
master renamed `masterBias_{Camera}_{gain###|ISO####}_{date}.xisf` and filed with its
raws (never in a separate `master/` folder), and the whole tree reorganized to
`Bias/{Camera}/{Gain###|ISO###}/{YYYY-MM-DD}` per the `!Camera/gain/[Date]` template
(ingest's bias scanner updated to read gain from the folder level; CanonR5's inner
ASIAir set folders flattened away). Coverage: 24 light combos; bias `n/a` everywhere
(require_bias = false); darks 15 to shoot / 9 to build (the two -10C masters cover
the -10C subs; most ASI585MCPro lights are -20C — those sets are next to master).
PoseidonCPro and minicam8 have no dark data at all.

## Known cleanup (one-time rename pass — paper §10) — COMPLETE (verified 2026-07-08)

Every §10 item is resolved: Triangulum typo fixed; `NCG 1931`/`emmision` merged into `NGC 1931 emission nebula`; no double-space names remain; Moon registry entries now match the libraries (`Moon Daytime`/`Moon Nighttime`); `NGC 2623 Arp 243` unified; `NGC 1909` folded into `IC 2118 Witch Head Nebula`; no truncated sensor tokens (`2600`, `ASI2600MC`) in any session; `ASI2600MCPro` registry add is moot (0 sessions reference it). The one deliberate deviation from the paper: Sharpless stays `SH2 ###` (see conventions above). Full ingest 2026-07-08: **0 errors, 0 warnings**.

## Backlog + open design questions

**`_organization/tracker/docs/BACKLOG.md`** (git-tracked, added 2026-07-11) is the feature
backlog: things considered or designed but not built (masters shelf, calibration
lineage table, paper §11 questions). Check it before
re-designing something, add deferred designs to it, and move shipped items to its
Done section. Paper §11's open questions (flat library, field-name folders,
temp/gain in names, publish/print stages, civil vs astronomical date) are mirrored there.

## Version control

**Git repo lives here in `_organization/tracker/`** (initialized 2026-07-05).
Tracks code + templates — Python pipeline, `internal/schema.sql`, `docs/queries.sql`,
`templates/` (canonical notes/integration templates + `*.example.toml` fresh-start files),
`tests/`. `.gitignore` excludes the per-machine `config.toml` (start from
`templates/config.example.toml`; `bootstrap.py` copies it) and the derived/large
artifacts: `tracker.db`, the generated `.xlsx`, `tracker_dashboard.html`,
`__pycache__/`, `.DS_Store`, `.Rhistory`, `node_modules/`, `package*.json`. The capture
libraries and image data are outside the repo entirely. **Remote:** PUBLIC GitHub repo
`sstanzel/astrophotography-tracker` (public since 2026-07-10; README carries the paper
title, dashboard figure, and paper-PDF snapshot — re-copy those when the paper
regenerates). **Current branch state (2026-07-25):** **PR #14 merged — `main` is current** and
carries the full intake line (importer M0–M6 + the July reorg/verbs/rot-first work);
the checkout is on `main`; the `intake` branch is deletable. (GitHub's merge button
falsely reported the PR CONFLICTING — its server-side merge can't follow the
flat→`internal/` renames; the merge was done locally, cleanly, and pushed.) Parallel-agent convention: each agent works
in its own worktree on its own branch, PRs are the merge points, Steve merges. Additional change-management
copies: the OneDrive outputs mirror (the `_organization` snapshot on Stream no longer exists).

## Related

- NotebookLM **"Dual Narrowband Astrophotography Processing Guide"** notebook (~93 sources) holds processing best practices, including a grounded write-up on multi-night integration (re-integrate from scratch vs. combine masters). Query it via the `notebooklm` MCP for processing questions.
- Global context + working preferences: `~/.claude/CLAUDE.md` and `~/.claude/projects/-Users-stevestanzel/memory/`.
