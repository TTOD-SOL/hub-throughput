with causes as (
    select
        cause_code,
        count(*) as events,
        sum(duration_min) as downtime_min,
        avg(duration_min) as avg_duration_min
    from {{ ref('fct_downtime') }}
    where is_failure
    group by cause_code
),

ranked as (
    select
        *,
        row_number() over (order by downtime_min desc, cause_code) as rank_by_minutes,
        row_number() over (order by events desc, cause_code) as rank_by_count
    from causes
)

select
    cause_code,
    events,
    downtime_min,
    avg_duration_min,
    rank_by_minutes,
    rank_by_count,
    100.0 * downtime_min / sum(downtime_min) over () as pct_of_minutes,
    100.0 * sum(downtime_min) over (order by rank_by_minutes) / sum(downtime_min) over ()
        as cumulative_pct_of_minutes,
    100.0 * events / sum(events) over () as pct_of_events,
    100.0 * sum(events) over (order by rank_by_count) / sum(events) over () as cumulative_pct_of_events
from ranked
