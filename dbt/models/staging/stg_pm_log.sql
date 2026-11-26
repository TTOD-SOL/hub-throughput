select
    asset_id,
    cast("date" as date) as pm_date,
    pm_type,
    cast(duration_min as integer) as duration_min
from {{ source('raw', 'pm_log') }}
