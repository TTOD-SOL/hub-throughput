select
    event_id,
    asset_id,
    line,
    asset_type,
    criticality,
    sort_date,
    date_diff('day', (select min(sort_date) from {{ ref('stg_volume_plan') }}), sort_date) as day_index,
    sort_name,
    start_ts,
    end_ts,
    duration_min,
    cause_code,
    case
        when cause_code in ('JAM') then 'Package flow'
        when cause_code in ('BELT_TRACK', 'GEARBOX', 'MINOR_STOP') then 'Mechanical'
        when cause_code in ('VFD_FAULT', 'MERGE_FAULT') then 'Electrical / controls'
        when cause_code in ('PHOTO_EYE', 'SCANNER') then 'Sensing'
        when cause_code = 'E_STOP' then 'Safety stop'
        when cause_code = 'PM' then 'Planned'
        else 'Unknown'
    end as cause_category,
    cause_detail,
    cause_code in ('JAM', 'BELT_TRACK') as is_jam_related,
    not was_planned as is_failure,
    was_planned,
    responder_count,
    maintenance_hc,
    was_timestamp_swapped,
    was_cause_missing
from {{ ref('int_downtime_enriched') }}
