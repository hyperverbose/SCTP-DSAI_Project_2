

  create or replace view `academic-arcade-514406-d5`.`dbt_bikes`.`stg_stations`
  OPTIONS()
  as select
    * replace (
        regexp_replace(trim(name), r'\s+', ' ') as name
    )
from
    `bigquery-public-data`.`london_bicycles`.`cycle_stations`;

