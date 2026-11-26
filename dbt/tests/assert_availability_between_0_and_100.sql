select asset_id as id, availability_pct
from {{ ref('mart_equipment_reliability') }}
where availability_pct is null or availability_pct < 0 or availability_pct > 100
union all
select sort_key, availability_pct
from {{ ref('mart_sort_kpis') }}
where availability_pct is null or availability_pct < 0 or availability_pct > 100
