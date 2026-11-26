-- Business question: How much plan attainment do we give up on high-downtime days? (NTILE within each sort)
with scored as (
    select
        sort_name,
        sort_date,
        downtime_min,
        plan_attainment_pct,
        pplh,
        induct_hc,
        ntile(4) over (partition by sort_name order by downtime_min) as downtime_quartile
    from mart_sort_kpis
)

select
    sort_name,
    downtime_quartile,
    count(*) as sorts,
    round(avg(downtime_min), 0) as avg_downtime_min,
    round(avg(plan_attainment_pct), 2) as avg_attainment_pct,
    round(avg(pplh), 1) as avg_pplh,
    round(avg(plan_attainment_pct) - first_value(avg(plan_attainment_pct)) over (
        partition by sort_name order by downtime_quartile
    ), 2) as attainment_gap_vs_best_quartile_pts
from scored
group by sort_name, downtime_quartile
order by sort_name, downtime_quartile;
