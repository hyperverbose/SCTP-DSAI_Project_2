

  create or replace view `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`dim_stations`
  OPTIONS()
  as select
    name,
    id,
    latitude,
    longitude,
    bikes_count,
    docks_count,
    nbEmptyDocks
from
    `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`stg_stations`;

