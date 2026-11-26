select
    asset_id,
    line,
    asset_type,
    cast(install_year as integer) as install_year,
    criticality
from {{ source('raw', 'dim_equipment') }}
