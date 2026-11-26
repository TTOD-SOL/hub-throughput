with flow as (
    select
        sort_date,
        sort_name,
        any_value(sort_planned_packages) as planned_packages,
        any_value(induct_hc) as induct_hc,
        any_value(induct_scheduled_hc) as induct_scheduled_hc,
        any_value(maintenance_hc) as maintenance_hc,
        any_value(total_hc) as total_hc,
        sum(packages_inducted) as packages_inducted,
        sum(packages_sorted) as packages_sorted,
        sum(missorts) as missorts,
        sum(jams) as jams,
        sum(recirculations) as recirculations
    from {{ ref('int_throughput_hourly_staffed') }}
    group by sort_date, sort_name
),

stops as (
    select
        sort_date,
        sort_name,
        count(*) as failure_events,
        sum(duration_min) as downtime_min
    from {{ ref('fct_downtime') }}
    where is_failure
    group by sort_date, sort_name
),

assets as (select count(*) as asset_count from {{ ref('stg_equipment') }})

select
    concat_ws('|', f.sort_date, f.sort_name) as sort_key,
    f.*,
    date_diff('day', (select min(sort_date) from {{ ref('stg_volume_plan') }}), f.sort_date) as day_index,
    f.total_hc * 5.0 as labor_hours,
    f.packages_sorted / (f.total_hc * 5.0) as pplh,
    1.0 * f.missorts / nullif(f.packages_sorted, 0) as missort_rate,
    coalesce(s.failure_events, 0) as failure_events,
    coalesce(s.downtime_min, 0) as downtime_min,
    100.0 * (1 - coalesce(s.downtime_min, 0) / (a.asset_count * 300.0)) as availability_pct,
    100.0 * f.packages_sorted / nullif(f.planned_packages, 0) as plan_attainment_pct,
    e.dust_index,
    e.humidity_pct
from flow as f
left join stops as s on f.sort_date = s.sort_date and f.sort_name = s.sort_name
left join {{ ref('stg_env_daily') }} as e on f.sort_date = e.sort_date
cross join assets as a
