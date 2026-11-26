# Decision log

## Phase 0: setup
- Project lives in `~/Projects/hub-throughput`; the build prompt (`BUILD_PROMPT1.md`) is kept locally and
  gitignored because it contains personal context that does not belong in a public repo.
- Python 3.11 managed by `uv`; dependencies are locked in `uv.lock`.
- dbt Core 1.x with `dbt-duckdb` (the mature adapter path), not dbt v2.

## Phase 1: synthetic data
- Window is 2025-09-08 to 2026-01-05, so peak season and three holidays are inside it. Day 70 (zero-based)
  is 2025-11-17, just before peak, which makes the Line 3 before/after comparison confounded on purpose.
- Added a seventh table, `env_daily` (humidity, dust index). Without an observable driver, the photo-eye
  "dust/humidity" effect could not be discovered from data.
- Assets: 6 asset types on each of 6 induction lines plus the main sorter (42 assets).
- Sort windows are 5 hours: Preload 03:00, Day 10:00, Twilight 16:00, Night 22:00. A Night sort belongs to the
  date it starts on.
- MTTR depends on maintenance techs actually on shift, so the simulation can later fit that relationship.
- Dirty data: exact duplicates, re-logged duplicates (new `event_id`), swapped start/end, null cause codes.
- Determinism is checked on CSV checksums (`data/raw/manifest.json`).

## Phase 2: warehouse
- All repairs happen in `stg_downtime_events_flagged`; nothing is silently dropped. `stg_cleaning_log` counts
  every rule and a singular test checks raw = clean + removed.
- Duplicates are defined as same asset, start and end (after un-swapping timestamps).
- Null cause codes become `UNKNOWN`; they are not guessed from the asset type.
- MTBF and availability use scheduled sort time (every sort in the volume plan, 5 hours). Planned PM is
  excluded from MTBF, MTTR, availability and Pareto.
- Sort-level availability is the average across all 42 assets.
- Lineage screenshot is taken with headless Chromium through Playwright (`docs/screenshot.py`), run on demand.
