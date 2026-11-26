select
    d.*,
    e.line,
    e.asset_type,
    e.criticality,
    e.install_year,
    s.actual_hc as maintenance_hc,
    date_diff('second', d.start_ts, d.end_ts) / 60.0 as duration_min
from {{ ref('stg_downtime_events') }} as d
left join {{ ref('stg_equipment') }} as e on d.asset_id = e.asset_id
left join {{ ref('stg_staffing') }} as s
    on d.sort_date = s.sort_date and d.sort_name = s.sort_name and s.area = 'maintenance'
