select
    cast("date" as date) as sort_date,
    "sort" as sort_name,
    area,
    cast(scheduled_hc as integer) as scheduled_hc,
    cast(actual_hc as integer) as actual_hc
from {{ source('raw', 'staffing') }}
