-- After cleaning, every stop must have a positive duration.
select event_id, duration_min
from {{ ref('fct_downtime') }}
where duration_min <= 0
