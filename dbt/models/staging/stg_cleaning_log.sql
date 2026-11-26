{{ config(materialized='table') }}

with f as (select * from {{ ref('stg_downtime_events_flagged') }})

select 1 as step, 'raw_rows' as rule, count(*) as records, 'input' as action,
       'Rows received from the downtime log' as reason
from f
union all
select 2, 'exact_duplicate', count(*), 'removed', 'Same event_id loaded more than once'
from f where copy_number > 1 and rows_sharing_event_id > 1
union all
select 3, 'relogged_duplicate', count(*), 'removed',
       'Same asset, start and end entered again under a new event_id'
from f where copy_number > 1 and rows_sharing_event_id = 1
union all
select 4, 'end_before_start', count(*), 'timestamps swapped and flagged',
       'end_ts earlier than start_ts (entry order error)'
from f where copy_number = 1 and was_timestamp_swapped
union all
select 5, 'missing_cause_code', count(*), 'set to UNKNOWN and flagged', 'cause_code was null'
from f where copy_number = 1 and was_cause_missing
union all
select 6, 'clean_rows', count(*), 'output', 'Rows passed to the warehouse'
from f where copy_number = 1
