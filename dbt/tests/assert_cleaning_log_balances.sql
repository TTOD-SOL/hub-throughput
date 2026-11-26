-- raw rows must equal clean rows plus removed duplicates
select *
from (
    select
        sum(records) filter (where rule = 'raw_rows') as raw_rows,
        sum(records) filter (where rule = 'clean_rows') as clean_rows,
        sum(records) filter (where action = 'removed') as removed_rows
    from {{ ref('stg_cleaning_log') }}
)
where raw_rows != clean_rows + removed_rows
