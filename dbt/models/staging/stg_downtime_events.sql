select
    event_id,
    asset_id,
    start_ts,
    end_ts,
    cast(start_ts - interval 3 hour as date) as sort_date,
    sort_name,
    cause_code,
    cause_detail,
    responder_count,
    was_planned,
    was_timestamp_swapped,
    was_cause_missing
from {{ ref('stg_downtime_events_flagged') }}
where copy_number = 1
