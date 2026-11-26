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

## Phase 3: statistics
- MTTR: raw durations fail normality and Levene, so the headline test is Welch ANOVA (Kruskal-Wallis as a
  cross-check). Tukey HSD runs on log duration, where variances are equal, and reports ratios.
- The Night/Day confidence interval resamples whole shifts, because stops within a shift are not independent.
- Regression unit is date x sort; planned (not inducted) volume avoids using an outcome as a predictor.
- Difference-in-differences controls are Lines 1-2. The relative effect is measured against the treated line's
  expected level had it moved like the controls.
- The planted maintenance-response factor was tuned (7.5 to 6.8) so the Night/Day gap sits in the specified
  35-45% range.

## Phase 4: simulation
- One model, run once per sort. Night is shown in detail; all sorts are run so costs can be annualised.
- SimPy runs failures, response, the technician queue and a per-minute monitor. Package flow is evaluated on
  those traces (failures do not depend on queue length), which keeps calibration fast.
- Two calibrated numbers per sort, fitted on typical days: a capacity factor (throughput) and a stop-impact
  share (marginal packages lost per downtime minute, matched to the regression). Peak days are held out.
- Two earlier designs were rejected: (1) a stopped line losing all capacity pushed calibration to its limit;
  (2) using observed hourly induction as freight arrivals let the queue recover nearly every stop.
- Freight is assumed to be staged over the first 180 minutes of a sort. This is an assumption, not data.
- Scenarios compare against today's condition (last 30 days for the Line 4 gearbox, post-change for Line 3),
  using common random numbers.
- Scenario B covers induction lines only; the sorter is unchanged.

## Phase 6: Tableau handoff
- Five separate CSV data sources (no joins) so aggregations cannot fan out.
- A string parameter drives the sort filter, which works across data sources without blending.
- The Pareto uses cumulative-share labels instead of a second axis.

## Phase 7: report and CI/CD
- Report is a Python + Jinja + Plotly script (no Quarto install on CI). `plotly.min.js` is shipped with the
  site, so the page makes no external requests.
- CI runs the whole pipeline with 30 simulation replications. The Pages workflow runs only after CI succeeds
  on `main`, and rebuilds with the full 300 so the published numbers match the committed memo.

## Follow-up: estimates against realized effects
- `tests/realized.py` measures each effect in the raw parquet files with its own code, and
  `tests/test_findings.py` compares the analysis estimate with it. Both numbers, the planted setting and the
  tolerance are written to `docs/FINDINGS_CHECK.md`. The original planted-range tests remain.
- Rows are labelled. "Same calculation, independent code" rows only check the pipeline (the throughput
  regression is the same model refitted, so near-exact agreement is expected). "Different method" rows
  (Night/Day multiplier as drawn, Line 4 relative trend, Line 3 volume-adjusted change) are the real evidence.
- Tolerances were chosen before the first run and have not been changed.
- Night/Day: the observed gap in this seed is 45.4%, marginally above the 35-45% planted range, while the
  planted multiplier on the techs actually drawn gives 40.5%. The difference is repair-duration noise. Quote
  the estimate with its confidence interval.

## Follow-up: Option B conservative case
- B's ROI assumes the Line 3 effect transfers. The memo now says so and reports a conservative case: the
  simulation rerun at the weak end of the Line 3 95% interval, and the same with every cost and value
  assumption 30% against B (the effect multiplier is held at 1 to avoid counting effect uncertainty twice).
- The interval measures uncertainty on Line 3 only, so the memo also states the zero-transfer loss and the
  break-even share.

## Phase 8: documentation
- Resume bullets and the walkthrough say "synthetic" and "simulated" so results are not mistaken for employer
  outcomes.
