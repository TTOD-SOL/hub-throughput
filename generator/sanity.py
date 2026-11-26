"""Quick look at the raw data: are the planted effects visible before any modeling?

uv run python -m generator.sanity
"""

import duckdb

QUERIES = {
    "MTTR by sort (raw, unplanned, valid rows)": """
        select sort, round(avg(date_diff('second', start_ts, end_ts)) / 60, 2) as mttr_min
        from e where not was_planned and end_ts > start_ts group by 1 order by 2 desc""",
    "Line 4 jams per 1,000 packages by 30-day block": """
        select date_diff('day', date '2025-09-08', cast(ts_hour as date)) // 30 as block,
               round(1000 * sum(jams) filter (line = 'L4')
                     / sum(packages_inducted) filter (line = 'L4'), 2) as l4,
               round(1000 * sum(jams) filter (line = 'L1')
                     / sum(packages_inducted) filter (line = 'L1'), 2) as l1
        from t group by 1 order by 1""",
    "Causes by count vs minutes": """
        select cause_code, count(*) as events,
               round(sum(date_diff('second', start_ts, end_ts)) / 60) as minutes
        from e where not was_planned and end_ts > start_ts group by 1 order by 2 desc limit 5""",
    "Jam-related minutes per day, Lines 1-3, before/after day 70": """
        select split_part(asset_id, '-', 1) as line,
               round(sum(m) filter (d < date '2025-11-17') / 70, 1) as before_per_day,
               round(sum(m) filter (d >= date '2025-11-17') / 50, 1) as after_per_day
        from (select asset_id, cast(start_ts - interval 3 hour as date) as d,
                     date_diff('second', start_ts, end_ts) / 60 as m from e
              where cause_code in ('JAM', 'BELT_TRACK') and end_ts > start_ts)
        where line in ('L1', 'L2', 'L3') group by 1 order by 1""",
    "Dirty records": """
        select count(*) - count(distinct (asset_id, least(start_ts, end_ts), greatest(start_ts, end_ts)))
                   as duplicates,
               count(*) filter (end_ts < start_ts) as end_before_start,
               count(*) filter (cause_code is null) as null_cause
        from e""",
}


def main() -> None:
    con = duckdb.connect()
    con.execute("create view e as select * from 'data/raw/downtime_events.parquet'")
    con.execute("create view t as select * from 'data/raw/throughput_hourly.parquet'")
    for title, sql in QUERIES.items():
        print(f"\n== {title}")
        print(con.execute(sql).df().to_string(index=False))


if __name__ == "__main__":
    main()
