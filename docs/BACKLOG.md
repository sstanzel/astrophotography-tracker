# Backlog

Features considered — some partially designed — but not yet built. The point of this
file: future sessions can pick an item up without re-deriving the thinking. When an
item ships, move its entry to the **Done** section at the bottom (one line + date)
rather than deleting it, so "have we already talked about this?" stays answerable.

Format per item: status (`idea` → `designed` → `deferred`/`ready`), date last touched,
and enough of the design sketch to resume cold.

---

## Intake: other capture types from Astro_imports (solar / planetary / lucky imaging)

**Status:** idea · 2026-07-24

Intake currently understands two layouts (asiair, nina) and stages deep-sky
sessions only. The import area also receives — or will — solar and planetary
captures from **ASICap, FireCapture, and SharpCap**. Questions to answer
before building: each program's folder/naming grammar; video formats (SER/AVI
lucky-imaging runs are one big file, not frame sets — hashing and dedupe
semantics differ); targets are Sun/Moon/planets (other-capture buckets, not
the deep-sky target registry — how do they map to `So_Solar…`-style library
folders?); rigs often differ (barlows, solar filters, cameras shared with the
guide fleet). Likely shape: per-program `layout =` values in [[source]] plus
an other-capture staging path, reported in their own plan section. Survey the
actual Astro_imports contents first — inventory what the programs really
write before designing.

## Intake ledger: reconciliation vs culled frames + row archiving

**Status:** noted · 2026-07-24

Two aging concerns for the production ledger, neither urgent:
(1) **Culling breaks filed-path resolution** — reconciliation resolves a
filed row at `<library session>/Light/<name>`; once a frame is culled to
`Rejected/` that exact path is gone and the row would raise a false
"neither staging nor the library" line. Fix when it first bites: also check
`<session>/Rejected/<name>` (and sweep-deleted scratch never enters the
ledger, so only culling matters).
(2) **Reconciliation cost grows linearly** — one stat per ledger row per
plan run, against the library (often NAS) once sessions are filed. Fine for
years at Steve's volume (~tens of k rows); if plan runs slow past ~100k
rows, add an `archived` flag set after N consecutive verified passes and
skip archived rows in the walk (--audit still checks everything).

## Mono flat days: filter-aware flats + bidirectional nearest (minicam8)

**Status:** designed · 2026-07-24 · *placement half shipped 2026-10-19* (the
±1-day host rule, see "Unattached session calibration" below); the
`resolve_flats()` filter-awareness and bidirectional-nearest halves remain.

Motivating case: `Mele2_data/NINA/Redcat51_minicam8/2026-07-11/` — a full-wheel
flat day with no light session that night for the rig. `FLAT/` = 33×7 filters
(L/R/G/B/H3nm/O3nm/S3nm, FlatWizard per-filter exposures 0.07–6.34s, gain 78);
the sibling `DARK/` folder is really the **dark-flats** (231 frames whose
exposure+filter match the flats one-for-one — NINA's Flat Wizard labels them
`DARK_FlatWizard`). Currently surfaces in intake's *unattached* bucket — correct
flag, nothing lost, out of crawl-phase scope. Design, decided with Steve:

- **No per-filter subfolders, ever.** WBPP groups by FITS keywords
  (FILTER/EXPTIME/GAIN/BINNING), not folders — one FLAT folder per set stands.
  Folder structure serves humans + tracker matching, never the stacker.
- **Classifier rule (intake/fits side):** a `DARK_FlatWizard` frame whose
  (exposure, filter) matches a FLAT in the same night folder is a `dark_flat`,
  not a dark — keeps 0.07–6.34s pseudo-darks out of dark-library matching.
  `frames.filter` already exists (nina_v2 grammar) — no schema change.
- **Placement:** per-session convention stands; no flat library revival. A flat
  day files into the **nearest same-rig session within ±1 day** as host
  ("morning-of" joins "morning-after" as a legal attachment — the 07-11 set's
  frames are stamped morning 07-12, host = the 2026-07-12 night); siblings use
  the existing notes pointer. No session in window → stays in intake's held
  bucket (rename from "unattached" for this case).
- **`resolve_flats()` gains:** (1) *filter-awareness* for mono — requirement =
  distinct filters of kept lights, coverage = needed ⊆ set's filters; display
  `with 07-12 (7/7)` / `nearest 07-11 (missing S3nm)`; OSC = degenerate
  one-filter case, unchanged. (2) *bidirectional nearest*: prefer strictly-before
  (unchanged), but when nothing precedes, fall back to nearest full set AFTER,
  bounded (~14d), labeled `nearest 07-11 (3d later)`; bound + enable live in
  `calibration_thresholds.toml` beside the other recipe knobs. Rationale: the
  strictly-before rule encoded dust-predates-lights, but a filter-wheel rig
  drifts slowly and a full-set anchor days later beats `none`.
- Out of scope, unchanged: coverage panel stays bias/dark only; Bias/Dark
  master conventions untouched.

## Masters shelf (`_Masters/` derived WBPP convenience folder)

**Status:** designed, deferred · 2026-07-11

Problem: setting up WBPP means burrowing into deep set folders
(`Dark/{Camera}/{Temp}/{Gain}/{Exp}/{date}/`) and picking one `master*` file out of
100+ raws. Design decided:

- Canonical master stays **in its set folder next to the raws** (unchanged — pairing,
  staleness, and phantom-row avoidance in `internal/scan.py` all depend on this; see
  `has_master_file()` and the bias/dark walkers).
- Add a generated `_Masters/` shelf at the calibration library root: a flat folder of
  **copies** (not symlinks — Alienware/SMB may not resolve Mac symlinks) of every
  `master*` file, rebuilt by `refresh.py` (or a small `shelve_masters.py`). Leading
  `_` keeps it invisible to the scan (top-level `_`-prefixed folders are skipped).
- The shelf is a derived artifact like the dashboard — never hand-maintained, safe to
  delete, rebuilt next refresh. ~40 lines of code.
- Deferred 2026-07-11: may not be needed; revisit after actually building the first
  masters and feeling the WBPP friction (or not).

## Calibration master lineage (`calibration_master_inputs`)

**Status:** schema built, never populated · noted 2026-07-10

