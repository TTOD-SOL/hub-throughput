select
    cast("date" as date) as sort_date,
    cast(humidity_pct as double) as humidity_pct,
    cast(dust_index as double) as dust_index
from {{ source('raw', 'env_daily') }}
