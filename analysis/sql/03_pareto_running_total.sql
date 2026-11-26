-- Business question: Which few causes account for 80% of unplanned downtime minutes, and would we pick the
-- same ones if we counted events instead? (running totals)
with causes as (
    select cause_code, count(*) as events, sum(duration_min) as downtime_min
    from fct_downtime
    where is_failure
    group by cause_code
),

running as (
    select
        cause_code,
        events,
        downtime_min,
        rank() over (order by downtime_min desc) as rank_by_minutes,
        rank() over (order by events desc) as rank_by_count,
        sum(downtime_min) over (order by downtime_min desc rows unbounded preceding) as running_min,
        sum(downtime_min) over () as total_min
    from causes
)

select
    cause_code,
    events,
    round(downtime_min, 0) as downtime_min,
    rank_by_minutes,
    rank_by_count,
    round(100.0 * running_min / total_min, 1) as cumulative_pct_of_minutes,
    (running_min - downtime_min) / total_min < 0.80 as in_vital_few
from running
order by rank_by_minutes;
