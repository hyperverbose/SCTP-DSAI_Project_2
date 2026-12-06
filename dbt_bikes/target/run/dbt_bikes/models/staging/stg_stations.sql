

  create or replace view `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`stg_stations`
  OPTIONS()
  as select
    * replace (
        regexp_replace(trim(name), r'\s+', ' ') as name
    )
from
    `bigquery-public-data`.`london_bicycles`.`cycle_stations`;

