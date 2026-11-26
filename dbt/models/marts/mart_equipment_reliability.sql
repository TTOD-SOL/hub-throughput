-- Operating time = every scheduled sort (5 hours each) in the window. Planned PM is excluded.
with calendar as (
    select distinct sort_date from {{ ref('stg_volume_plan') }}
),

operating as (
    select count(*) * 300.0 as scheduled_min from {{ ref('stg_volume_plan') }}
),

daily as (
    select
        a.asset_id,
        date_diff('day', (select min(sort_date) from calendar), c.sort_date) as day_index,
        count(d.event_id) as events,
        coalesce(sum(d.duration_min), 0) as minutes
    from {{ ref('stg_equipment') }} as a
    cross join calendar as c
    left join {{ ref('fct_downtime') }} as d
        on a.asset_id = d.asset_id and c.sort_date = d.sort_date and d.is_failure
    group by a.asset_id, c.sort_date
),

agg as (
    select
        asset_id,
        sum(events) as failure_events,
        sum(minutes) as downtime_min,
        -- change in the daily value per 30 days, from a least-squares line
        30 * regr_slope(events, day_index) as trend_events_per_day_per_30d,
        30 * regr_slope(minutes, day_index) as trend_minutes_per_day_per_30d,
        avg(events) as avg_events_per_day
    from daily
    group by asset_id
)

select
    e.asset_id,
    e.line,
    e.asset_type,
    e.criticality,
    e.install_year,
    a.failure_events,
    round(a.downtime_min, 2) as downtime_min,
    o.scheduled_min,
    (o.scheduled_min - a.downtime_min) / nullif(a.failure_events, 0) / 60.0 as mtbf_hours,
    a.downtime_min / nullif(a.failure_events, 0) as mttr_min,
    100.0 * (o.scheduled_min - a.downtime_min) / o.scheduled_min as availability_pct,
    a.trend_events_per_day_per_30d,
    a.trend_minutes_per_day_per_30d,
    100.0 * a.trend_events_per_day_per_30d / nullif(a.avg_events_per_day, 0) as trend_pct_per_30d
from {{ ref('stg_equipment') }} as e
inner join agg as a on e.asset_id = a.asset_id
cross join operating as o