`internal/schema.sql:346` defines a master↔raw-set lineage table; nothing writes it. Would
record which raw sets went into a built master (the calibration analog of an
integration's `[built]` list). Note: the `DELETE + re-walk` rebuild of
`calibration_masters` each scan would need rethinking if this table gains rows
(comment at `internal/scan.py` ~line 1230). Only worth it if "what built this master?"
becomes a real question.

## Derive `[built]` from the master's XISF metadata (retire `integration.py mark`)

**Status:** idea · 2026-07-11

`[built]` is the system's one manual attestation — which sessions are physically
inside the current master. PixInsight embeds its input file list in the master's
XISF metadata, so in principle the scan could parse the master in `Results/` and
derive `[built]` the way it derives everything else: attest nothing. Would retire
`integration.py mark` (and the `--built` scaffold flag). Real work: XISF header
parsing, mapping embedded file paths back to session folders (paths differ across
machines/volumes), and PI Magic Studio may not embed the same metadata — verify
both stackers before starting. Considered 2026-07-11 when weighing whether to prefill
`[built]` at scaffold time (answer: no — a prefilled
`[built]` at scaffold time would silence the Restack signal; added `--built` for
retroactive scaffolds instead).

## README "Documents" index

**Status:** idea, deferred · 2026-07-11

A short section in README.md linking the human-facing docs (paper, USAGE.md,
STYLE.md, this file) with one-line descriptions. Deferred until there are enough
documents to need a front door; also settled then: USAGE.md stays in `tracker/`
(docs version with the code they describe; `reports/` is publication artifacts).

## Document the session-definition deviation (paper section 11 candidate)

**Status:** note for the paper - 2026-07-13

The processing literature defines a "session" as an unbroken optical-train state -
all lights collected until something invalidates the flats (camera rotation,
removal, filter change) - which can span multiple nights. The tracker's session is
target+rig+one civil night, baked into the folder grammar. Deliberate deviation:
the night is the schedulable unit, and the literature's concept (a flats-validity
epoch crossing nights) is modeled instead by the flats machinery - `here` /
`with sibling` / `nearest` resolution and the `[calibration] flats` pointer.
Worth one paragraph in the paper when next revised.

## Paper rev-3: fold in the 2026-07-11 calibration rework

**Status:** ready when next revising · 2026-07-11

The rev-2 paper still describes bias matching as per-camera, the separate
"Calibration status" dashboard panel, and pre-produced bias masters as a goal. Update
(in `build_paper.js`, per the backport rule): gain-aware bias, the `[coverage]
require_bias` recipe switch, the merged single coverage panel, masters-live-with-raws
(no `Bias Masters/` folders — also removed from the `!Camera` template), and the
newest-set-per-(camera, gain/ISO) bias retention policy. Also fold in the
data-quality checks catalog (CHECKS.md, added 2026-07-12 alongside audit.py, then named scrub.py) as the
paper's reviewable list of every anomaly the system looks for.

Added 2026-07-13: the paper also predates the layout reorg (root commands /
`internal/` / `docs/`) and the one-word verb renames (scrub->audit,
file_masters->catalog, promote_masters->promote, clean_processing->sweep,
new_integration+mark_integrated->integration new|mark, ingest->internal/scan) -
every script name the paper mentions needs the new vocabulary at rev-3.

## Scan: don't count frames inside PI Process/ + PI Magic/ scratch

**Status:** ready · 2026-07-12

The first audit run (2026-07-12, as scrub.py) found 3 lights counted from `PI Magic/…/Discarded/`
copies (SCRATCH_FRAME) — each also fires DUPLICATE_FRAME because the original
is still in `Light/`, so integration hours are inflated (~0.25 h today). Right
fix is at the source: the scan session walker should skip the `PI Process/`
and `PI Magic/` subtrees entirely (they are recreatable scratch, same rationale
as `sweep.py`). Keep both audit checks afterwards as regression
guards. Interim workaround: `sweep.py --apply` then re-scan.

## Graduate audit error checks into every-scan validate()

**Status:** idea · 2026-07-12

audit.py's error-severity checks (DUPLICATE_FRAME, SCRATCH_FRAME, MIXED_CAMERA,
ZERO_BYTE_FRAME, UNDERSIZED_FRAME) are cheap DB queries and catch
wrong-totals bugs — candidates for running in every scan's validate() so
they surface on the dashboard's Data Health panel, with audit.py remaining the
place for the judgment-call warnings/info (mixed settings, reject rates,
rotation drift) and the cross-library disk pass. Decide after living with the
audit for a while.

2026-07-12 per-session match columns: `resolve_flats()` (here / with sibling /
nearest / none) and `resolve_bias()` (newest camera+gain set, any date), both
surfaced on the Sessions table and stamped into notes.toml as
`flats_match`/`bias_match`.
worktree-bias-match

## Intake walk phase: undo, calibration routing, preflight chaining

**Status:** designed · 2026-07-15

Crawl (M0–M5, `intake` branch) is built and verified: config-driven sources/
rigs/ignores, census, plan with library dedupe, verified copies + ledger,
`--reimport`, `--audit [--deep]`. Deliberately deferred to walk:

- `--undo RUN_ID` — hash-check each dest against the ledger sha before
  deleting (refuse per-file if edited/culled; refuse entirely once filed into
  the library); mark rows `reverted`, drop empty session dirs from `dirs`.
  The ledger schema already records everything undo needs.
- ~~Calibration auto-routing~~ **shipped 2026-10-20** (see Done): sets stage
  under `_Calibration Library/…` in staging and preflight files them. Still
  open here: ad-hoc camera dumps like the `R5 calibration/` CR3 folder
  (2026-07-15) — native raws with no filename grammar, out of intake's
  session world entirely.
- `--file` — chain `preflight.py --apply` after a clean apply (one command
  from device dump to filed library).
- ~~NINA-side guide logs: sources point at `…/NINA`, so PHD2 logs elsewhere on
  the Mele boxes aren't seen; decide whether to widen source roots or add a
  log-dir key per source.~~ **Resolved, noted 2026-12-11:** the `logs =` key per
  [[source]] (IMPORTING.md "Logs"). Follow-on: logs for already-filed nights,
  its own entry below.
- `$$TARGETNAME$$` + no-target lights (Mele quarantine, 160 frames as of
  2026-07-15): a config mechanism to hand-attribute a quarantined folder to a
  target/session (never guessed automatically).

Run phase (later): filename grammars + device layout profiles fully config-
driven (new capture software = config edit, not a fits_parser change);
dashboard "last import" tile from the ledger `runs` table.

