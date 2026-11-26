with staff as (
    select
        sort_date,
        sort_name,
        max(actual_hc) filter (where area = 'induct') as induct_hc,
        max(scheduled_hc) filter (where area = 'induct') as induct_scheduled_hc,
        max(actual_hc) filter (where area = 'maintenance') as maintenance_hc,
        sum(actual_hc) as total_hc
    from {{ ref('stg_staffing') }}
    group by sort_date, sort_name
)

select
    t.*,
    s.induct_hc,
    s.induct_scheduled_hc,
    s.maintenance_hc,
    s.total_hc,
    v.planned_packages as sort_planned_packages
from {{ ref('stg_throughput_hourly') }} as t
left join staff as s on t.sort_date = s.sort_date and t.sort_name = s.sort_name
left join {{ ref('stg_volume_plan') }} as v on t.sort_date = v.sort_date and t.sort_name = v.sort_name
