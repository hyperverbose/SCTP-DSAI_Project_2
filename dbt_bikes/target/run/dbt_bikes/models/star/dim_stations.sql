

  create or replace view `academic-arcade-514406-d5`.`dbt_bikes`.`dim_stations`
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
    `academic-arcade-514406-d5`.`dbt_bikes`.`stg_stations`;

