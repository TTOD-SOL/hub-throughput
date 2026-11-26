-- Business question: How long do repairs take on each sort, typically and in the bad tail? Averages hide the
-- long stops that wreck a sort, so report median, P75, P90 and P95.
select
    sort_name,
    count(*) as failure_events,
    round(avg(maintenance_hc), 2) as avg_techs_on_shift,
    round(avg(duration_min), 2) as mean_min,
    round(quantile_cont(duration_min, 0.50), 2) as p50_min,
    round(quantile_cont(duration_min, 0.75), 2) as p75_min,
    round(quantile_cont(duration_min, 0.90), 2) as p90_min,
    round(quantile_cont(duration_min, 0.95), 2) as p95_min,
    round(avg(duration_min) / min(avg(duration_min)) over (), 3) as mean_vs_best_sort
from fct_downtime
where is_failure
group by sort_name
order by mean_min desc;
