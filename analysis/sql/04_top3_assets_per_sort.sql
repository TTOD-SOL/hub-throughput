-- Business question: For each sort, which three assets should maintenance stage parts and people for?
-- (ROW_NUMBER for top-N per group)
with by_asset as (
    select
        sort_name,
        asset_id,
        count(*) as failure_events,
        sum(duration_min) as downtime_min,
        avg(duration_min) as mttr_min
    from fct_downtime
    where is_failure
    group by sort_name, asset_id
),

ranked as (
    select
        *,
        row_number() over (partition by sort_name order by downtime_min desc, asset_id) as rn,
        100.0 * downtime_min / sum(downtime_min) over (partition by sort_name) as pct_of_sort_downtime
    from by_asset
)

select
    sort_name,
    rn as priority,
    asset_id,
    failure_events,
    round(downtime_min, 0) as downtime_min,
    round(mttr_min, 2) as mttr_min,
    round(pct_of_sort_downtime, 1) as pct_of_sort_downtime
from ranked
where rn <= 3
order by sort_name, rn;
