-- Business question: Which assets fail again within an hour of being cleared? Those are fixes that did not
-- hold and are candidates for root-cause work. (LEAD over each asset's event history)
with sequenced as (
    select
        asset_id,
        cause_code,
        end_ts,
        lead(start_ts) over w as next_start_ts,
        lead(cause_code) over w as next_cause_code
    from fct_downtime
    where is_failure
    window w as (partition by asset_id order by start_ts, event_id)
)

select
    asset_id,
    count(*) as failures,
    count(*) filter (
        where next_cause_code = cause_code and date_diff('minute', end_ts, next_start_ts) between 0 and 60
    ) as same_cause_repeats_within_60_min,
    round(100.0 * count(*) filter (
        where next_cause_code = cause_code and date_diff('minute', end_ts, next_start_ts) between 0 and 60
    ) / count(*), 1) as repeat_rate_pct
from sequenced
group by asset_id
having count(*) >= 50
order by repeat_rate_pct desc, failures desc
limit 15;
