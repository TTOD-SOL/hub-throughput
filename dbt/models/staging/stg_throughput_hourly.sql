-- The Night sort crosses midnight; shifting 3 hours back puts every hour on the date its sort started.
select
    cast(ts_hour as timestamp) as ts_hour,
    cast(cast(ts_hour as timestamp) - interval 3 hour as date) as sort_date,
    "sort" as sort_name,
    line,
    cast(packages_inducted as integer) as packages_inducted,
    cast(packages_sorted as integer) as packages_sorted,
    cast(missorts as integer) as missorts,
    cast(jams as integer) as jams,
    cast(recirculations as integer) as recirculations
from {{ source('raw', 'throughput_hourly') }}
