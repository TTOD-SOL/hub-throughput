"""Run every showcase query against the warehouse and save the output as CSV.

uv run python -m analysis.run_sql
"""

import os
from pathlib import Path

import duckdb

SQL_DIR = Path(__file__).parent / "sql"


def main() -> None:
    results = SQL_DIR / "results"
    results.mkdir(exist_ok=True)
    con = duckdb.connect(
        os.environ.get("HUB_DB", "warehouse/hub.duckdb"), read_only=True, config={"threads": 1}
    )
    for path in sorted(SQL_DIR.glob("*.sql")):
        df = con.execute(path.read_text()).df()
        if df.empty:
            raise SystemExit(f"{path.name} returned no rows")
        df.to_csv(results / f"{path.stem}.csv", index=False, float_format="%.4f", date_format="%Y-%m-%d")
        print(f"{path.name:42s} {len(df):>5d} rows")


if __name__ == "__main__":
    main()
