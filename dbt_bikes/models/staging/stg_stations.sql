select
    * replace (
        regexp_replace(trim(name), r'\s+', ' ') as name
    )
from
    {{ source('london_bicycles', 'cycle_stations') }}