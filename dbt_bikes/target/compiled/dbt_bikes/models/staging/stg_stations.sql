select
    * replace (
        regexp_replace(trim(name), r'\s+', ' ') as name
    )
from
    `bigquery-public-data`.`london_bicycles`.`cycle_stations`