

  create or replace view `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`dim_stations`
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
    `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`stg_stations`;

