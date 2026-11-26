with flow as (
    select
        sort_date,
        sort_name,
        line,
        any_value(induct_hc) as induct_hc,
        any_value(maintenance_hc) as maintenance_hc,
        any_value(sort_planned_packages) as sort_planned_packages,
        sum(packages_inducted) as packages_inducted,
        sum(packages_sorted) as packages_sorted,
        sum(missorts) as missorts,
        sum(jams) as jams,
        sum(recirculations) as recirculations
    from {{ ref('int_throughput_hourly_staffed') }}
    group by sort_date, sort_name, line
),

stops as (
    select
        sort_date,
        sort_name,
        line,
        count(*) as failure_events,
        sum(duration_min) as downtime_min,
        coalesce(sum(duration_min) filter (where is_jam_related), 0) as jam_related_downtime_min
    from {{ ref('fct_downtime') }}
    where is_failure
    group by sort_date, sort_name, line
)

select
    concat_ws('|', f.sort_date, f.sort_name, f.line) as throughput_key,
    f.*,
    date_diff('day', (select min(sort_date) from {{ ref('stg_volume_plan') }}), f.sort_date) as day_index,
    1000.0 * f.jams / nullif(f.packages_inducted, 0) as jams_per_1000,
    coalesce(s.failure_events, 0) as failure_events,
    coalesce(s.downtime_min, 0) as downtime_min,
    coalesce(s.jam_related_downtime_min, 0) as jam_related_downtime_min,
    coalesce(m.downtime_min, 0) as sorter_downtime_min
from flow as f
left join stops as s
    on f.sort_date = s.sort_date and f.sort_name = s.sort_name and f.line = s.line
left join stops as m
    on f.sort_date = m.sort_date and f.sort_name = m.sort_name and m.line = 'SORTER'
