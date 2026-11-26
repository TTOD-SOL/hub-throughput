with totals as (
    select
        (select sum(duration_min) from {{ ref('fct_downtime') }} where is_failure) as fact_min,
        (select sum(downtime_min) from {{ ref('mart_sort_kpis') }}) as sort_min,
        (select sum(downtime_min) from {{ ref('mart_equipment_reliability') }}) as asset_min,
        (select sum(downtime_min) from {{ ref('mart_pareto_causes') }}) as pareto_min
)

select *
from totals
where abs(fact_min - sort_min) > 1 or abs(fact_min - asset_min) > 1 or abs(fact_min - pareto_min) > 1
