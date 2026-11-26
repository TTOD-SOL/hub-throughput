with hourly as (
    select sort_date, sort_name, sum(packages_sorted) as sorted_n, sum(packages_inducted) as inducted_n
    from {{ source('raw', 'throughput_hourly') }} as r
    cross join lateral (
        select cast(r.ts_hour - interval 3 hour as date) as sort_date, r."sort" as sort_name
    ) as k
    group by sort_date, sort_name
),

daily as (
    select sort_date, sort_name, sum(packages_sorted) as sorted_n, sum(packages_inducted) as inducted_n
    from {{ ref('fct_throughput_daily') }}
    group by sort_date, sort_name
)

select *
from hourly as h
full outer join daily as d using (sort_date, sort_name)
where h.sorted_n is distinct from d.sorted_n or h.inducted_n is distinct from d.inducted_n
