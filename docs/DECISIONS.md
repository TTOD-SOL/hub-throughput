# Decision log

## Phase 0: setup
- Project lives in `~/Projects/hub-throughput`; the build prompt (`BUILD_PROMPT1.md`) is kept locally and
  gitignored because it contains personal context that does not belong in a public repo.
- Python 3.11 managed by `uv`; dependencies are locked in `uv.lock`.
- dbt Core 1.x with `dbt-duckdb` (the mature adapter path), not dbt v2.