## AstroWizard / Stacking Wizard (Luke Newbould, "Lukomatico") as a third processing path

**Status:** idea · 2026-10-16

Steve wants to evaluate Luke Newbould's AstroWizard and Stacking Wizard tools
(the latter reportedly auto-sorts and grades subs). If adopted, they imply a
**third scratch folder** inside a session/integration alongside `PI Process`
and `PI Magic`: `sweep.py`'s `WORKING_FOLDERS` tuple and `detect_method()` in
`internal/scan.py` are the two places that know the folder names, and the
Method column would need a new value. An empty `AstroWizard/` folder already
sits at the Stream library root (created 2026-09-02) — it is not a target and
should move or go before the next scan flags it. Also decide whether a
grading tool's output should feed the cull stage (`Rejected/`) or stay a
tool-side artifact.

## Unattached session calibration: offer a host across the dedupe boundary

**Status:** done · 2026-10-19 — `intake_scan.host_unattached()` hosts each
unattached flat set on the same-rig session of its own civil night, else the
most recent prior same-rig session however far back, never a later night
(plan first, then library). A library host becomes a calibration-only plan
entry staged under its name, and `preflight.py` merges it (`MERGED`, file by
file into an existing Flat folder). Also splits unfiled flats off `already in
library` sessions. A host with flats already is flagged, a gap > 2 days gets
an attention line. Rule in plain English: docs/IMPORTING.md "Where flats go".
**Correction to the 2026-07-24 design note above:** "morning-of joins
morning-after" was wrong — Steve never shoots flats for a session that
follows except on the same night (dusk flats); a morning set with no lights
the night before goes BACK to the prior session. (Was: idea · 2026-10-16.)

The plan's `unattached` block (910 items on 2026-10-16) is flats/dark-flats
whose civil night has no light session *in the plan* — usually because the
night's lights are already in the library (so dedupe removed the host) or
were shot the following afternoon. The tracker's `resolve_flats()` already
pairs flats ±1 day inside the library; intake could offer the same: host on
the already-in-library session (copy flats into its `Flat …` folder) or on the
previous night's session, each as an explicit plan line. Until then these
sets stay at the source and the library session shows `nearest`/`none`.

## Mosaics: panels as a target-token suffix family (like _adjacent)

**Status:** designed · 2026-07-23 (no mosaic captured yet; build when one is planned)

Research: NINA's Framing Assistant appends **"Panel X"** to the target name, so
panel identity lands in every frame filename via the existing NINA v2 grammar
(confirmed in NINA docs). ASIAir mosaic mode runs each panel as its own
Plan-mode target; its exact suffix is undocumented — the first real ASIAir
mosaic surfaces it via TARGET_MISMATCH/quarantine (never guessed), and the
suffix family grows then. Astro-mosaic practice: panels are independent
pointings imaged across nights to COMPARABLE DEPTH (even signal at the seams
is the quality driver), 10–20% overlap, each panel integrated separately into
its own master, and the mosaic assembled from panel MASTERS (PhotometricMosaic
/ GradientMergeMosaic), not pooled raw frames. Hierarchy: field → panels →
sessions → frames.

Design — follow the frames, no new hierarchy:

1. **One target folder per mosaic field**, registry as usual. A mosaic is a
   property of how the field is shot, not a new kind of folder.
2. **Session names follow the frames**, panel suffix included:
   `SH2_240_Panel_2 Pleiades111 ASI2600MCAir 2026-11-14` under the field's
   folder. Frame files are never renamed by the pipeline (standing rule;
   the one exception since 2026-10-20 is `retarget.py`, a user-run rewrite of
   the target token only).
3. **A recognized panel-suffix family**, exactly like ADJACENT_SUFFIX:
   `_Panel_<n>` (NINA) + the ASIAir form when observed. Consumed at existing
   seams only: `target_base()` strips it (preflight resolution +
   TARGET_MISMATCH quiet); the twin guard treats different panels sharing a
   folder+night as legitimate (same panel id under two names still flags);
   intake needs ZERO changes (distinct tokens already make distinct sessions;
   shared flats attach per the sibling convention).
4. **Per-panel stacking = the existing living integration**, one per panel:
   `[membership]` gains optional `panel = <n>` (rig + span as today). Built /
   available / stale / goal machinery works per panel unchanged.
5. **Assembly = new integration `kind = "mosaic"`** whose members are the
   PANEL INTEGRATIONS (their masters) — the one new mechanism
   (integration-of-integrations). Complete when every panel built; stale when
   any panel stale; data_through = oldest panel's. Hours never re-counted
   (panel sessions already count toward the target). Kinds today derive as
   multi-session/composite at internal/scan.py ~1935; `mosaic` joins as a
   declared kind with member-integration resolution.
6. **Dashboard: panel balance** — the payoff feature: per-panel kept-hours
   table with min–max spread, and Capture-more saying "Panel 3 is 2.1 h
   behind". Panel goal defaults to target goal ÷ panel count; explicit
   overrides only if needed later.

Deliberately NOT designed in: per-panel registry entries, a panel subfolder
level, coordinate awareness, synonym lists, an "is a mosaic" flag — the panel
tokens in the frames are the entire signal.

Phases: (1) first mosaic planned → suffix family + target_base + twin guard;
(2) first stacking → membership panel filter + panel-balance table;
(3) first assembly → kind="mosaic".

## Rename `frames.captured_at_utc` → device-local semantics

The column name says UTC but every value is the capture device's LOCAL wall
clock, copied verbatim from the filename stamp (verified 2026-07-24: an
ASIAir evening session carries 22:36 stamps on its own date — ASIAir stamps
local, same as NINA). Nothing is wrong functionally — all consumers
(validate's DATE_MISMATCH, audit's NIGHT_OF_DATE, exports) treat it as local
— but the name misleads readers into adding timezone conversions (it nearly
shipped one). Rename to `captured_at_local` in schema.sql + scan.py + every
query on the next schema-touching change; not worth a migration on its own.

## Per-location timezone for dslr card dumps

