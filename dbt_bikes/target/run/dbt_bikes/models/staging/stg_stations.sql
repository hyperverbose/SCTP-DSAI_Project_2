

  create or replace view `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`stg_stations`
  OPTIONS()
  as select
    * replace (
        regexp_replace(trim(name), r'\s+', ' ') as name
    )
from
    `bigquery-public-data`.`london_bicycles`.`cycle_stations`;

