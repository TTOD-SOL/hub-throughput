-- Business question: Is each sort's daily volume handled trending up or down once day-of-week noise is
-- smoothed out? (7-day rolling average and rolling plan attainment per sort)
with daily as (
    select sort_date, sort_name, packages_sorted, planned_packages
    from mart_sort_kpis
)

select
    sort_date,
    sort_name,
    packages_sorted,
    round(avg(packages_sorted) over w, 0) as rolling_7d_packages,
    round(100.0 * sum(packages_sorted) over w / sum(planned_packages) over w, 2) as rolling_7d_attainment_pct
from daily
window w as (partition by sort_name order by sort_date rows between 6 preceding and current row)
order by sort_name, sort_date;