`[intake] timezone` is a single global key (default America/Denver in
astro_config.DEFAULT_TIMEZONE), flipped by hand for an away-from-home import
run. Only mtime-dated frames (dslr layout) use it — filename stamps are
device-local and immune. If traveling imports become routine, a per-source
`timezone` override on the [[source]] block is the natural shape. Also note:
morning daytime captures (a 9 AM solar/lunar card dump) date to the previous
civil night under the strict noon rule — if that ever bites a dslr import,
consider a per-source "date by calendar day" switch for daytime work.

## NIGHT_OF_DATE renames (19 sessions, found 2026-07-24)

`audit.py` flags 19 deep-sky library sessions hand-dated by their morning
instead of night-of (the M 63 duplicate-import near-miss plus 18 more,
mostly winter after-midnight starts). The ±1-day dedupe probe makes them
safe against re-import, so renaming is cosmetic consistency: folder + inner
names (notes.toml, `{name} Results`, `.pxiproject`) + re-scan. A small
preview/--apply rename helper following the catalog.py pattern would do all
19 in one pass.

## Open design questions (paper §11)

**Status:** ideas, undecided · as of rev-2 paper 2026-07-10

Tracked in the paper; listed here so the backlog is one-stop:

- ~~Per-session flats vs a shared-by-date flat library.~~ **Decided 2026-07-12:
  per-session** — see the flats-with-sessions entry in Done.
- ~~Field-name target folders (e.g. widefield mosaics) vs per-member linking.~~
  **Designed 2026-07-23: one field folder + panel-suffix sessions** — see the
  Mosaics entry above.
- Whether to add temp/gain to session folder names.
- AstroBin vs print: one pipeline stage or two (currently two: Published, Printed).
- Session naming by civil vs astronomical (noon-to-noon) date.

---

## A third processing tool: AstroWizard / StackingWizard as a recognized working folder

