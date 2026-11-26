-- Business question: Did a change to a line's PM frequency actually reduce jam-related downtime, compared with
-- lines that did not change? The change date is detected from the PM log, not hard-coded.
with intervals as (
    select
        split_part(asset_id, '-', 1) as line,
        pm_date,
        date_diff('day', lag(pm_date) over (partition by asset_id order by pm_date), pm_date) as gap_days
    from stg_pm_log
    where pm_type = 'BELT_TRACKING'
),

change_point as (
    -- the first service that arrives early marks the start of the new cadence
    select line as changed_line, min(pm_date) as change_date
    from intervals
    where gap_days < 6
    group by line
),

line_days as (
    select line, sort_date, sum(jam_related_downtime_min) as jam_min
    from fct_throughput_daily
    group by line, sort_date
)

select
    d.line,
    c.changed_line,
    c.change_date,
    case when d.line = c.changed_line then 'changed' else 'unchanged' end as pm_status,
    round(avg(d.jam_min) filter (where d.sort_date < c.change_date), 1) as before_min_per_day,
    round(avg(d.jam_min) filter (where d.sort_date >= c.change_date), 1) as after_min_per_day,
    round(100.0 * (avg(d.jam_min) filter (where d.sort_date >= c.change_date)
        / avg(d.jam_min) filter (where d.sort_date < c.change_date) - 1), 1) as pct_change
from line_days as d
cross join change_point as c
group by d.line, c.changed_line, c.change_date
order by d.line;
