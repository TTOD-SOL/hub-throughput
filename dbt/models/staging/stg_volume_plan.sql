select
    cast("date" as date) as sort_date,
    "sort" as sort_name,
    cast(planned_packages as integer) as planned_packages
from {{ source('raw', 'volume_plan') }}