**Status:** idea · 2026-10-19 (Steve has barely used it; decide after trying
<https://astrowizard.lukomatico.com/>)

Today the folder model knows two recreatable scratch folders, `PI Process/`
(PixInsight) and `PI Magic/` (PI Magic Studio), and everything built on it
hard-codes that pair: `scan.detect_method()` + `PROCESSING_DIRS` (the Method
column: PixInsight | PI Magic | other), `promote.WORKING_FOLDERS` (where
keepers are looked for), `sweep.WORKING_FOLDERS` (what gets emptied,
keeper-safe), intake's scratch-folder markers in `library_light_signature()`,
the notes template's `integration_method`, STYLE.md's Method values, and the
PostHaste session skeleton. AstroWizard (and its StackingWizard stacker)
would be a third tool with its own scratch output.

State on 2026-10-19: exactly one `AstroWizard/` folder exists in either
library — `M 106 spiral galaxy/M_106 RASA8 ASI2600MCAir 2026-05-12/AstroWizard/`
holding one 627 KB JPEG export (`… AstroWizard.jpeg`). By the folder model that
JPEG is a keeper (an export other programs open) and belongs in `Results/`,
not in a working folder; nothing in the tracker recognizes the folder, so it
is silently ignored (no Method, no sweep, no promote).

If AstroWizard earns a place, do it as one consistent change, not a special
case: (1) add `AstroWizard` to the working-folder tuple that scan, promote,
sweep and intake share — ideally ONE constant in `astro_config` instead of the
four copies that exist now; (2) `detect_method()` returns `AstroWizard` when
that folder holds files (precedence to decide: newest-modified folder wins is
more honest than a fixed order once there are three); (3) keeper patterns:
learn what AstroWizard/StackingWizard write (master format, exports) so
`promote.py` can lift them to `Results/` before `sweep.py` empties the folder;
(4) PostHaste gets the folder in the session skeleton, and a one-time
idempotent backfill stamps an empty `AstroWizard/` into every existing session
in both libraries (same shape as the 2026-07-11 notes backfill — the library is
mostly unprocessed, so this is a full-library opportunity, not a going-forward
rule); (5) STYLE.md + the dashboard Method column gain the third value.
Decision first: is a third processing path worth the folder churn, or is
AstroWizard an occasional tool whose output just goes to `Results/`? If the
latter, the only change is to move today's JPEG into Results and leave the
model at two.

## Intake: a `--park` disposition for quarantine/unattached sets

**Status:** idea · 2026-10-20

The Test Snapshot Library (config.toml `[test_snapshots]`, docs/IMPORTING.md
"Parking what is not data") is documentation-only by decision: moving a
test set there is a hand move, and intake never checks against it. If hand
moves become a chore, the shape would be `intake.py --park "<plan key>"`:
move (not copy — the import area is the only other copy) a quarantine or
unattached entry into `<test_snapshots>/<night> <source> <reason>/`, log it
to actions.log, and let the next plan show it gone. Keep the never-checked
rule even then.

## Retarget a session already filed in a library

**Status:** idea · 2026-10-20

`retarget.py` fixes target names in the import area and in staging, and
refuses a session that is already filed: that case is a *move*, not a
rename. Sketch, when it is needed: rename the frames (same token rewrite),
rename the session folder (target id, keeping a rig-driven `_adjacent`
suffix), move it into the new registry target folder (create the library
folder when it lacks one, per the no-empty-target-folders rule, and delete
the old folder if it empties), rename notes/Results/.pxiproject like
`redate.py` does, rewrite other sessions' hand `flats =` pointers, and
update `tracker.db` in place (`sessions.target_id`/`folder_path`,
`frames.file_path`). Nearly all of it is `redate.py`'s machinery with a
target instead of a date — build it by extracting a shared "rename a
session" core rather than a third copy. Until then: move the folder to
staging by hand, retarget there, `preflight.py --apply`, `refresh.py`.

## Intake: attach guide logs to nights already filed in a library

**Status:** idea · 2026-12-11

A log attaches only to that night's last session *in the current plan*. When
the night's lights were filed earlier and cleared from the import area, the
night has no planned session, so its logs land under `unattached` ("no light
session on <night> to host this log") and stay in the import area. First case
(2026-12-11 plan): Mele1 PHD2 guide logs for 10-11, 10-12, 10-15, 10-16, 10-17
and 10-20, air2600 10-17 (2 items) and mele2 10-26. Those Mele1 nights were
filed at the 10-21 intake, before the Mele1 PHD2 folder reached Stream.

Sketch: reuse the flats path in `host_unattached()` (internal/intake_scan.py).
A log whose night has a library session from the **same source** gets a
calibration-only-style plan entry named exactly as that library session;
intake stages `log/<file>` under it and `preflight.py --apply` merges it
(`MERGED`), `already` when the file is present. Same-night convention: the
night's last-ending library session hosts. Questions: a night with sessions
from two sources (log follows source, not camera — keep the existing rule);
a night filed on an unmounted library (falls under the guard below); whether
`DebugLog` files stay ignored (yes). Until built: leave unattached logs in the
import area — no hand placement into the libraries.

## Intake: ledger "in neither staging nor the library" while a library is unmounted

**Status:** idea · 2026-12-11

`_decide_files()` looks a ledgered file's session up in `lib_index["names"]`,
which holds only **mounted** libraries. With Peak unmounted, a session filed
there resolves to nothing and the plan prints `ledger: N file(s) imported into
'<session>' are in neither staging nor the library — deleted by hand? re-offer
with --reimport`. Following that advice would re-import files that are safe on
Peak. First case (2026-12-11, Peak unmounted): 199 files for
`M_106_adjacent Redcat51 minicam8 2026-06-07` (99 flats, 99 dark-flats, 1
light) and 66 flats for `…2026-06-08`, all from run 2 and merged into Peak.

Fix: when any configured library is unmounted, word the line as "not found in
staging or any *mounted* library (<labels> not mounted) — mount before
deciding" and drop the `--reimport` hint; optionally refuse `--reimport`
under the same guard as `--apply` (`--unmounted-ok` overrides). The
`--apply` guard itself (2026-10-21) already prevents the duplicate copy, so
this is wording and a `--reimport` guard, not a safety hole.

## Rejected frames: reclaim the space, keep the record (`purge.py`)

**Status:** idea · 2026-12-27 · **build this first** (the two entries below
lose their data if rejects are deleted before it exists)

Rejected lights take real space, and nothing in the tracker clears them. The
catch: scan deletes and re-inserts a session's `frames` rows from disk on every
run, so a deleted reject vanishes from `tracker.db` at the next refresh. The
`[capture]` block in notes.toml only partly protects against this.
`lights_captured` never decreases, but `lights_rejected` follows the disk while
any light remains, so after a purge it reads 0. No per-frame time, pointing or
reason survives.

Sketch:

- **Record first, then delete.** Before removing anything, write one line per
  frame: original name, capture time, exposure, filter, sequence number, HFR
  (star size), RMS (guiding error), size, pointing (RA/Dec from the header),
  reject reason if known, date removed. Optionally keep a small JPEG so the
  frame can still be rated later.
- **Where the record lives.** Steve's idea was a database entry. Suggested
  form: a small file in the session folder, which scan reads back into the
  database as "rejected, removed". `tracker.db` then stays fully rebuildable
  and the record moves with the session between libraries. A row written only
  to `tracker.db` would be lost at the next rebuild.
- **House rules:** preview by default, `--apply` to act, `--only` to limit,
  log to actions.log. Lights in `Rejected/` (any case) or marked `BAD_` only.
- **Totals:** captured and rejected counts include removed frames. Kept hours
  do not change.
- **Intake:** a purged file still in the import area is reported today as "in
  neither staging nor the library — deleted by hand?", and `--reimport` would
  copy it back. Intake must read the record and treat the frame as purged.
  Related: "Intake ledger: reconciliation vs culled frames".

Open: a minimum age before purging, or only after the session is integrated?

## Count frames that never arrived (gaps in the sequence numbers)

**Status:** idea · 2026-12-27

Some rejects never reach the library: they were not imported, or were deleted
during the session to save copying. The reject rate then reads too low. The
number at the end of each filename (`frames.sequence_index`) shows many of
them: 0041 followed by 0044 means two are missing.

Sketch: sort each session's lights by time, split into runs wherever the number
goes back down, and count the missing numbers inside each run. Check each gap
against the clock: the elapsed time should have room for that many exposures.
Estimate each missing frame's time from its neighbors so it can be plotted.

Rules:

- Report **missing** as its own number, never added to **rejected**. The cause
  is unknown: deleted, not imported, or a failed save.
- Leave out frames recorded as purged (entry above).
- Frames missing from the start or end of a run may leave no gap. Those are
  often the twilight and low-altitude ones, so the count is a minimum.

Verify first, on real nights from each program: when does the number restart,
and is it shared across filters, frame types or targets? The intake ledger
offers a cross-check, since it lists what was actually copied.

## Reject analysis: sky map, reasons and reject rates

**Status:** idea · 2026-12-27 · depends on the two entries above

Use a year of keep/reject decisions to find what blocks the view from a site
(roofline, trees, horizon), and to see how season and setting affect imaging.
Works from the decisions alone, with no image analysis. **Location is the
primary filter:** never mix sites on one map.

**1. Position for every light, kept and rejected.** Altitude and azimuth come
from RA/Dec, capture time and site coordinates; the sun's altitude comes from
time and site. Scan does not read RA/Dec today (`read_fits_header()` samples
one kept light per session, for site and instrument), so this adds a header
read per light, cached. Check which pointing keywords ASIAir and NINA files
carry. `captured_at_utc` holds device-local time despite its name, so convert
it before computing positions.

**2. A likely reason for each reject:**

| Reason | Evidence |
|---|---|
| Daylight | Sun above −18° (astronomical twilight), dusk as well as dawn |
| Obstruction | Same patch of sky rejected on many different nights, few or no kept frames there |
| Clouds | Rejects spread across the sky on one night, or a high cloud-cover reading |
| Tracking | High RMS or HFR (only in filenames that carry them) |
| Unknown | None of the above, or several at once |

Kept frames matter as much as rejects: a kept frame shows that patch was
usable, while a cloudy night affects random patches. Repetition across nights
is what separates a roof from weather. The result is a likelihood, not proof.

**3. Sky map.** Project frames onto a sphere (or a flat all-sky circle), colored
by reject rate with the frame count shown, so a patch with two frames does not
look as certain as one with two hundred. Filters: location, season, rig, reason.
The roofline should stand out. The true horizon will only show where imaging
went that low. Expect trees to differ between summer and winter, and the
roofline to shift if the mount stands in a different spot; the location record
may need a mount position.

**4. Rating page (the more advanced version).** Thumbnails of rejects, one key
each for obstruction, clouds, tracking, daylight or other, with the guess from
step 2 preselected. Ratings are hand-entered data, so they belong in the
per-session record from the purge entry, not only in `tracker.db`. They also
measure how good the automatic guess is.

**5. Other slices.** Reject rate by hour of night, month, altitude, moon, rig,
outside temperature and cloud cover. Always show kept, rejected and missing
counts beside the rate. Outside temperature and cloud cover are already
fetched: `populate_notes.py` pulls hourly Open-Meteo values, then stores only
the session average. Keeping the hourly values gives per-frame weather with no
new source.

Later use: export the result as a horizon file for NINA, to avoid planning
exposures behind the roof.

Keep maps built from home data out of the public repository, along with the
coordinates. Same rule as `locations.toml`.

**Suggested order:** purge record → sequence gaps → positions and hourly
slices → sky map → rating page.

## Track star-field movement frame to frame (`field_check.py` into the tracker)

**Status:** idea, with a working prototype · 2026-12-31 · Steve plans to start 2027-01-01

Measure, for every light, how far the stars moved and turned since the previous
frame, and keep it with the session. Jumps (recenter, lost star, bump, target
change) and slow drift or rotation (polar alignment, flexure) then show up in
Data Health instead of by blinking frames.

**Prototype:** `tools/field_check.py` (usage, columns and flags: USAGE.md "How
the star field moved during a night"). Method: average 4x4 pixel blocks,
subtract the local background, find the shift by cross-correlation, then match
star positions to solve for shift and rotation, both against the previous frame
and against the first frame of the field.

**What prompted it (2026-11-08, Redcat51 + minicam8, all lights named only
"adjacent"):** the target switch had to be found from the images. On that night it showed:

- M 71 to M 31 between the 21:48:49 and 21:56:25 frames (match 0.02).
- A 72-pixel jump on M 71 at 21:27:30; the header position moved as well.
- At 00:06:55 on 11-09 the header RA/Dec moved about 1.7 degrees and the stars
  did not move. A header-only wrong-target check would have been misled.
- Rotation of about 0.4 degrees on M 71 and 1.1 on M 31, fastest after 02:00
  (about 0.3 degrees per hour). Cause not established; polar alignment is the
  first suspect, and PHD2's rotator fault (`analysis/`) should be ruled out.

**Decide first:**

1. **Where it lives.** `astro_tools/` is the home for read-only frame checks
   shared between projects, and its `CHECKS.md` is the single list of checks
   (ids `I1` to `I10` are imagery checks). The prototype is in the tracker because
   that is where it was asked for. Suggestion: measuring code in `astro_tools/`
   as a new imagery check, so the morning sweep reports it; the tracker stores
   and shows the results.
2. **Community libraries first** (the `astro_tools` rule). The prototype reads FITS
   and matches stars with its own code. Compare with `astropy` (FITS) and
   `astroalign` (star matching, handles rotation) before building further.
   **Answered 2027-01-01: use the libraries.** Same 2026-11-08 night (65
   lights) through the prototype and through `astropy` + `sep` + `astroalign`:
   both find the same two fields (M 71 → M 31 at 21:56:25) and the 72 px jump;
   per frame the median difference is 0.1 px in step, 0.1 px in drift and
   0.002° in rotation, the largest 1.9 px and 0.03°. Recipe that matched: stars
   found by `sep` on a 4x4 block-averaged copy (`astropy.nddata.block_reduce`),
   brightest 100 passed to `astroalign.find_transform` as point lists, its
   default 50 control points. Do not lower `max_control_points`: at 25 the
   filter changes produced 6 false NEW FIELDs, at 15 there were 42 (each filter
   has a different set of brightest stars). Speed: 32 s for the night from the
   Stream SSD (about 0.5 s a frame, 80% of it in `find_transform`) against the
   prototype's 6 s. A 180° meridian flip is an ordinary rotation to
   `astroalign`, so the upside-down retry goes away. Replaces about 150 of the
   prototype's 310 lines (FITS reader, star finder, correlation, fit). The
   flags, thresholds and summaries stay.
3. **Whether per-frame measurements may enter `tracker.db`.** Still open in the
   topic `STATUS.md` (feature comparison, decision 3).

**Decided 2027-01-01 (Steve):**

- **One `frames.csv` per session**, beside `notes.toml`, one row per light. It is the
  record; scan reads it into a table joined to `frames` by file name, so `tracker.db`
  stays rebuildable (this answers item 3 and STATUS decision 3 for data kept this
  way). The same file carries the header sidecar (STATUS step 3) and later the purge
  record, as columns. Each row notes the method version.
- **The tracker stays on the standard library.** The measuring code lives in
  `astro_tools` (answers item 1); intake runs it with `uv run --project`.
- **Runs during `intake.py --apply`**, after hash verification, on the staged copies,
  per camera per night (a target change between two sessions is expected; inside
  one it is a notice). A failed measurement is noted, never blocks the import. Plus a
  backfill command for sessions with no `frames.csv`, safe to stop and restart.
- **Notices go to a tracker-owned `[field]` section in `notes.toml`**, rewritten from
  `frames.csv` by `populate_notes.py` each refresh (the `flats_match` precedent), plus
  a work-queue marker and the dashboard. A hand-kept `ok = [...]` list in the same
  section dismisses a notice and survives the rewrite.
- **Open:** choosing the reference frame (see below) and the dashboard layout
  ("Dashboard: tabs instead of one long page") before any charts are added.

**Then, sketch:**

- **Store:** scan deletes and re-inserts `frames` rows on every run, so values
  written only to `tracker.db` are lost. Write a small per-session file in the
  session folder that scan reads back, the same form as the purge record above
  and the header sidecar in the topic `STATUS.md` step 3. Design the three together.
- **When:** not on every scan. It reads every pixel: 41 minicam8 frames took under
  45 s from a local disk, about 5 s each over the network share. Run it once per
  session, at intake or on request, and skip sessions already measured.
- **Show:** Data Health findings for a jump, an unexplained new field, header
  and stars disagreeing, and rotation above a limit; a drift and rotation plot
  on the session.
- **Dual rig:** compare the two cameras of one night. Both moved: mount. One
  moved: that scope.
- **Dithers:** they are normal movement. Set the jump limit from the session's own
  typical step, not a fixed 60 pixels.
- **Tests:** synthetic frames with known shift, rotation, flip, saturation and
  no stars (the prototype was checked this way; the tests are not written yet).
  Real cases still needed: a meridian flip, a color camera, ASIAir files.
- **Reference frame, two passes (proposed 2027-01-01, superseded the same day by
  plate solving, next item).** The prototype skips SATURATED and FEW STARS frames
  before they can become the reference, but a poor frame with 12+ stars can still
  become it, and a poor frame that fails to match is declared NEW FIELD. The
  proposal was to choose the reference from the whole night and start a new field
  only after three failures in a row. Steve's objection: this runs before culling,
  so a night can hold long stretches of bad frames (intermittent or lasting cloud,
  the moon entering the frame), and counting frames is no proof. A changed target
  must be confirmed by a plate solve or another reliable method.
- **Plate solve every light (decided 2027-01-01, Steve; tested the same day).**
  A failed solve is also a to-cull signal: it goes to the To cull queue as a
  suggested reject, with its likely reason, never moved automatically. ASTAP
  (`/Applications/ASTAP.app`, D50 star database in `/usr/local/opt/astap`; the
  solver NINA uses) solved 64 of the 65 lights of 2026-11-08 in 88 s, about
  1.35 s each, from the header position with `-r 30 -z 0 -s 500` (the default
  star limit failed on an M 71 frame). The one failure is the saturated 18:48:01
  frame. Drift from the solutions matched the prototype to 0.1 px (median; 0.2 px
  at most); rotation to 0.02° (median; 0.1° at most, over a night that turned
  about 1.1°). The solutions also showed the headers are hints, not evidence:
  the 00:06:55 header jump of 1.7° solves to the same field (a mount sync), and
  at 21:48:49 NINA's `OBJCTRA/OBJCTDEC` already held M 31's position on an M 71
  frame. The M 71 "adjacent" field center is 2.5° from M 71 itself. Design:
  - **Each frame stands on its own.** Solved → it has a true center, rotation and
    scale. Not solved → unmeasurable, with a likely reason (star count and
    background from the solve or `sep`; sun altitude, moon altitude and moon
    distance from `astropy`/`astroplan` for twilight and moonlight). An
    unmeasurable frame never starts or ends a field, however long the stretch.
  - **A field is a cluster of solved centers.** A target change is confirmed only
    by solves; returning to an earlier field is recognized. No frame counting.
  - **Drift and rotation** come from each frame's solution against the field's
    reference (the solved frame with the most stars), reported from the field's
    first solved frame as today. `astroalign` stays available if per-frame
    rotation needs more precision than 0.1°.
  - **Target check:** the target's catalog position (STATUS step 2 `targets.toml`)
    must fall inside the solved frame. **"Adjacent" (decided 2027-01-01, Steve):**
    a session counts as adjacent only if its target falls in the frame at all
    (the two scopes are aligned roughly, not exactly); a target outside the frame
    is never an adjacent panel of it, so that is a notice. First real case: the 22
    "M 71 adjacent" lights of 2026-11-08 (names given by the 2026-12-31 rename) all
    solve with M 71 about 2,400 px below the frame (2.5° from center); the 42 M 31
    lights hold M 31 0.13 to 0.16° from center. M 71's position for that check was
    typed in by hand (19h53m46.5s +18°46'45"), because the Sesame lookup failed on
    2027-01-01 with a redirect loop at both CDS and the Harvard mirror; `targets.py`
    will need a fallback or a retry before it can fill `targets.toml`.
  - **Header check:** mount RA/Dec and `OBJCTRA/DEC` against the solve, as notices.
  - **Cost:** about 1.35 s a frame, one at a time; several ASTAP processes can run at
    once. Output goes only to the `-o` folder (ASTAP names it by cutting at the last
    dot and writes `.ini` + `.wcs`; read the `.ini`, the `.wcs` has no END card).
  - **Check before building:** the D50 database's smallest field of view against
    every rig, the planned long-focal-length scope above all; ASIAir files; a
    meridian flip; a cloudy stretch; solving without a usable header position.

## Dashboard: tabs instead of one long page

**Status:** decided 2027-01-01 · first step in progress on branch `dashboard-tabs`

The dashboard (`internal/export_html.py`) is one page of 15 stacked panels from
the first build in July 2026. Session-by-session analysis (star-field charts,
above) would stretch it further.

**Decided (Steve, 2027-01-01):**

- **One self-contained HTML file** (the OneDrive mirror and offline viewing depend
  on it). Tabs are plain JavaScript; the tab's name goes in the address
  (`#cull`), so bookmarks and the Back button work.
- **Chart.js built into the file** (vendored under `internal/vendor/`), no CDN, so
  charts work offline.
- **Tabs follow the pipeline, one per stage, each with its own work-queue items**:
  Overview → Plan & capture → Calibration → Cull → Integrate → Edit & publish →
  Sessions → Data health (Calibration moved up after capture the same day, to
  match STYLE.md's action order). The Overview keeps the chip counts for every queue,
  each a link to its tab. STYLE.md's pipeline-flow rule now governs tab order and
  the order inside each tab.
- **Session analysis opens below the Sessions table** when a row is chosen. Move it
  to its own tab if it grows complicated.
- **Order of work:** (1) tabs, no new content; (2) `frames.csv` and the measurement
  in intake; (3) session charts and a library-wide trends view (rotation and drift
  rate per session over months; later the reject sky map).

## Done

- **Library darks/bias staged and filed (2026-10-20)** — intake stages each
  dark/bias set at its library-relative `_Calibration Library/…` path under
  staging (ledgered, deduped per file against every mounted library),
  preflight validates the path against the frames and files/merges it;
  temperature-bin-edge attention line; millisecond darks reported with reason.
- **Session-row lifecycle (2026-07-23)** — SESSION_MISSING / INTEGRATION_MISSING
  warnings for rows whose folders vanished from every SCANNED library (unmounted
  libraries never touched — field/travel-safe; cross-library moves self-heal via
  the library-agnostic natural key: configure destination, mount once, refresh,
  park). Deletion only ever via the explicit `forget.py "<session>"` verb
  (refuses while the folder exists anywhere mounted, warns about unchecked
  offline libraries, logs to actions.log). Rename/re-target findings hint at the
  same-rig/night/frame-count successor. Enabler shipped too: integration_method
  now stamps into notes.toml [processing] (populate_notes) and the scan reads it
  back when working folders are gone — tracker.db is fully derived again
  (198 Methods blanked by the 2026-07-23 rebuild predate the stamp; hand-restore
  if any matter).

- **TARGET_MISMATCH (2026-07-23)** — every-scan validate() warning: session token ≠
  the target its light frames name, compared via a canonical key (separators/case/
  `_adjacent` stripped, so 2024-era 'M31' == 'M_31' and 'SH 2- 108' == 'SH2_108').
  preflight's frame-vs-folder warning made adjacent-aware the same day. First
  library-wide run: 7 real findings incl. a full duplicate night (SH2 223 data
  copied into an SH2 233 session, 307 identical files, double-counted hours).
- **[capture] notes.toml record (2026-07-23)** — populate_notes stamps tracker-owned
  lights_captured (high-water, never decreased) / lights_kept / lights_rejected /
  kept_exposure_hours per session; frozen once a session has no lights on disk, so
  reject statistics survive any future deletion of the raws. 218 sessions stamped
  on the first run (NGC_1499 total-loss night: 41/0/41). Percent-rejected analytics
  by rig/camera/month remain a future report surface.

- **Master file naming convention + `file_masters.py`** — adopted/shipped 2026-07-12.
  The proposed self-describing names are now the convention, enforced by the new
  reusable `file_masters.py` (preview/`--apply`): after any WBPP run on a Bias/Dark
  set it moves `master/master….xisf` up next to the raws renamed to
  `masterBias_{Camera}_{gain###|ISO####}_{date}.xisf` /
  `masterDark_{Camera}_{exp}_{gain###|ISO####}_{temp}_{date}.xisf` (tokens from the
  tree position; date falls back to the newest frame stamp for ASIAir-named sets)
  and sweeps the `master/`+`logs/` WBPP scratch that ingest would otherwise see as
  phantom sets. First run filed the two 2026-07-11 ASI585MCPro -10C dark masters
  and swept 3 leftover bias `logs/` folders. Still to record in the paper's
  calibration section at the next revision (see rev-3 item).
- **Bias match column + notes.toml match stamping** — shipped 2026-07-12, designed
  the same day (parity ask: flats got nearest-match logic, bias deserved the same).
  `resolve_bias()` derives a per-session bias suggestion: `here` → notes pointer
  (`[calibration] bias = "<library set>"`, trailing-path form accepted; a stale
  pointer falls through to auto) → `master` → `raws` → `none`, matching the
  session's camera (sensor) + most-common kept-light gain against
  `_Calibration Library/Bias` and picking the **newest set regardless of date**
  (decided with Steve: bias is time-stable — no dust/rotation constraint like
  flats' strictly-before rule — and a restack today would load the best bias
  owned now). Informational regardless of `require_bias`; the coverage panel
  still owns "is bias needed". Faces: Sessions-table **Bias** column
  (`master 2026-04-18`), xlsx Bias Source/Location, and — new for flats too —
  `populate_notes.py` stamps tracker-owned `flats_match`/`bias_match` keys into
  every session's `[calibration]` (refreshed each run, inserted when missing).
  First run: 206 master / 16 none (no bias data: PoseidonCPro, minicam8, and a
  Gain80 ASI585MCPro night with no Gain80 set).

- **Closest-flat logic in `resolve_flats()`** — shipped 2026-07-12. Sibling
  matching widened from same-date-only to same day **or the day after** (the
  next-morning-flats ±1-day convention the retired `file_flats.py` pass used but
  the runtime resolver never learned) — 10 sessions gained a `with sibling`
  match. Sessions with no match get the new **`nearest`** status: `flats_ref`
  names the most recent same-rig flat set strictly *before* the capture date
  (later sets never match — dust/rotation state must predate the lights);
  dashboard shows `nearest M_44 (5d prior)` with the day gap, xlsx passes
  source/ref through verbatim. Distribution moved from 117 here / 58 with
  sibling / 47 none to 117 / 68 / 32 nearest / 5 none (the 5: spotting scope,
  Borealis, 6se R5, the Tsuchinshan-ATLAS one-off, and one 2024 CanonR5 night
  whose only flats came 9 days later).

- **Flats with sessions + Flats column (paper §11 question resolved)** — shipped
  2026-07-12. Decision: flats are per-session everywhere; the shared-by-date flat
  library is retired completely. `file_flats.py` (one-time; retired after running,
  in git history at 1e9570b) moved 83 legacy `_Flat older/` sets (~166 GB) into
  their matching sessions (rig+date, ±1 day for next-morning sets), stamped 53
  shared-night sibling pointers (`[calibration] flats = "<host session>"` in
  notes.toml — new template section), and deleted 2 MD5-verified duplicate sets.
  The 2 orphan sets (2024-11-21 + 2026-03-27 Redcat51_ASI585MCPro, no matching
  session) were then deleted along with `_Flat older/` itself; all flat-library
  scanning (`_Calibration Library/Flat/` + `_Flat older/`) was removed from
  ingest. Tracker side: `resolve_flats()` derives a per-session flats location
  (`here` / `with sibling` / `none`) every ingest; shown as the Sessions-table
  **Flats** column (dashboard + xlsx, which also gets Flats Location).
- **Work Queue "see notes" marker** — shipped 2026-07-11, same day it was designed.
  Sessions with open `[future_processing]` to-dos show a `see notes` marker in the
  To cull / To integrate / To edit lists (dashboard + `worklist.py`), so a session
  that already failed a stack (the motivating case: `M_82 Redcat51 ASI585MCPro
  2025-02-16`, then `M_101 Redcat51 ASI585MCPro 2024-12-07`, both failed in PI Magic
  Studio on the Alienware leaving no file trace in the session folder) warns before
  a blind re-run. No new flag — a join against the existing `processing_todos` table;
  the marker clears itself when the todo line is deleted from notes.toml.
- **Gain-aware bias tracking + bias-optional coverage** — shipped 2026-07-11.
  `detect_set_gain()` parses gain/ISO tokens into `calibration_masters.gain`; coverage
  matches bias per (camera, gain); `[coverage] require_bias` in
  `calibration_thresholds.toml` (set false — matched darks + dark-flats recipe) shows
  bias as `n/a` and drops bias from the build-masters queue.
- **Merge Calibration status panel into Coverage** — shipped 2026-07-11. Status panel
  removed; coverage statuses gained `stale (new raw|age)`, `dark_low`/`bias_low`
  min-frames flags, and the CAL_* findings footer. `v_calibration_needs` retained
  (feeds staleness, the xlsx Calibration sheet, and the KPI).
