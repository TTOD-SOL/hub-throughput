-- Business question: Which lines are getting worse week over week? (LAG on weekly downtime minutes)
-- Only complete 7-day weeks are compared.
with weekly as (
    select
        line,
        day_index // 7 + 1 as week_number,
        min(sort_date) as week_start,
        count(*) as failure_events,
        sum(duration_min) as downtime_min
    from fct_downtime
    where is_failure
    group by line, day_index // 7
    having count(distinct sort_date) = 7
)

select
    line,
    week_number,
    week_start,
    failure_events,
    round(downtime_min, 1) as downtime_min,
    round(downtime_min - lag(downtime_min) over w, 1) as change_vs_prior_week_min,
    round(100.0 * (downtime_min / lag(downtime_min) over w - 1), 1) as change_vs_prior_week_pct,
    round(downtime_min - avg(downtime_min) over (
        partition by line order by week_number rows between 4 preceding and 1 preceding
    ), 1) as vs_trailing_4wk_avg_min
from weekly
window w as (partition by line order by week_number)
order by line, week_number;
