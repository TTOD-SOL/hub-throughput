-- Every raw row, repaired and labelled. Nothing is dropped here, so the cleaning log can count it all.
with repaired as (
    select
        event_id,
        asset_id,
        least(cast(start_ts as timestamp), cast(end_ts as timestamp)) as start_ts,
        greatest(cast(start_ts as timestamp), cast(end_ts as timestamp)) as end_ts,
        coalesce(cause_code, 'UNKNOWN') as cause_code,
        cause_detail,
        cast(responder_count as integer) as responder_count,
        "sort" as sort_name,
        was_planned,
        cast(end_ts as timestamp) < cast(start_ts as timestamp) as was_timestamp_swapped,
        cause_code is null as was_cause_missing
    from {{ source('raw', 'downtime_events') }}
)

select
    *,
    -- same asset with identical start and end is the same stop, whether or not the id was re-issued
    row_number() over (partition by asset_id, start_ts, end_ts order by event_id) as copy_number,
    count(*) over (partition by event_id) as rows_sharing_event_id
from repaired
